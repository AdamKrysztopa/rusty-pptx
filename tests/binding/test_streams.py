"""Open sources and save targets of the package handle, against `OpcPackage.open/save` of
python-pptx 1.0.2 (probed: zipfile drives a stream with seek(0, 2), tell, seek, read and
seekable on open, and write then flush on save)."""

from __future__ import annotations

import io
import pathlib
import zipfile

import pytest
from pptx.opc.package import OpcPackage

from tests.binding_support import native
from tests.oracle.canon import compare

REPO = pathlib.Path(__file__).resolve().parents[2]
DECK = REPO / "tests" / "corpus" / "upstream" / "act-props.pptm"


def ours(src):
    return native()._TestPackage.open(src)


def saved(pkg) -> bytes:
    out = io.BytesIO()
    pkg.save(out)
    return out.getvalue()


def describe(exc):
    """Class, message, errno and filename of `exc` and of each exception in its context."""
    out = []
    while exc is not None:
        out.append(
            (
                type(exc).__module__.replace("rusty_pptx", "pptx"),
                type(exc).__qualname__,
                str(exc),
                getattr(exc, "errno", None),
                getattr(exc, "filename", None),
            )
        )
        exc = exc.__context__
    return out


def outcome(fn, *args):
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - the failure is the result
        return describe(exc)
    return "ok"


def extracted(tmp_path) -> pathlib.Path:
    root = tmp_path / "extracted"
    with zipfile.ZipFile(DECK) as z:
        z.extractall(root)
    return root


def prefixed_stream():
    stream = io.BytesIO(b"JUNK" + DECK.read_bytes())
    stream.seek(4)
    return stream


class LoggingReader:
    def __init__(self, data):
        self._b = io.BytesIO(data)
        self.calls = []

    def read(self, n=-1):
        self.calls.append("read")
        return self._b.read(n)

    def seek(self, *args):
        self.calls.append("seek")
        return self._b.seek(*args)

    def tell(self):
        self.calls.append("tell")
        return self._b.tell()

    def seekable(self):
        return True


SOURCES = {
    "str": lambda tmp: str(DECK),
    "Path": lambda tmp: DECK,
    "binary file": lambda tmp: open(DECK, "rb"),  # noqa: SIM115 - closed by the test
    "BytesIO": lambda tmp: io.BytesIO(DECK.read_bytes()),
    "BytesIO positioned after a prefix": lambda tmp: prefixed_stream(),
    "file-like": lambda tmp: LoggingReader(DECK.read_bytes()),
    "extracted directory (str)": lambda tmp: str(extracted(tmp)),
}


@pytest.mark.parametrize("kind", SOURCES)
def test_open_source_saves_as_upstream(kind, tmp_path):
    want = saved(OpcPackage.open(SOURCES[kind](tmp_path)))
    src = SOURCES[kind](tmp_path)
    got = saved(ours(src))
    assert compare(want, got) == []
    if hasattr(src, "closed"):
        assert not src.closed
        src.close()


class BytesPath:
    def __init__(self, path):
        self._path = path

    def __fspath__(self):
        return bytes(self._path)


class NoSeek:
    def read(self, n=-1):
        return b""


class NoSeekable:
    def __init__(self, data):
        self._b = io.BytesIO(data)

    def read(self, n=-1):
        return self._b.read(n)

    def seek(self, *args):
        return self._b.seek(*args)

    def tell(self):
        return self._b.tell()


FAILING_SOURCES = {
    "str missing": lambda tmp: str(tmp / "missing.pptx"),
    "Path missing": lambda tmp: tmp / "missing.pptx",
    "Path to a directory": lambda tmp: tmp,
    "Path to a non-zip file": lambda tmp: _write(tmp / "notzip", b"hello"),
    "str to a non-zip file": lambda tmp: str(_write(tmp / "notzip", b"hello")),
    "BytesIO non-zip": lambda tmp: io.BytesIO(b"hello"),
    "bytes": lambda tmp: DECK.read_bytes(),
    "stream without seek": lambda tmp: NoSeek(),
    "stream without seekable": lambda tmp: NoSeekable(DECK.read_bytes()),
    "path-like whose __fspath__ is bytes": lambda tmp: BytesPath(DECK),
}


def _write(path, data):
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("kind", FAILING_SOURCES)
def test_open_failure_as_upstream(kind, tmp_path):
    want = outcome(OpcPackage.open, FAILING_SOURCES[kind](tmp_path))
    got = outcome(ours, FAILING_SOURCES[kind](tmp_path))
    assert want != "ok"
    assert got == want


class WriteOnly:
    def __init__(self):
        self.chunks = []

    def write(self, b):
        self.chunks.append(bytes(b))
        return len(b)


