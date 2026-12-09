"""Opening and saving a deck with large media adds no more to the peak than python-pptx does.

Every measurement runs one library in a fresh child process (VmHWM on Linux, ru_maxrss on
macOS) over the same deck, and reports how far the peak grew past the peak right after the
import: importing rusty_pptx costs about 4 MiB more than python-pptx on x86-64 Linux, which
is not what a save holds. The deck is six random 16 MiB movies, which neither zlib nor the
page cache can make small. Concurrent saves are held at their first large write until all of
them are there, so the overlap does not depend on scheduling.
"""

from __future__ import annotations

import io
import random
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform not in ("darwin", "linux"), reason="requires ru_maxrss or VmHWM"
)

MEDIA = 16 << 20
MOVIES = 6

CHILD = textwrap.dedent(
    """
    import hashlib, importlib, io, resource, sys, threading, zipfile
    from concurrent.futures import ThreadPoolExecutor

    lib, scenario, src, dst, saves = sys.argv[1:6]
    module = importlib.import_module(lib)

    def peak_mib():
        if sys.platform == "linux":
            with open("/proc/self/status") as status:
                for line in status:
                    if line.startswith("VmHWM:"):
                        return int(line.split()[1]) / 1024
        scale = 1 if sys.platform == "darwin" else 1024
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 1048576

    class Meeting(io.RawIOBase):
        '''A target that holds each save at its first large write until all the saves have one.'''
        both = threading.Barrier(int(saves))

        def __init__(self, path):
            self.file = open(path, "wb")
            self.met = False

        def writable(self):
            return True

        def write(self, data):
            if not self.met and len(data) >= 1 << 20:
                self.met = True
                self.both.wait(120)
            return self.file.write(data)

        def close(self):
            self.file.close()
            super().close()

    imported = peak_mib()
    if scenario in ("open-path", "path-to-path"):
        prs = module.Presentation(src)
    else:
        with open(src, "r+b" if scenario == "buffered-random" else "rb") as f:
            prs = module.Presentation(f)
    if scenario == "path-to-path":
        prs.save(dst)
    elif scenario == "file-to-file":
        with open(dst, "wb") as out:
            prs.save(out)
    elif scenario == "concurrent":
        targets = [Meeting(dst + str(i)) for i in range(int(saves))]
        with ThreadPoolExecutor(len(targets)) as pool:
            list(pool.map(prs.save, targets))
        assert all(t.met for t in targets)
        [t.close() for t in targets]
    measured = peak_mib()

    def digest(stream):
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
        return h.hexdigest()

    def movies(path):
        with zipfile.ZipFile(path) as archive:
            found = {}
            for entry in archive.infolist():
                if entry.filename.startswith("ppt/media/") and entry.file_size == 16 << 20:
                    with archive.open(entry) as stream:
                        found[entry.filename] = digest(stream)
            return found

    expected = movies(src)
    assert len(expected) == 6
    loaded = {
        part.partname.membername: hashlib.sha256(part.blob).hexdigest()
        for part in prs.part.package.iter_parts()
        if part.partname.membername in expected
    }
    assert loaded == expected
    if scenario in ("path-to-path", "file-to-file"):
        assert movies(dst) == expected
    elif scenario == "concurrent":
        for i in range(int(saves)):
            assert movies(dst + str(i)) == expected
    print(round(measured - imported, 1))
    """
)


@pytest.fixture(scope="module")
def deck(tmp_path_factory) -> Path:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    for i in range(MOVIES):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        movie = io.BytesIO(random.Random(i).randbytes(MEDIA))
        slide.shapes.add_movie(movie, 0, 0, Inches(1), Inches(1))
    path = tmp_path_factory.mktemp("media") / "movies.pptx"
    prs.save(str(path))
    return path


