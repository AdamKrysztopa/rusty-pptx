"""Oracle differentials for callbacks and mutable sources during package I/O."""

from __future__ import annotations

import importlib
import io
import random
import struct
import threading
import warnings
import zipfile
import zlib
from array import array
from concurrent.futures import ThreadPoolExecutor

import pytest


def package_with(lib, *blobs):
    module = importlib.import_module(lib + ".opc.package")
    uri = importlib.import_module(lib + ".opc.packuri").PackURI
    package = module.OpcPackage("unused")
    parts = []
    for i, blob in enumerate(blobs):
        part = module.Part(
            uri(f"/media{i}.bin"), "application/octet-stream", package, blob
        )
        package.relate_to(part, "urn:media")
        parts.append(part)
    return package, parts


def save_result(package, target, buf):
    errors = []
    try:
        package.save(target)
    except Exception as exc:  # noqa: BLE001
        while exc is not None:
            errors.append((type(exc).__name__, str(exc)))
            exc = exc.__context__
    try:
        with zipfile.ZipFile(buf) as archive:
            entries = [
                (entry.filename, entry.file_size) for entry in archive.infolist()
            ]
    except zipfile.BadZipFile as exc:
        return errors, (type(exc).__name__, str(exc))
    return errors, entries


def test_save_classification_can_run_while_another_thread_assigns_blob():
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    armed = threading.Event()
    classified = threading.Event()
    assigned = threading.Event()

    class Meta(type(Part)):
        def __getattribute__(cls, name):
            if name == "__mro__" and armed.is_set():
                armed.clear()
                classified.set()
                assert assigned.wait(5)
            return super().__getattribute__(name)

    class Last(Part, metaclass=Meta):
        pass

    pkg = OpcPackage("unused")
    first = Part(PackURI("/first.bin"), "application/octet-stream", pkg, b"old")
    last = Last(PackURI("/last.bin"), "application/octet-stream", pkg, b"last")
    pkg.relate_to(first, "urn:media")
    pkg.relate_to(last, "urn:media")
    dst = io.BytesIO()

    def assign():
        assert classified.wait(5)
        first.blob = bytearray(b"new")
        assigned.set()

    armed.set()
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(assign)
        pkg.save(dst)
        job.result()
    with zipfile.ZipFile(dst) as archive:
        assert archive.read("first.bin") == b"new"


def test_overlapping_large_writes_keep_their_own_blob_snapshots():
    size = 16 << 20
    original = b"a" * size
    updated = b"b" * size
    package, (part,) = package_with("rusty_pptx", original)
    writing = threading.Event()
    resume = threading.Event()

    class Paused(io.BytesIO):
        def write(self, data):
            if (
                not writing.is_set()
                and data.startswith(b"PK\x03\x04")
                and b"media0.bin" in data
            ):
                writing.set()
                assert resume.wait(10)
            return super().write(data)

    first, second = Paused(), io.BytesIO()
    with ThreadPoolExecutor(1) as pool:
        saved = pool.submit(package.save, first)
        try:
            assert writing.wait(10)
            part.blob = updated
            package.save(second)
        finally:
            resume.set()
        saved.result(timeout=10)

    for target, expected in ((first, original), (second, updated)):
        with zipfile.ZipFile(target) as archive:
            assert archive.read("media0.bin") == expected


def test_sink_can_resize_a_buffer_during_its_payload_write():
    def run(lib):
        blob = array("B", [1, 2, 3])
        pkg, _ = package_with(lib, blob)

        class Target(io.BytesIO):
            payload = False
            resized = False

            def write(self, data):
                if self.payload and not self.resized:
                    blob.append(4)
                    self.resized = True
                if data.startswith(b"PK\x03\x04") and b"media0.bin" in data:
                    self.payload = True
                return super().write(data)

        sink = Target()
        outcome = save_result(pkg, sink, sink)
        with zipfile.ZipFile(sink) as archive:
            return outcome, sink.resized, archive.read("media0.bin")

    expected = run("pptx")
    assert expected[1:] == (True, b"\x01\x02\x03")
    assert run("rusty_pptx") == expected


