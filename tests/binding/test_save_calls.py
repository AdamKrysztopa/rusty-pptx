"""Saving to a stream makes the calls zipfile makes under `OpcPackage.save` (python-pptx
1.0.2), in the same order, with the same failures and exception chains.

The deflated payloads and the timestamps inside the headers differ (DIV-052), so a call log
keeps each write's record kind and length, and payload writes only as `data`."""

from __future__ import annotations

import io
import warnings
import zipfile

import pytest
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import OpcPackage
from pptx.opc.packuri import PackURI

from tests.binding.test_streams import DECK, describe
from tests.binding_support import native

SIGNATURES = {
    b"PK\x03\x04": "local",
    b"PK\x01\x02": "central",
    b"PK\x05\x06": "end",
    b"PK\x06\x06": "end64",
    b"PK\x06\x07": "locator64",
    b"PK\x07\x08": "descriptor",
}


class Int(int):
    """An int subclass: positions that are not exactly `int`."""


def sink_class(
    *,
    tell=True,
    seek=True,
    flush=True,
    fail=None,
    returns=True,
    count=None,
    position=None,
    lenient_seek=False,
):
    """A stream logging every call. `fail(n)` returns an exception for the n-th write, or
    None; `returns=False` makes write() return None, `count(n)` makes it return that
    instead of the byte count; `position(k, pos)` replaces what the k-th tell() returns;
    `lenient_seek` makes seek() accept floats."""

    def write(self, data):
        self.n_writes += 1
        self.log.append(("write", bytes(data)))
        exc = fail(self.n_writes) if fail else None
        if exc is not None:
            raise exc
        n = self.buf.write(data)
        if not returns:
            return None
        return count(n) if count else n

    def init(self):
        self.buf, self.log, self.n_writes, self.n_tells = io.BytesIO(), [], 0, 0

    def tell_(self):
        self.log.append(("tell",))
        self.n_tells += 1
        pos = self.buf.tell()
        return position(self.n_tells, pos) if position else pos

    def seek_(self, *a):
        self.log.append(("seek", len(a)))
        if lenient_seek:
            a = (int(a[0]), *a[1:])
        return self.buf.seek(*a)

    attrs = {"__init__": init, "write": write}
    if tell:
        attrs["tell"] = tell_
    if seek:
        attrs["seek"] = seek_
    elif tell:

        def unseekable(self, *a):
            self.log.append(("seek", len(a)))
            raise io.UnsupportedOperation("seek")

        attrs["seek"] = unseekable
    if flush:
        attrs["flush"] = lambda self: self.log.append(("flush",))
    return type("Sink", (), attrs)


def normalized(log):
    """Writes become (kind, length); the two writes after a local header are its payload."""
    out, payload = [], 0
    for entry in log:
        if entry[0] != "write":
            out.append(entry)
            payload = 0
            continue
        data = entry[1]
        if payload:
            out.append(("data",))
            payload -= 1
            continue
        kind = SIGNATURES.get(data[:4], "raw")
        out.append((kind, len(data)))
        payload = 2 if kind == "local" else 0
    return out


def run_both(make_sink, prepare=None):
    sides = {}
    for side, pkg in (
        ("upstream", OpcPackage.open(str(DECK))),
        ("ours", native()._TestPackage.open(str(DECK))),
    ):
        if prepare:
            prepare(side, pkg)
        sink = make_sink()
        try:
            pkg.save(sink)
            error = None
        except Exception as exc:  # noqa: BLE001 - the failure is the result
            error = describe(exc)
        sides[side] = (normalized(sink.log), error, sink.buf.getvalue())
    return sides