class WriteFlush(WriteOnly):
    flushed = 0

    def flush(self):
        self.flushed += 1


def test_save_targets(tmp_path):
    pkg = ours(str(DECK))
    want = saved(OpcPackage.open(str(DECK)))
    pkg.save(str(tmp_path / "a.pptx"))
    pkg.save(tmp_path / "b.pptx")
    for name in ("a.pptx", "b.pptx"):
        assert compare(want, (tmp_path / name).read_bytes()) == []
    upstream = io.BytesIO(b"ABC")
    upstream.seek(3)
    OpcPackage.open(str(DECK)).save(upstream)
    stream = io.BytesIO(b"ABC")
    stream.seek(3)
    pkg.save(stream)
    assert stream.getvalue()[:5] == b"ABCPK" and not stream.closed
    assert compare(upstream.getvalue(), stream.getvalue()) == []
    offsets = [
        [i.header_offset for i in zipfile.ZipFile(s).infolist()][:2]
        for s in (upstream, stream)
    ]
    assert offsets[0][0] == offsets[1][0] == 3, offsets
    writer = WriteFlush()
    pkg.save(writer)
    assert writer.flushed == 1
    assert compare(want, b"".join(writer.chunks)) == []


def test_save_same_path_it_was_opened_from(tmp_path):
    path = tmp_path / "deck.pptx"
    path.write_bytes(DECK.read_bytes())
    pkg = ours(str(path))
    pkg.save(str(path))
    assert compare(saved(OpcPackage.open(str(DECK))), path.read_bytes()) == []


FAILING_TARGETS = {
    "write-only stream without flush": lambda tmp: WriteOnly(),
    "str in a missing directory": lambda tmp: str(tmp / "nodir" / "x.pptx"),
    "Path in a missing directory": lambda tmp: tmp / "nodir" / "x.pptx",
    "str naming a directory": lambda tmp: str(tmp),
    "path-like whose __fspath__ is bytes": lambda tmp: BytesPath(tmp / "x.pptx"),
}


@pytest.mark.parametrize("kind", FAILING_TARGETS)
def test_save_failure_as_upstream(kind, tmp_path):
    want = outcome(OpcPackage.open(str(DECK)).save, FAILING_TARGETS[kind](tmp_path))
    got = outcome(ours(str(DECK)).save, FAILING_TARGETS[kind](tmp_path))
    assert want != "ok"
    assert got == want


class Boom(Exception):
    pass


def test_read_callback_exception_propagates_unchanged():
    raised = Boom("from read")

    class Failing(LoggingReader):
        def read(self, n=-1):
            raise raised

    with pytest.raises(Boom) as info:
        ours(Failing(DECK.read_bytes()))
    assert info.value is raised


def test_write_callback_exception_propagates_unchanged():
    raised = Boom("from write")

    class Failing(WriteFlush):
        def write(self, b):
            raise raised

    with pytest.raises(Boom) as info:
        ours(str(DECK)).save(Failing())
    assert info.value is raised


def test_read_returning_bytearray_is_accepted():
    class ByteArrayReader(LoggingReader):
        def read(self, n=-1):
            return bytearray(super().read(n))

    assert (
        compare(
            saved(OpcPackage.open(str(DECK))),
            saved(ours(ByteArrayReader(DECK.read_bytes()))),
        )
        == []
    )


def open_cases():
    from tests.opc.test_open_errors import CASES

    return sorted(CASES.items())


def sources_of(data, tmp_path):
    path = tmp_path / "case.pptx"
    path.write_bytes(data)
    return {
        "str": lambda: str(path),
        "Path": lambda: path,
        "BytesIO": lambda: io.BytesIO(data),
    }


def scrubbed(result, tmp_path):
    """Exception class name, message, errno and filename of each exception in the chain
    (the module differs for lxml errors, which pptx re-exports)."""
    if result == "ok":
        return result
    return [
        tuple(str(f).replace(str(tmp_path), "<tmp>") for f in row[1:]) for row in result
    ]


@pytest.mark.parametrize(
    ("label", "data"), open_cases(), ids=[c[0] for c in open_cases()]
)
def test_str_and_pathlike_readers_agree(label, data, tmp_path):
    """R35: the reader follows the running interpreter, whatever the input type. Each input
    type behaves as python-pptx's does for the same input, and a damaged archive is not
    opened through one type and refused through another."""
    sources = sources_of(data, tmp_path)
    got = {k: scrubbed(outcome(ours, make()), tmp_path) for k, make in sources.items()}
    want = {
        k: scrubbed(outcome(OpcPackage.open, make()), tmp_path)
        for k, make in sources.items()
    }
    assert got == want
    assert len({v == "ok" for v in got.values()}) == 1, got