@pytest.mark.parametrize("seekable", [False, True])
def test_size_that_outgrows_the_local_header_follows_the_interpreters_zip64_rule(
    seekable,
):
    def run(lib):
        class Large(bytes):
            header = False

            def __len__(self):
                return (1 << 31) + 1 if self.header else super().__len__()

        blob = Large(b"abc")
        pkg, _ = package_with(lib, blob)
        buf = io.BytesIO()

        class Target:
            def write(self, data):
                if data.startswith(b"PK\x03\x04") and b"media0.bin" in data:
                    blob.header = True
                return buf.write(data)

            def flush(self):
                pass

        sink = Target()
        if seekable:
            sink.tell = buf.tell
            sink.seek = buf.seek
        return save_result(pkg, sink, buf)

    expected = run("pptx")
    assert run("rusty_pptx") == expected


@pytest.mark.parametrize("assign", [False, True])
def test_one_immutable_blob_can_be_shared_by_bound_parts(assign):
    shared = b"content" * 1024
    for lib in ("pptx", "rusty_pptx"):
        initial = b"initial" if assign else shared
        _, parts = package_with(lib, initial, initial)
        if assign:
            for part in parts:
                part.blob = shared
        assert all(part.blob is shared for part in parts)


@pytest.mark.parametrize("short_read", [False, True])
def test_deflate_read_observes_the_same_errors_and_requests(tmp_path, short_read):
    # The first block emits a valid prefix, then an invalid BTYPE follows. Claim just the
    # prefix and its CRC in the directory. ZipFile.read() must still see the bad block.
    noise = random.Random(3).randbytes(2 << 20)
    raw = (b"x" * (128 << 10) + noise) if short_read else noise
    expected_bytes = raw if short_read else raw[:65536]
    cutter = zlib.compressobj(wbits=-15)
    compressed = cutter.compress(raw)
    compressed += (
        cutter.flush() if short_read else cutter.flush(zlib.Z_SYNC_FLUSH) + b"\x07"
    )
    path = tmp_path / "bad.zip"
    name = b"probe.bin"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(name.decode(), compressed)
    data = bytearray(path.read_bytes())
    struct.pack_into("<H", data, 8, 8)
    directory = data.index(b"PK\x01\x02", len(compressed))
    struct.pack_into("<H", data, directory + 10, 8)
    struct.pack_into("<I", data, directory + 16, zlib.crc32(expected_bytes))
    struct.pack_into("<I", data, directory + 24, len(expected_bytes))
    path.write_bytes(data)

    class Source(io.BytesIO):
        requests = None

        def read(self, n=-1):
            self.requests.append(n)
            if n == len(compressed):
                n = 4096
            return super().read(n)

    def run(lib):
        module = importlib.import_module(lib + ".opc.package")
        stream = Source(data) if short_read else path.open("rb")
        with stream:
            if short_read:
                stream.requests = []
            try:
                module.OpcPackage.open(stream)
            except Exception as exc:  # noqa: BLE001
                return type(exc).__name__, str(exc), getattr(stream, "requests", None)
        raise AssertionError("invalid package opened")

    expected = run("pptx")
    assert expected[0] == ("KeyError" if short_read else "error")
    assert run("rusty_pptx") == expected


class InterruptedRead(EOFError):
    pass