def members(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return [(i.filename, z.read(i)) for i in z.infolist()]
    except zipfile.BadZipFile as exc:
        return str(exc)


SINKS = {
    "seekable": {},
    "tell without seek": {"seek": False},
    "write-only": {"tell": False, "seek": False},
    "write-only without flush": {"tell": False, "seek": False, "flush": False},
    "write-only, write() returns None": {
        "tell": False,
        "seek": False,
        "returns": False,
    },
    "write-only, write() returns float": {
        "tell": False,
        "seek": False,
        "count": float,
    },
    "write-only, write() returns an int subclass": {
        "tell": False,
        "seek": False,
        "count": Int,
    },
    "seekable, tell() returns float": {"position": lambda k, p: float(p)},
    "seekable, tell() returns float, seek() accepts it": {
        "position": lambda k, p: float(p),
        "lenient_seek": True,
    },
    "seekable, tell() returns an int subclass": {"position": lambda k, p: Int(p)},
    "tell without seek, tell() returns float": {
        "seek": False,
        "position": lambda k, p: float(p),
    },
    "seekable, tell() goes negative at open": {
        "position": lambda k, p: -1 if k == 1 else p
    },
    "seekable, tell() goes negative at the first header": {
        "position": lambda k, p: -1 if k == 2 else p
    },
    "seekable, tell() goes negative after the first member": {
        "position": lambda k, p: -1 if k == 3 else p
    },
    "seekable, tell() goes negative at the end record": {
        "position": lambda k, p: -1 if k == 66 else p
    },
    "seekable, tell() goes negative, seek() accepts it": {
        "position": lambda k, p: -1 if k == 66 else p,
        "lenient_seek": True,
    },
    "seekable, tell() returns float at the end record": {
        "position": lambda k, p: float(p) if k == 66 else p,
        "lenient_seek": True,
    },
    "seekable, tell() returns float from the second member": {
        "position": lambda k, p: float(p) if k >= 4 else p,
        "lenient_seek": True,
    },
    "tell without seek, tell() negative from the second member": {
        "seek": False,
        "position": lambda k, p: -p if k >= 4 else p,
    },
    "tell without seek, tell() huge": {
        "seek": False,
        "position": lambda k, p: p + (1 << 70) if k >= 4 else p,
    },
    "seekable, tell() huge at the end record": {
        "position": lambda k, p: p + (1 << 40) if k == 66 else p,
        "lenient_seek": True,
    },
}


@pytest.mark.parametrize("kind", SINKS)
def test_call_sequence_as_upstream(kind):
    sides = run_both(sink_class(**SINKS[kind]))
    up, us = sides["upstream"], sides["ours"]
    assert us[1] == up[1]
    assert us[0] == up[0]
    assert members(us[2]) == members(up[2])


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 6, 9, 40, 257, 258])
@pytest.mark.parametrize("kind", ["seekable", "write-only"])
def test_write_failing_once_as_upstream(kind, n):
    cls = sink_class(
        **SINKS[kind], fail=lambda i: OSError(f"fail on write {i}") if i == n else None
    )
    sides = run_both(cls)
    up, us = sides["upstream"], sides["ours"]
    assert us[1] == up[1]
    assert us[0] == up[0]
    assert members(us[2]) == members(up[2])


def test_every_write_failing_chains_as_upstream():
    cls = sink_class(fail=lambda i: OSError(f"fail #{i}"))
    sides = run_both(cls)
    assert sides["upstream"][1] == [
        ("builtins", "OSError", "fail #2", None, None),
        ("builtins", "OSError", "fail #1", None, None),
    ]
    assert sides["ours"][:2] == sides["upstream"][:2]


def bad_hyperlink(side, pkg):
    if side == "upstream":
        pkg.main_document_part.relate_to(
            "http://x/\x01", RT.HYPERLINK, is_external=True
        )
    else:
        pkg.add_hyperlink("http://x/\x01")


def test_serialization_failure_leaves_upstream_partial_stream():
    sides = run_both(sink_class(), prepare=bad_hyperlink)
    up, us = sides["upstream"], sides["ours"]
    assert up[1][0][1] == "ValueError"
    assert us[:2] == up[:2]
    assert members(us[2]) == members(up[2])
    assert len(members(up[2])) == 5


def test_serialization_failure_leaves_upstream_partial_file(tmp_path):
    want, got = tmp_path / "upstream.pptx", tmp_path / "ours.pptx"
    up = OpcPackage.open(str(DECK))
    bad_hyperlink("upstream", up)
    us = native()._TestPackage.open(str(DECK))
    bad_hyperlink("ours", us)
    errors = []
    for pkg, path in ((up, want), (us, got)):
        with pytest.raises(ValueError) as info:
            pkg.save(str(path))
        errors.append(describe(info.value))
    assert errors[0] == errors[1]
    assert members(got.read_bytes()) == members(want.read_bytes())


def test_target_that_cannot_open_is_retried_in_exit():
    """`_ZipPkgWriter._zipf` is a lazyproperty: when opening the ZipFile fails at the first
    member, `__exit__` tries again and that error is chained to the first."""

    class Unwritable:
        def __fspath__(self):
            raise OSError("no path for you")

    for pkg in (OpcPackage.open(str(DECK)), native()._TestPackage.open(str(DECK))):
        with pytest.raises(OSError) as info:
            pkg.save(Unwritable())
        assert describe(info.value) == [
            ("builtins", "OSError", "no path for you", None, None),
            ("builtins", "OSError", "no path for you", None, None),
        ]


