"""Native media and OLE code that calls user Python must raise `RecursionError` where python-pptx
does and never overflow the C stack.

Each case runs in a subprocess on python-pptx 1.0.2 and on rusty_pptx at several recursion limits,
reaching the user override directly, through a generator, a subclass `__getattr__`, `islice` and
`map`; a crash is a non-zero return code, and the outcome is compared with the oracle's. The
recursion limit is restored in a `finally` before the subprocess prints. python-pptx itself
overflows the C stack on some chains at limit 100000, and from 10000 before 3.12 (SIGSEGV); there
the candidate must raise `RecursionError`. On every interpreter the outcome of
an oracle that does not crash must be `RecursionError` (the recursive call was reached) and the
candidate must give the same; only the first failing depth is pinned to 3.13 (T13l-39 owns the
3.9 depth).
"""

from __future__ import annotations

import os
import pathlib
import platform
import signal
import subprocess
import sys

import pytest

DECK = (
    pathlib.Path(__file__).resolve().parent
    / "corpus"
    / "upstream"
    / "shp-access-ole-object.pptx"
)

PROBE = r"""
import importlib, io, itertools, sys
root, surface, kind, limit, deck, fail_at = sys.argv[1:7]
limit, fail_at = int(limit), int(fail_at)

def invoke(f):
    return f()

def call(thunk):
    if kind == "direct":
        return thunk()
    if kind == "generator":
        def g():
            yield thunk()
        return next(g())
    if kind == "subclass":
        class Via:
            def __getattr__(s, n): return thunk()
        return Via().x
    if kind == "map":
        return next(map(invoke, [thunk]))
    return next(itertools.islice(map(invoke, [thunk]), 1))

def mod(name):
    return importlib.import_module(root + "." + name)

def blank():
    prs = mod("api").Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    return prs, slide

def stream():
    prs, slide = blank()
    shapes = slide.shapes
    class S(io.BytesIO):
        def read(self, *a):
            return call(lambda: shapes.add_movie(S(b"x"), 0, 0, 1, 1) and b"x")
    return lambda: shapes.add_movie(S(b"x"), 0, 0, 1, 1)

def shapes_part():
    prs, slide = blank()
    sh = mod("shapes.shapetree")
    class Shapes(sh.SlideShapes):
        part = property(lambda self: call(lambda: self.add_movie(io.BytesIO(b"x"), 0, 0, 1, 1)))
    shapes = Shapes(slide.shapes._spTree, slide)
    return lambda: shapes.add_movie(io.BytesIO(b"x"), 0, 0, 1, 1)

def video_sha1():
    prs, slide = blank()
    pkg = slide.part.package
    video = mod("media").Video
    class V(video):
        sha1 = property(lambda self: call(lambda: pkg.get_or_add_media_part(self)))
    return lambda: pkg.get_or_add_media_part(V(b"x", "video/mp4", None))

ole_part_calls = 0
ole_part_marker = RuntimeError("called after the oracle's recursion boundary")

def ole_part():
    prs = mod("api").Presentation(deck)
    frame = next(s for s in prs.slides[0].shapes if type(s).__name__ == "GraphicFrame")
    graphfrm = mod("shapes.graphfrm")
    class Parent:
        @property
        def part(self):
            global ole_part_calls
            ole_part_calls += 1
            if ole_part_calls == fail_at:
                raise ole_part_marker
            return call(lambda: mine.ole_format.blob)
    mine = graphfrm.GraphicFrame(frame._element, Parent())
    return lambda: mine.ole_format.blob

def add_ole(shapes, obj, **kw):
    return shapes.add_ole_object(obj, mod("enum.shapes").PROG_ID.XLSX, 0, 0, **kw)

def ole_object():
    prs, slide = blank()
    shapes = slide.shapes
    class S(io.BytesIO):
        def read(self, *a):
            return call(lambda: add_ole(shapes, S(b"x")) and b"x")
    return lambda: add_ole(shapes, S(b"x"))

def ole_icon():
    prs, slide = blank()
    shapes = slide.shapes
    class I(io.BytesIO):
        def read(self, *a):
            return call(lambda: add_ole(shapes, io.BytesIO(b"x"), icon_file=I(b"i")) and b"i")
    return lambda: add_ole(shapes, io.BytesIO(b"x"), icon_file=I(b"i"))

def ole_shapes_part():
    prs, slide = blank()
    sh = mod("shapes.shapetree")
    class Shapes(sh.SlideShapes):
        part = property(lambda self: call(lambda: add_ole(self, io.BytesIO(b"x"))))
    shapes = Shapes(slide.shapes._spTree, slide)
    return lambda: add_ole(shapes, io.BytesIO(b"x"))

surfaces = dict(stream=stream, shapes_part=shapes_part, video_sha1=video_sha1, ole_part=ole_part,
                ole_object=ole_object, ole_icon=ole_icon, ole_shapes_part=ole_shapes_part)
run = surfaces[surface]()
before = sys.getrecursionlimit()
sys.setrecursionlimit(limit)
try:
    out = "ok " + type(run()).__name__
except RecursionError as exc:
    out = "RecursionError"
    if surface == "ole_part":
        print(str(exc), file=sys.stderr)
except BaseException as exc:
    out = type(exc).__name__
finally:
    sys.setrecursionlimit(before)
print(out)
if surface == "ole_part":
    print(ole_part_calls)
"""