@pytest.fixture(scope="module")
def stored_deck(deck, tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("stored-media") / "movies.pptx"
    with ZipFile(deck) as source, ZipFile(path, "w", compression=ZIP_STORED) as target:
        for name in source.namelist():
            with source.open(name) as original, target.open(name, "w") as copied:
                shutil.copyfileobj(original, copied, length=1 << 20)
    return path


def _added(
    lib: str, scenario: str, deck: Path, tmp_path: Path, saves: int = 1
) -> float:
    script = tmp_path / "child.py"
    script.write_text(CHILD)
    done = subprocess.run(
        [
            sys.executable,
            str(script),
            lib,
            scenario,
            str(deck),
            str(tmp_path / "out"),
            str(saves),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return float(done.stdout.split()[-1])


@pytest.mark.parametrize(
    ("scenario", "saves"),
    [
        ("open-path", 1),
        ("path-to-path", 1),
        ("file-to-file", 1),
        ("concurrent", 2),
        ("concurrent", 4),
    ],
)
def test_a_deck_with_large_media_peaks_at_or_below_python_pptx(
    scenario, saves, deck, tmp_path
):
    theirs = _added("pptx", scenario, deck, tmp_path, saves)
    ours = _added("rusty_pptx", scenario, deck, tmp_path, saves)
    # Half a movie of slack for allocator noise; a second copy of one movie is twice that.
    assert ours <= theirs + (MEDIA >> 21), {"rusty_pptx": ours, "pptx": theirs}


def test_opening_stored_media_from_a_buffered_random_file(stored_deck, tmp_path):
    theirs = _added("pptx", "buffered-random", stored_deck, tmp_path)
    ordinary = _added("rusty_pptx", "buffered-reader", stored_deck, tmp_path)
    ours = _added("rusty_pptx", "buffered-random", stored_deck, tmp_path)
    # Compare the two native file wrappers with the same import and part metadata costs.
    # The allowance is one quarter of one movie, so a whole-member copy still fails.
    assert ours <= ordinary + (MEDIA >> 22), {
        "buffered_random": ours,
        "buffered_reader": ordinary,
        "pptx": theirs,
    }


PART = 16 << 20

BLOBS = textwrap.dedent(
    """
    import io, resource, sys, tempfile, threading, zipfile
    from concurrent.futures import ThreadPoolExecutor

    lib, kind, saves, size = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    parts = __import__(lib + ".opc.package", fromlist=["OpcPackage", "Part"])
    uris = __import__(lib + ".opc.packuri", fromlist=["PackURI"])

    def peak_mib():
        if sys.platform == "linux":
            with open("/proc/self/status") as status:
                for line in status:
                    if line.startswith("VmHWM:"):
                        return int(line.split()[1]) / 1024
        scale = 1 if sys.platform == "darwin" else 1024
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 1048576

    package = parts.OpcPackage("unused")
    for i in range(8):
        part = parts.Part(uris.PackURI(f"/part{i}.bin"), "application/octet-stream", package, b"x")
        package.relate_to(part, "urn:media")
        unit = b"0123456789abcdef"
        part.blob = (unit if kind == "bytes" else bytearray(unit)) * (size // len(unit))
    loaded = peak_mib()

    class Meeting(io.RawIOBase):
        both = threading.Barrier(saves)
        header = threading.Barrier(saves)
        met = False
        pending = False

        def __init__(self):
            self.file = tempfile.TemporaryFile()

        def writable(self):
            return True

        def write(self, data):
            if self.pending:
                self.pending = False
                self.met = True
                self.both.wait(120)
            elif not self.met and data.startswith(b"PK\x03\x04") and b"part0.bin" in data:
                self.pending = True
                self.header.wait(120)
            return self.file.write(data)

        def close(self):
            self.file.close()
            super().close()

    targets = [Meeting() for _ in range(saves)]
    with ThreadPoolExecutor(saves) as pool:
        list(pool.map(package.save, targets))
    assert all(t.met for t in targets)
    measured = peak_mib()
    for target in targets:
        with zipfile.ZipFile(target.file) as archive:
            sizes = {i.filename: i.file_size for i in archive.infolist() if i.filename.endswith(".bin")}
            assert sizes == {f"part{i}.bin": size for i in range(8)}
            assert archive.testzip() is None
    [t.close() for t in targets]
    print(round(measured - loaded, 1))
    """
)


def _above_loaded(lib: str, kind: str, saves: int, tmp_path: Path) -> float:
    script = tmp_path / "blobs.py"
    script.write_text(BLOBS)
    done = subprocess.run(
        [sys.executable, str(script), lib, kind, str(saves), str(PART)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return float(done.stdout.split()[-1])


@pytest.mark.parametrize("saves", [1, 2, 4])
@pytest.mark.parametrize("kind", ["bytes", "bytearray"])
def test_saving_blobs_copies_no_part_while_it_compresses(kind, saves, tmp_path):
    """Eight 16 MiB parts: what the saves peak above the loaded parts is python-pptx's
    (a few MiB for each save's compressor) and not a copy of a part for each save."""
    theirs = _above_loaded("pptx", kind, saves, tmp_path)
    ours = _above_loaded("rusty_pptx", kind, saves, tmp_path)
    assert ours <= theirs + (PART >> 20) / 2, {"rusty_pptx": ours, "pptx": theirs}