def test_mutation_from_a_callback_reaches_later_members():
    """Upstream serializes each part when its turn comes, so a change made by write() during
    an earlier member is in the saved presentation part."""
    from pptx import Presentation

    def run(pkg_set, save):
        cls = sink_class()
        sink = cls()
        original = cls.write

        def write(self, data):
            if self.n_writes == 3:
                pkg_set(4242424)
            return original(self, data)

        cls.write = write
        save(sink)
        with zipfile.ZipFile(io.BytesIO(sink.buf.getvalue())) as z:
            return z.read("ppt/presentation.xml").count(b'cx="4242424"')

    prs = Presentation(str(DECK))
    ours = native()._TestPackage.open(str(DECK))
    assert run(lambda v: setattr(prs, "slide_width", v), prs.save) == 1
    assert run(lambda v: setattr(ours, "slide_width", v), ours.save) == 1


def test_open_from_stream_makes_zipfiles_calls():
    class Logged(io.BytesIO):
        def __init__(self, data):
            super().__init__(data)
            self.log = []

        def read(self, n=-1):
            self.log.append(("read", n))
            return super().read(n)

        def seek(self, *a):
            self.log.append(("seek", *a))
            return super().seek(*a)

        def tell(self):
            self.log.append(("tell",))
            return super().tell()

    logs = []
    for open_ in (OpcPackage.open, native()._TestPackage.open):
        stream = Logged(DECK.read_bytes())
        open_(stream)
        logs.append(stream.log)
    assert logs[0] == logs[1]


RENAMES = {
    "member only": [("/docProps/core.xml", "/docProps/thumbnail.jpeg")],
    "member and rels": [("/ppt/slides/slide2.xml", "/ppt/slides/slide1.xml")],
    "content types": [("/docProps/core.xml", "/[Content_Types].xml")],
    "two collisions": [
        ("/docProps/core.xml", "/docProps/thumbnail.jpeg"),
        ("/ppt/slides/slide5.xml", "/ppt/slides/slide4.xml"),
    ],
}
TARGETS = ["str", "Path", "seekable sink", "write-only sink"]


def rename_parts(side, pkg, renames):
    for old, new in renames:
        if side == "upstream":
            (part,) = (p for p in pkg.iter_parts() if p.partname == old)
            part.partname = PackURI(new)
        else:
            pkg.rename_part(old, new)


def save_with_warnings(side, target, renames, action, tmp_path, saves=1):
    """Saves a package whose parts share member names; returns the warnings (class, text,
    file, line), the sink's call log with each warning in its place, the exception chain
    and the archive's members."""
    pkg = (
        OpcPackage.open(str(DECK))
        if side == "upstream"
        else native()._TestPackage.open(str(DECK))
    )
    rename_parts(side, pkg, renames)
    sink = None
    if target in ("str", "Path"):
        path = tmp_path / f"{side}.pptx"
        destination = str(path) if target == "str" else path
    else:
        sink = sink_class(
            **({} if target == "seekable sink" else SINKS["write-only"])
        )()
        destination = sink
    shown, errors = [], []

    def show(message, category, filename, lineno, file=None, line=None):
        shown.append((category.__name__, str(message), filename, lineno))
        if sink is not None:
            sink.log.append(("warn", str(message)))

    with warnings.catch_warnings():
        warnings.simplefilter(action)
        warnings.showwarning = show
        for _ in range(saves):
            try:
                pkg.save(destination)
                errors.append(None)
            except Exception as exc:  # noqa: BLE001 - the failure is the result
                errors.append(describe(exc))
    data = sink.buf.getvalue() if sink is not None else path.read_bytes()
    log = normalized(sink.log) if sink is not None else None
    return shown, log, errors, members(data)


SINKS["write-only"] = {"tell": False, "seek": False}


@pytest.mark.parametrize("action", ["always", "error", "default", "ignore"])
@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("rename", RENAMES)
def test_duplicate_member_names_warn_as_upstream(rename, target, action, tmp_path):
    """`zipfile`'s `_writecheck` warns `Duplicate name: %r` (a UserWarning attributed to
    zipfile.py) after the header offset is read and before the header is written; under
    `-W error` the save fails there. Saving twice shows `default`'s once-per-location rule."""
    sides = {
        side: save_with_warnings(
            side, target, RENAMES[rename], action, tmp_path, saves=2
        )
        for side in ("upstream", "ours")
    }
    up, us = sides["upstream"], sides["ours"]
    if action in ("always", "default"):
        assert up[0], "the collision must warn upstream"
        assert all(row[1].startswith("Duplicate name: ") for row in up[0])
        assert all(row[0] == "UserWarning" for row in up[0])
        assert all(row[2] == zipfile.__file__ for row in up[0])
    if action == "error":
        assert up[2][0] and up[2][0][0][1] == "UserWarning", up[2]
    assert us == up