SURFACES = [
    "stream",
    "shapes_part",
    "video_sha1",
    "ole_part",
    "ole_object",
    "ole_icon",
    "ole_shapes_part",
]
KINDS = ["direct", "generator", "subclass", "islice", "map"]
LIMITS = [200, 1000, 10000, 100000]
LOWEST_OVERFLOW = 10000 if sys.version_info < (3, 12) else 100000


def run(root, surface, kind, limit, fail_at=0):
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            PROBE,
            root,
            surface,
            kind,
            str(limit),
            str(DECK),
            str(fail_at),
        ],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    outcome, _, calls = done.stdout.strip().partition("\n")
    return done.returncode, outcome, int(calls or "0"), done.stderr[-400:]


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("surface", SURFACES)
def test_native_recursion_through_user_code_ends_as_the_oracles_does(
    surface, kind, limit
):
    oracle = run("pptx", surface, kind, limit)
    candidate = run("rusty_pptx", surface, kind, limit)
    assert candidate[0] == 0, candidate
    if surface == "ole_part":
        assert candidate[2] > 1, candidate
        if oracle[0] == 0:
            assert oracle[2] > 1, oracle
    if oracle[0] != 0:
        assert oracle[0] == -signal.SIGSEGV and limit >= LOWEST_OVERFLOW, oracle
        assert candidate[1] == "RecursionError", candidate
        return
    assert oracle[1] == "RecursionError", oracle
    assert candidate[1] == oracle[1], (candidate, oracle)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("limit", [200, 201, 202, 203, 204, 205, 1000])
def test_ole_part_callback_stops_at_the_oracles_boundary(kind, limit):
    oracle = run("pptx", "ole_part", kind, limit)
    assert oracle[0:2] == (0, "RecursionError") and oracle[2] > 1, oracle
    fail_at = oracle[2] + 1
    candidate = run("rusty_pptx", "ole_part", kind, limit, fail_at)
    assert candidate[:3] == oracle[:3], (candidate, oracle)


def test_ole_part_recursion_diagnostic():
    oracle = run("pptx", "ole_part", "direct", 200)
    candidate = run("rusty_pptx", "ole_part", "direct", 200)
    assert oracle[:2] == candidate[:2] == (0, "RecursionError")
    if (
        sys.version_info[:3] == (3, 9, 25)
        and sys.platform == "darwin"
        and platform.machine() == "arm64"
    ):
        # DIV-324. Both reject the same callback at the same depth.
        assert (
            oracle[3]
            == "maximum recursion depth exceeded while calling a Python object\n"
        )
        assert candidate[3] == "maximum recursion depth exceeded\n"
    elif sys.version_info[:2] == (3, 13):
        assert oracle[3] == candidate[3]