@pytest.mark.parametrize(
    "error_type", [KeyboardInterrupt, SystemExit, RuntimeError, InterruptedRead]
)
def test_large_member_read_propagates_one_shot_errors(
    tmp_path, monkeypatch, error_type
):
    path = tmp_path / "media.pptx"
    pkg, _ = package_with("pptx", random.Random(4).randbytes(2 << 20))
    pkg.save(str(path))
    original = zipfile.ZipExtFile.read

    def run(lib):
        module = importlib.import_module(lib + ".opc.package")
        error = error_type("member read interrupted")
        requests = []

        def read(stream, size=-1):
            if stream.name == "media0.bin":
                requests.append(size)
                if len(requests) == 1:
                    raise error
            return original(stream, size)

        with monkeypatch.context() as patch, path.open("rb") as stream:
            patch.setattr(zipfile.ZipExtFile, "read", read)
            with pytest.raises(error_type) as raised:
                module.OpcPackage.open(stream)
        assert raised.value is error
        assert len(requests) == 1

    run("pptx")
    run("rusty_pptx")


def test_builtin_stream_budget_counts_actual_bytes_for_an_overstated_member(tmp_path):
    path = tmp_path / "media.pptx"
    pkg, _ = package_with("pptx", b"payload")
    pkg.save(str(path))
    data = bytearray(path.read_bytes())
    header = data.rindex(b"media0.bin") - 46
    assert data[header : header + 4] == b"PK\x01\x02"
    struct.pack_into("<I", data, header + 24, 257 << 20)
    path.write_bytes(data)

    for lib in ("pptx", "rusty_pptx"):
        module = importlib.import_module(lib + ".opc.package")
        with path.open("rb") as stream:
            opened = module.OpcPackage.open(stream)
        assert [part.blob for part in opened.iter_parts()] == [b"payload"]


@pytest.mark.parametrize("kind", ["path", "buffered-random", "custom"])
def test_repeated_directory_name_charges_only_the_last_movie(tmp_path, kind):
    # Every name lookup uses the final directory entry. Five visits must not retain five
    # reservations for its 57 MiB buffer. Each compressed entry stays below the archive cap.
    source = tmp_path / "duplicated.pptx"
    pkg, _ = package_with("pptx", b"old")
    pkg.save(str(source))
    with (
        warnings.catch_warnings(),
        zipfile.ZipFile(source, "a", compression=zipfile.ZIP_DEFLATED) as archive,
    ):
        warnings.filterwarnings("ignore", "Duplicate name", UserWarning)
        for i in range(3):
            archive.writestr("media0.bin", bytes([i]))
        archive.writestr("media0.bin", b"x" * (57 << 20))
        # Keep the source on the descriptor path even though the movie compresses well.
        archive.writestr("padding", b"x" * (3 << 20), compress_type=zipfile.ZIP_STORED)

    def run(lib):
        module = importlib.import_module(lib + ".opc.package")
        if kind == "path":
            pkg = module.OpcPackage.open(str(source))
        elif kind == "buffered-random":
            with source.open("r+b") as stream:
                pkg = module.OpcPackage.open(stream)
        else:

            class Source(io.BytesIO):
                pass

            pkg = module.OpcPackage.open(Source(source.read_bytes()))
        return len(next(iter(pkg.iter_parts())).blob)

    expected = run("pptx")
    assert expected == 57 << 20
    assert run("rusty_pptx") == expected


def test_path_members_are_read_before_part_factory_callbacks(tmp_path, monkeypatch):
    path = tmp_path / "package.pptx"
    package, _ = package_with("pptx", b"payload")
    package.save(str(path))
    data = path.read_bytes()

    def run(lib):
        path.write_bytes(data)
        mod = importlib.import_module(lib + ".opc.package")
        original = mod.PartFactory._part_cls_for
        called = []

        def classify(content_type):
            if not called:
                called.append(content_type)
                with path.open("r+b") as stream:
                    stream.truncate(20)
            return original(content_type)

        with monkeypatch.context() as patch:
            patch.setattr(mod.PartFactory, "_part_cls_for", staticmethod(classify))
            result = mod.OpcPackage.open(str(path))
        assert called
        return [part.blob for part in result.iter_parts()]

    expected = run("pptx")
    assert expected == [b"payload"]
    assert run("rusty_pptx") == expected