DEPTH = r"""
import importlib, io, sys
root, surface, limit = sys.argv[1], sys.argv[2], int(sys.argv[3])
def mod(n): return importlib.import_module(root + "." + n)
prs = mod("api").Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])
shapes = slide.shapes
count = [0]
if surface == "stream":
    class S(io.BytesIO):
        def read(self, *a):
            count[0] += 1
            shapes.add_movie(S(b"x"), 0, 0, 1, 1)
            return b"x"
    go = lambda: shapes.add_movie(S(b"x"), 0, 0, 1, 1)
elif surface == "poster":
    class P(io.BytesIO):
        def read(self, *a):
            count[0] += 1
            shapes.add_movie(io.BytesIO(b"x"), 0, 0, 1, 1, P(b"p"))
            return b"x"
    go = lambda: shapes.add_movie(io.BytesIO(b"x"), 0, 0, 1, 1, P(b"p"))
elif surface == "mime":
    class M(str):
        def __hash__(self):
            count[0] += 1
            shapes.add_movie(io.BytesIO(b"x"), 0, 0, 1, 1, None, M("video/mp4"))
            return 1
    go = lambda: shapes.add_movie(io.BytesIO(b"x"), 0, 0, 1, 1, None, M("video/mp4"))
elif surface == "shapes_part":
    sh = mod("shapes.shapetree")
    class Shapes(sh.SlideShapes):
        @property
        def part(self):
            count[0] += 1
            return self.add_movie(io.BytesIO(b"x"), 0, 0, 1, 1)
    inner = Shapes(shapes._spTree, slide)
    go = lambda: inner.add_movie(io.BytesIO(b"x"), 0, 0, 1, 1)
elif surface == "ole_object":
    member = mod("enum.shapes").PROG_ID.XLSX
    class S(io.BytesIO):
        def read(self, *a):
            count[0] += 1
            shapes.add_ole_object(S(b"x"), member, 0, 0)
            return b"x"
    go = lambda: shapes.add_ole_object(S(b"x"), member, 0, 0)
elif surface == "ole_icon":
    member = mod("enum.shapes").PROG_ID.XLSX
    class I(io.BytesIO):
        def read(self, *a):
            count[0] += 1
            shapes.add_ole_object(io.BytesIO(b"x"), member, 0, 0, icon_file=I(b"i"))
            return b"x"
    go = lambda: shapes.add_ole_object(io.BytesIO(b"x"), member, 0, 0, icon_file=I(b"i"))
elif surface == "ole_shapes_part":
    member = mod("enum.shapes").PROG_ID.XLSX
    sh = mod("shapes.shapetree")
    class Shapes(sh.SlideShapes):
        @property
        def part(self):
            count[0] += 1
            return self.add_ole_object(io.BytesIO(b"x"), member, 0, 0)
    inner = Shapes(shapes._spTree, slide)
    go = lambda: inner.add_ole_object(io.BytesIO(b"x"), member, 0, 0)
else:
    pkg = slide.part.package
    class V(mod("media").Video):
        @property
        def sha1(self):
            count[0] += 1
            return pkg.get_or_add_media_part(self)
    go = lambda: pkg.get_or_add_media_part(V(b"x", "video/mp4", None))
before = sys.getrecursionlimit()
sys.setrecursionlimit(limit)
try:
    go()
except RecursionError:
    pass
finally:
    sys.setrecursionlimit(before)
print(count[0])
"""

DEPTH_SURFACES = [
    "stream",
    "poster",
    "mime",
    "shapes_part",
    "video_sha1",
    "ole_object",
    "ole_icon",
    "ole_shapes_part",
]


def depth(root, surface, limit):
    done = subprocess.run(
        [sys.executable, "-I", "-c", DEPTH, root, surface, str(limit)],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-400:]
    return int(done.stdout.strip())


@pytest.mark.skipif(
    sys.version_info[:2] != (3, 13),
    reason="the depths are measured on 3.13; before 3.12 the limit shares one budget with C calls (T13l-39)",
)
@pytest.mark.parametrize("limit", [200, 1000])
@pytest.mark.parametrize("surface", DEPTH_SURFACES)
def test_the_first_failing_depth_is_the_oracles(surface, limit):
    # a native entry holds C units the interpreter rounds up: the kit's own chains differ by one
    # level at limit 1000 (video_sha1 has no charge of this task's)
    assert abs(depth("rusty_pptx", surface, limit) - depth("pptx", surface, limit)) <= 1
