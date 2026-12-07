"""Native code that recurses through user Python must raise `RecursionError`, never overflow the C stack.

Each case runs in a subprocess on python-pptx 1.0.2 and on rusty_pptx; a crash is a non-zero
return code (SIGSEGV, 139 on macOS and Linux).
"""

from __future__ import annotations

import os
import resource
import subprocess
import sys

import pytest

from tests.probe_stack import argv

SMALL_STACK = 6 * 1024 * 1024
# CPython 3.14.10 lets some property chains run past the recursion limit: a plain Python class like
# Subshape first fails at 337, 1017 and 10027 for limits 200, 1000 and 10000. rusty_pptx stops at
# limit - 1, as both libraries do on 3.12 and 3.13.
PAST_THE_LIMIT = sys.version_info >= (3, 14)

PROBE = r"""
import importlib, itertools, operator, sys
root, surface, kind, limit, depth = sys.argv[1:6]
limit, depth = int(limit), int(depth)

def call(thunk):
    if kind == "direct":
        return thunk()
    if kind == "pygen":
        def g():
            yield thunk()
        return next(g())
    if kind == "pyit":
        class It:
            def __iter__(s): return s
            def __next__(s): return thunk()
        return next(It())
    if kind == "pyattr":
        class Via:
            def __getattr__(s, n): return thunk()
        return Via().x
    invoke = getattr(operator, "call", None) or type(thunk).__call__
    if kind == "cmap":
        return next(map(invoke, [thunk]))
    return next(itertools.islice(map(invoke, [thunk]), 1))

def mod(name):
    return importlib.import_module(root + "." + name)

def categories(sub):
    data = mod("chart.data")
    cats = data.Categories()
    first = last = sub("x", cats)
    cats._categories.append(first)
    for _ in range(max(depth, 1) - 1):
        child = sub("x", last)
        last._sub_categories.append(child)
        last = child
    if depth == 0:
        first._sub_categories.append(first)
    return cats, last

def chart():
    data = mod("chart.data")
    class Sub(data.Category):
        @property
        def depth(self):
            return call(lambda: super(Sub, self).depth)
    cats, _ = categories(Sub)
    return lambda: cats.depth

def chart_leaf():
    data = mod("chart.data")
    class Sub(data.Category):
        @property
        def leaf_count(self):
            return call(lambda: super(Sub, self).leaf_count)
    cats, _ = categories(Sub)
    return lambda: cats.leaf_count

def chart_index():
    data = mod("chart.data")
    class Sub(data.Category):
        def index(self, sub_category):
            return call(lambda: super(Sub, self).index(sub_category))
    _, last = categories(Sub)
    return lambda: last.idx

def placeholder():
    ph, sh, ox = mod("shapes.placeholder"), mod("shapes.autoshape"), mod("oxml")
    class Loop(ph._InheritsDimensions, sh.Shape):
        nxt = None
        _base_placeholder = property(lambda self: self.nxt)
        def _inherited_value(self, attr):
            return call(lambda: super(Loop, self)._inherited_value(attr))
    def make():
        el = ox.parse_xml(
            '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:nvSpPr/><p:spPr/></p:sp>"
        )
        return Loop(el, None)
    first = cur = make()
    for _ in range(depth - 1):
        cur.nxt = make()
        cur = cur.nxt
    return lambda: first.height

def connector():
    cn = mod("shapes.connector")
    class C(cn.Connector):
        _element = property(lambda self: call(lambda: self.begin_x), lambda self, v: None)
    c = C("e", "p")
    return lambda: c.begin_x

def freeform():
    ff = mod("shapes.freeform")
    class R(ff.FreeformBuilder):
        x = property(lambda self: call(lambda: ff.FreeformBuilder.shape_offset_x.__get__(self)))
    b = R(None, 0, 0, 1, 1)
    b._drawing_operations.append(b)
    return lambda: b.shape_offset_x

def part(module, name, user_class):
    def build():
        base = getattr(mod(module), name)
        if user_class:
            class S(base):
                part = property(lambda self: call(lambda: super(S, self).part))
        else:
            S = base
        class End:
            part = "PART"
        node = End()
        for _ in range(max(depth, 1)):
            node = S(node) if name == "Subshape" else S(None, node)
        if depth == 0:
            node._parent = node
        return lambda: node.part
    return build

surfaces = {
    "chart": chart,
    "chart_leaf": chart_leaf,
    "chart_index": chart_index,
    "placeholder": placeholder,
    "connector": connector,
    "freeform": freeform,
    "base_shape": part("shapes.base", "BaseShape", False),
    "base_shape_user": part("shapes.base", "BaseShape", True),
    "subshape": part("shapes", "Subshape", False),
    "subshape_user": part("shapes", "Subshape", True),
    "proxy": part("shared", "ParentedElementProxy", False),
    "proxy_user": part("shared", "ParentedElementProxy", True),
}
run = surfaces[surface]()
sys.setrecursionlimit(limit)
try:
    print("ok", repr(run())[:30])
except RecursionError:
    print("RecursionError")
except BaseException as exc:
    print(type(exc).__name__)
"""

FOREIGN = r"""import importlib, sys, threading
root, case, limit, depth = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
thread_stack = int(sys.argv[5]) if len(sys.argv) > 5 else 0
sys.setrecursionlimit(limit)
text = importlib.import_module(root + ".text.text")
base = importlib.import_module(root + ".shapes.base")

class Anything:
    def __getattr__(self, name):
        return lambda *args: Anything()

def make(kind, element):
    if kind == "font":
        return text.Font(element)
    if kind == "shape":
        return base.BaseShape(element, None)
    return text.TextFrame(element, None)

KIND, ACTION = {
    "font_get": ("font", "bold"),
    "font_set": ("font", "set_bold"),
    "shape_get": ("shape", "left"),
    "shape_set": ("shape", "set_left"),
    "frame_call": ("frame", "clear"),
}[case]

def act(obj):
    if ACTION == "bold":
        return obj.bold
    if ACTION == "set_bold":
        obj.bold = True
    elif ACTION == "left":
        return obj.left
    elif ACTION == "set_left":
        obj.left = 5
    else:
        return obj.clear()

class Foreign:
    def __init__(self, d):
        object.__setattr__(self, "d", d)
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if self.d == 0:
            return Anything() if KIND == "frame" else 5
        if KIND == "frame":
            return lambda *args: act(make(KIND, Foreign(self.d - 1)))
        return act(make(KIND, Foreign(self.d - 1)))
    def __setattr__(self, name, value):
        if self.d:
            act(make(KIND, Foreign(self.d - 1)))

out = []


def work():
    try:
        result = act(make(KIND, Foreign(depth)))
        out.append("value " + type(result).__name__)
    except RecursionError:
        out.append("RecursionError")
    except BaseException as exc:
        out.append(type(exc).__name__)


if thread_stack:
    threading.stack_size(thread_stack)
    worker = threading.Thread(target=work)
    worker.start()
    worker.join()
else:
    work()
print(out[0])
"""

FIRST_FAILING = r"""
import sys
from {lib}.shapes.base import BaseShape
from {lib}.shapes import Subshape
from {lib}.shared import ParentedElementProxy

class End:
    part = "PART"

def first_failing(build, limit):
    nodes = [End()]
    for _ in range(limit + 200):
        nodes.append(build(nodes[-1]))
    sys.setrecursionlimit(limit)
    lo, hi = 1, limit + 200
    while lo < hi:
        mid = (lo + hi) // 2
        try:
            nodes[mid].part
            lo = mid + 1
        except RecursionError:
            hi = mid
    return lo

for limit in (200, 1000):
    print(limit,
          first_failing(lambda p: BaseShape(None, p), limit),
          first_failing(lambda p: Subshape(p), limit),
          first_failing(lambda p: ParentedElementProxy(None, p), limit))
"""


def run(root, surface, kind, limit, depth, stack=None):
    def small_stack():
        if stack is not None:
            resource.setrlimit(
                resource.RLIMIT_STACK,
                (stack, resource.getrlimit(resource.RLIMIT_STACK)[1]),
            )

    done = subprocess.run(
        argv(PROBE, root, surface, kind, str(limit), str(depth), roomy=stack is None),
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        preexec_fn=small_stack if stack is not None else None,
    )
    return done.returncode, done.stdout.strip()


@pytest.mark.parametrize("limit", [1000, 10000, 100000])
@pytest.mark.parametrize("depth", [10000, 50000, 0])
@pytest.mark.parametrize("surface", ["base_shape", "subshape", "proxy"])
def test_parent_chain_of_native_parts_matches_upstream(surface, depth, limit):
    expected = run("pptx", surface, "direct", limit, depth)
    assert expected[0] == 0
    got = run("rusty_pptx", surface, "direct", limit, depth)
    if PAST_THE_LIMIT and surface != "base_shape" and depth == limit:
        assert (expected, got) == ((0, "ok 'PART'"), (0, "RecursionError"))
    else:
        assert got == expected


@pytest.mark.parametrize("limit", [1000, 10000, 100000])
@pytest.mark.parametrize(
    "kind", ["direct", "pygen", "pyit", "pyattr", "cmap", "cislice"]
)
@pytest.mark.parametrize("surface", ["base_shape_user", "subshape_user", "proxy_user"])
def test_parent_chain_through_user_parts_does_not_crash(surface, kind, limit):
    code, out = run("rusty_pptx", surface, kind, limit, 50000)
    assert (code, out.split()[0]) == (0, "RecursionError")


FREED = r"""
import sys
from {lib}.shapes import Subshape
from {lib}.shared import ParentedElementProxy

class End:
    part = "PART"

for make in (lambda p: Subshape(p), lambda p: ParentedElementProxy(None, p)):
    node = End()
    for _ in range(300000):
        node = make(node)
    del node
print("freed")
"""


@pytest.mark.parametrize("root", ["pptx", "rusty_pptx"])
def test_deep_parent_chain_is_freed_without_recursing(root):
    done = subprocess.run(
        [sys.executable, "-I", "-c", FREED.format(lib=root)],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert (done.returncode, done.stdout.strip()) == (0, "freed")


@pytest.mark.parametrize("surface", ["base_shape", "subshape", "proxy"])
def test_parent_chain_fails_at_the_depth_upstream_fails(surface):
    def first_failing(root):
        done = subprocess.run(
            [sys.executable, "-I", "-c", FIRST_FAILING.format(lib=root)],
            env={"PYTHONPATH": os.pathsep.join(sys.path)},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert done.returncode == 0, done.stderr[-500:]
        return done.stdout.split("\n")

    ours, upstream = first_failing("rusty_pptx"), first_failing("pptx")
    if not PAST_THE_LIMIT:
        assert ours == upstream
        return
    assert ours == ["200 198 199 199", "1000 998 999 999", ""]
    for mine, theirs in zip(ours[:2], upstream[:2], strict=True):
        mine, theirs = mine.split(), theirs.split()
        assert theirs[:2] == mine[:2]
        assert all(int(t) > int(m) for m, t in zip(mine[2:], theirs[2:], strict=True))


@pytest.mark.parametrize("limit", [10000, 100000])
@pytest.mark.parametrize(
    "kind", ["direct", "pygen", "pyit", "pyattr", "cmap", "cislice"]
)
@pytest.mark.parametrize(
    "surface",
    ["chart", "chart_leaf", "chart_index", "placeholder", "connector", "freeform"],
)
def test_python_intermediaries_do_not_overflow_a_small_stack(surface, kind, limit):
    depth = 0 if surface in ("connector", "freeform") else 50000
    code, out = run("rusty_pptx", surface, kind, limit, depth, stack=SMALL_STACK)
    assert (code, out.split()[0]) == (0, "RecursionError")


def small_stack(stack):
    def apply():
        hard = resource.getrlimit(resource.RLIMIT_STACK)[1]
        resource.setrlimit(resource.RLIMIT_STACK, (stack, hard))

    return apply


def run_foreign(root, case, limit, depth, stack=None, thread=0):
    done = subprocess.run(
        argv(
            FOREIGN,
            root,
            case,
            str(limit),
            str(depth),
            str(thread),
            roomy=stack is None and not thread,
        ),
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        preexec_fn=small_stack(stack) if stack is not None else None,
    )
    return done.returncode, done.stdout.strip()


@pytest.mark.parametrize("limit", [1000, 10000, 100000])
@pytest.mark.parametrize("depth", [3000, 4900, 10000, 50000])
@pytest.mark.parametrize("case", ["font_get", "font_set", "shape_get", "shape_set"])
def test_accessors_on_a_foreign_element_do_not_overflow_the_stack(case, depth, limit):
    code, out = run_foreign("rusty_pptx", case, limit, depth)
    assert code == 0, (code, out)
    upstream_code, upstream = run_foreign("pptx", case, limit, depth)
    assert upstream_code == 0
    if upstream == "RecursionError" and depth >= 10000:
        assert out == "RecursionError"


AUDIT = r"""
import importlib, sys
root, case, limit = sys.argv[1], sys.argv[2], int(sys.argv[3])

def build():
    if case == "color_brightness":
        c = importlib.import_module(root + ".dml.color").ColorFormat(None, None)
        c._color = c
        return lambda: c.brightness
    if case == "color_rgb":
        c = importlib.import_module(root + ".dml.color").ColorFormat(None, None)
        c._color = c
        return lambda: c.rgb
    if case == "fill_type":
        x = importlib.import_module(root + ".dml.fill").FillFormat(None, None)
        x._fill = x
        return lambda: x.type
    if case == "fill_fore_color":
        x = importlib.import_module(root + ".dml.fill").FillFormat(None, None)
        x._fill = x
        return lambda: x.fore_color
    text = importlib.import_module(root + ".text.text")
    if case == "paragraph_text":
        class E:
            pass
        p = text._Paragraph(None, None)
        e = E()
        e.content_children = (p,)
        p._element = e
        return lambda: p.text
    class T(text.TextFrame):
        @property
        def paragraphs(self):
            return (self,)
    t = T(None, None)
    return lambda: t.text

run = build()
sys.setrecursionlimit(limit)
try:
    print("value", type(run()).__name__)
except RecursionError:
    print("RecursionError")
except BaseException as exc:
    print(type(exc).__name__)
"""


@pytest.mark.parametrize("limit", [50, 1000, 10000, 100000])
@pytest.mark.parametrize(
    "case",
    [
        "color_brightness",
        "color_rgb",
        "fill_type",
        "fill_fore_color",
        "paragraph_text",
        "frame_text",
    ],
)
def test_native_getters_that_forward_to_themselves_raise_recursion_error(case, limit):
    def run_audit(root):
        done = subprocess.run(
            argv(AUDIT, root, case, str(limit)),
            env={"PYTHONPATH": os.pathsep.join(sys.path)},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return done.returncode, done.stdout.strip()

    assert run_audit("pptx") == (0, "RecursionError")
    assert run_audit("rusty_pptx") == (0, "RecursionError")


@pytest.mark.parametrize("depth", [4900, 50000])
@pytest.mark.parametrize("case", ["font_get", "font_set", "shape_get", "shape_set"])
def test_accessors_on_a_foreign_element_do_not_overflow_a_small_stack(case, depth):
    code, out = run_foreign("rusty_pptx", case, 100000, depth, stack=SMALL_STACK)
    assert (code, out) == (0, "RecursionError")


ADOPT = r"""
import importlib, sys
root, depth, limit = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
sys.setrecursionlimit(limit)
opc = importlib.import_module(root + ".opc.package")
packuri = importlib.import_module(root + ".opc.packuri")
constants = importlib.import_module(root + ".opc.constants")
prs = importlib.import_module(root).Presentation()
parts = [
    opc.Part(packuri.PackURI("/ppt/x/p%d.bin" % i), "application/octet-stream", None, b"")
    for i in range(depth)
]
for a, b in zip(parts, parts[1:]):
    a.relate_to(b, constants.RELATIONSHIP_TYPE.IMAGE)
try:
    prs.part.relate_to(parts[0], constants.RELATIONSHIP_TYPE.IMAGE)
    print("related")
except RecursionError:
    print("RecursionError")
"""


@pytest.mark.parametrize("limit", [1000, 100000])
@pytest.mark.parametrize("depth", [900, 1000, 1100, 20000, 150000])
def test_joining_a_long_chain_of_local_parts_answers_as_upstream_does(depth, limit):
    def run_adopt(root):
        done = subprocess.run(
            [sys.executable, "-I", "-c", ADOPT, root, str(depth), str(limit)],
            env={"PYTHONPATH": os.pathsep.join(sys.path)},
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        return done.returncode, done.stdout.strip()

    assert run_adopt("pptx") == (0, "related")
    assert run_adopt("rusty_pptx") == (0, "related")


ITERTEXT = r"""
import importlib, sys, threading
root, depth, stack = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
xmlchemy = importlib.import_module(root + ".oxml.xmlchemy")
top = node = xmlchemy.OxmlElement("a:p")
for _ in range(depth):
    child = xmlchemy.OxmlElement("a:r")
    node.append(child)
    node = child
result = []

def work():
    try:
        result.append(len(list(top.itertext())))
    except BaseException as exc:
        result.append(type(exc).__name__)

if stack:
    threading.stack_size(stack)
thread = threading.Thread(target=work)
thread.start()
thread.join()
print(result[0])
"""


@pytest.mark.parametrize(
    ("depth", "stack"), [(5000, 1 << 20), (20000, 1 << 20), (100000, 0)]
)
def test_itertext_over_a_deep_tree_does_not_overflow_the_stack(depth, stack):
    done = subprocess.run(
        [sys.executable, "-I", "-c", ITERTEXT, "rusty_pptx", str(depth), str(stack)],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-300:]


GROUPS = r"""
import importlib, sys
root, depth, limit = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
prs = importlib.import_module(root).Presentation()
shapes = prs.slides.add_slide(prs.slide_layouts[6]).shapes
group = shapes.add_group_shape()
for _ in range(depth):
    group = group.shapes.add_group_shape()
sys.setrecursionlimit(limit)
try:
    group.shapes.add_shape(1, 0, 0, 10, 10)
    print("added")
except RecursionError:
    print("RecursionError")
sys.setrecursionlimit(100000)
extents = []
node = group._element
while node is not None and node.tag.endswith("}grpSp"):
    extents.append((node.chExt.xml, node.chOff.xml))
    node = node.getparent()
import hashlib

print(len(extents), hashlib.sha1(repr(extents).encode()).hexdigest())
"""


@pytest.mark.parametrize(
    ("depth", "limit"),
    [(301, 200), (301, 314), (301, 315), (301, 316), (301, 1000), (50, 1000)],
)
def test_recalculating_extents_climbs_as_many_groups_as_upstream_frames(depth, limit):
    def run_groups(root):
        done = subprocess.run(
            [sys.executable, "-I", "-c", GROUPS, root, str(depth), str(limit)],
            env={"PYTHONPATH": os.pathsep.join(sys.path)},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return done.returncode, done.stdout.strip()

    assert run_groups("rusty_pptx") == run_groups("pptx")


@pytest.mark.parametrize("case", ["font_get", "font_set", "shape_get", "shape_set"])
def test_accessors_on_a_foreign_element_survive_a_1mib_thread_at_the_default_limit(
    case,
):
    assert run_foreign("rusty_pptx", case, 1000, 50000, thread=1 << 20) == (
        0,
        "RecursionError",
    )


@pytest.mark.parametrize("limit", [1000, 10000, 100000])
@pytest.mark.parametrize("depth", [3000, 4900])
@pytest.mark.parametrize("case", ["font_get", "font_set", "shape_get", "shape_set"])
def test_foreign_accessor_outcomes_at_depths_around_the_c_limit(case, depth, limit):
    code, out = run_foreign("rusty_pptx", case, limit, depth)
    upstream = run_foreign("pptx", case, limit, depth)[1]
    assert code == 0
    assert out == upstream or (out == "RecursionError" and limit >= 10000)
    if limit == 1000:
        assert out == upstream


GAPS = r"""

import importlib, sys, threading
root, case, limit, depth, stack = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
def m(n): return importlib.import_module(root + "." + n)

def build():
    if case == "prs_save":
        P0 = m("presentation").Presentation
        class P(P0):
            part = property(lambda s: s)
        p = P(None, None)
        return lambda: p.save("x")
    if case == "shape_set_text":
        S0 = m("shapes.autoshape").Shape
        class S(S0):
            text_frame = property(lambda s: s)
        s = S(None, None)
        def f(): s.text = "x"
        return f
    if case == "hyperlink_address":
        H = m("text.text")._Hyperlink
        class Rid: rId = "rId1"
        class Part:
            def __init__(s, d): s.d = d
            def target_ref(s, rid):
                return mk(s.d - 1).address if s.d else "end"
        class HH(H):
            _hlinkClick = property(lambda s: Rid())
            part = property(lambda s: s._p)
        def mk(d):
            h = HH(None, None); h._p = Part(d); return h
        h = mk(depth)
        return lambda: h.address
    if case == "space_before_set":
        Pg = m("text.text")._Paragraph
        class PPr:
            def __init__(s, d): object.__setattr__(s, "d", d)
            def __setattr__(s, n, v):
                if s.d: mk(s.d - 1).space_before = v
        class P_:
            def __init__(s, d): s.d = d
            def get_or_add_pPr(s): return PPr(s.d)
        def mk(d):
            p = Pg(None, None); p._p = P_(d); return p
        p = mk(depth)
        def f(): p.space_before = 5
        return f
    if case == "used_by_slides":
        L0 = m("slide").SlideLayout
        class Part:
            def __init__(s, d): s.d = d
            @property
            def package(s):
                return mk(s.d - 1).used_by_slides if s.d else ()
        class L(L0):
            part = property(lambda s: s._q)
        def mk(d):
            l = L(None, None); l._q = Part(d); return l
        l = mk(depth)
        return lambda: l.used_by_slides
    if case == "font_get":
        text = m("text.text")
        class Foreign:
            def __init__(s, d): s.d = d
            def __getattr__(s, n):
                if n.startswith("__"): raise AttributeError(n)
                return text.Font(Foreign(s.d - 1)).bold if s.d else None
        f = text.Font(Foreign(depth))
        return lambda: f.bold
    if case == "image_ext":
        I0 = m("parts.image").ImagePart
        class I(I0):
            partname = property(lambda s: s)
        i = I.__new__(I) if root == "pptx" else None
        if i is None:
            i = I(m("opc.packuri").PackURI("/ppt/media/image1.png"), "image/png", None, b"")
        return lambda: i.ext
    if case == "prspart_save":
        P0 = m("parts.presentation").PresentationPart
        class P(P0):
            package = property(lambda s: s)
        p = P.__new__(P) if root == "pptx" else None
        if p is None:
            p = P(m("opc.packuri").PackURI("/ppt/presentation.xml"), "application/xml", None, None)
        return lambda: p.save("x")
    raise SystemExit("bad case")

out = []
def work():
    try:
        run = build()
        sys.setrecursionlimit(limit)
        r = run()
        out.append("value " + type(r).__name__)
    except RecursionError:
        out.append("RecursionError")
    except BaseException as e:
        out.append(type(e).__name__ + ": " + str(e)[:80])
if stack:
    threading.stack_size(stack)
    t = threading.Thread(target=work); t.start(); t.join()
else:
    work()
print(out[0] if out else "NOTHING")

"""


def run_gaps(root, case, limit, depth, thread=0):
    done = subprocess.run(
        argv(GAPS, root, case, str(limit), str(depth), str(thread), roomy=not thread),
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return done.returncode, done.stdout.strip()


@pytest.mark.parametrize("limit", [50, 1000, 10000, 100000])
@pytest.mark.parametrize(
    "case", ["prs_save", "prspart_save", "shape_set_text", "image_ext"]
)
def test_native_forwarders_that_reach_themselves_raise_recursion_error(case, limit):
    assert run_gaps("pptx", case, limit, 1) == (0, "RecursionError")
    assert run_gaps("rusty_pptx", case, limit, 1) == (0, "RecursionError")


@pytest.mark.parametrize("stack", [5 << 20, 6 << 20])
@pytest.mark.parametrize(
    "case", ["hyperlink_address", "space_before_set", "used_by_slides"]
)
def test_unguarded_python_laps_do_not_overflow_a_thread(case, stack):
    assert run_gaps("rusty_pptx", case, 100000, 50000, thread=stack) == (
        0,
        "RecursionError",
    )


def test_a_guarded_getter_survives_a_1mib_thread_at_the_default_limit():
    assert run_gaps("rusty_pptx", "font_get", 1000, 50000, thread=1 << 20) == (
        0,
        "RecursionError",
    )


@pytest.mark.skipif(
    sys.version_info[:2] != (3, 13), reason="depths measured on CPython 3.13"
)
def test_div_086_foreign_accessor_reentry_stops_sooner_at_a_high_limit():
    # Probe of python-pptx 1.0.2 on CPython 3.13.11, limit 100000, Font(Foreign(d)).bold where
    # Foreign.__getattr__ re-enters Font(Foreign(d - 1)).bold: answers at d = 500 and 3000; rusty_pptx answers to 1991 and raises from 1992
    # (1427/1428 before Font moved onto the kit in T13i; python-pptx first raises at 4997).
    assert run_gaps("pptx", "font_get", 100000, 3000) == (0, "value NoneType")
    assert run_gaps("rusty_pptx", "font_get", 100000, 500) == (0, "value NoneType")
    assert run_gaps("rusty_pptx", "font_get", 100000, 1991) == (0, "value NoneType")
    assert run_gaps("rusty_pptx", "font_get", 100000, 1992) == (0, "RecursionError")
    assert run_gaps("rusty_pptx", "font_get", 100000, 3000) == (0, "RecursionError")


REENTRY = r"""

import importlib, sys, threading
root, case, limit, depth, stack = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
def m(n): return importlib.import_module(root + "." + n)

def build():
    if case == "gs_getitem":
        GS = m("dml.fill")._GradientStops
        class F:
            def __init__(s, d): s.d = d
            def __getitem__(s, i):
                return GS(F(s.d - 1))[0] if s.d else "end"
        g = GS(F(depth))
        return lambda: g[0]
    if case == "gs_len":
        GS = m("dml.fill")._GradientStops
        class F:
            def __init__(s, d): s.d = d
            def __len__(s):
                return len(GS(F(s.d - 1))) if s.d else 0
        g = GS(F(depth))
        return lambda: len(g)
    if case == "xy_row_offset":
        W = m("chart.xlsx").XyWorkbookWriter
        w = W.__new__(W) if root == "pptx" else None
        if w is None:
            w = W(None)
        else:
            W.__init__(w, None)
        class Ser:
            def __init__(s, d): s.d = d
            @property
            def index(s):
                return w.series_table_row_offset(Ser(s.d - 1)) if s.d else 0
            data_point_offset = 0
        return lambda: w.series_table_row_offset(Ser(depth))
    if case == "ph_type":
        PF = m("shapes.base")._PlaceholderFormat
        class P(PF):
            def __init__(s, d): s.d = d
            @property
            def _ph(s):
                return P(s.d - 1).type if s.d else None
        p = P(depth)
        return lambda: p.type
    if case == "font_init":
        Font = m("text.text").Font
        class FF(Font):
            @property
            def _element(s): return s._e
            @_element.setter
            def _element(s, v):
                s._e = v
                if v: FF(v - 1)
        return lambda: FF(depth)
    if case == "slide_name":
        Slide = m("slide").Slide
        class N:
            def __init__(s, d): s.d = d
            @property
            def name(s): return Slide(Foreign(s.d - 1), None).name if s.d else ""
        class Foreign:
            def __init__(s, d): s.cSld = N(d)
        sl = Slide(Foreign(depth), None)
        return lambda: sl.name
    if case == "core_title":
        CP = m("parts.coreprops").CorePropertiesPart
        class E:
            def __init__(s, d): s.d = d
            @property
            def title_text(s):
                return mk(s.d - 1).title if s.d else ""
        def mk(d):
            p = CP.__new__(CP) if root == "pptx" else None
            class C(CP):
                _element = E(d)
            p = C.__new__(C)
            return p
        p = mk(depth)
        return lambda: p.title
    raise SystemExit("bad case")

out = []
def work():
    try:
        run = build()
        sys.setrecursionlimit(limit)
        r = run()
        out.append("value " + type(r).__name__)
    except RecursionError as e:
        out.append("RecursionError")
    except BaseException as e:
        out.append(type(e).__name__ + ": " + str(e)[:100])
if stack:
    threading.stack_size(stack)
    t = threading.Thread(target=work); t.start(); t.join()
else:
    work()
print(out[0] if out else "NOTHING")

"""


def run_reentry(root, case, limit, depth, thread=0, stack=None):
    done = subprocess.run(
        argv(
            REENTRY,
            root,
            case,
            str(limit),
            str(depth),
            str(thread),
            roomy=stack is None and not thread,
        ),
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        preexec_fn=small_stack(stack) if stack is not None else None,
    )
    return done.returncode, done.stdout.strip()


FORWARDING = ["gs_getitem", "gs_len", "xy_row_offset", "ph_type", "font_init"]


@pytest.mark.parametrize("case", FORWARDING)
def test_unguarded_forwarding_survives_a_1mib_thread(case):
    assert run_reentry("rusty_pptx", case, 1000, 5000, thread=1 << 20) == (
        0,
        "RecursionError",
    )


@pytest.mark.parametrize("case", FORWARDING)
def test_unguarded_forwarding_survives_a_small_main_stack(case):
    assert run_reentry("rusty_pptx", case, 100000, 50000, stack=SMALL_STACK) == (
        0,
        "RecursionError",
    )


NEAR = r"""
import importlib, sys, traceback
root, groups = sys.argv[1], int(sys.argv[2])
pp = importlib.import_module(root)
prs = pp.Presentation()
tree = prs.slides.add_slide(prs.slide_layouts[6]).shapes
for _ in range(groups):
    tree = tree.add_group_shape().shapes
shape = tree.add_textbox(0, 0, 10, 10)
shape.part
limit = 200
found = []
for left in range(0, 30):
    sys.setrecursionlimit(5000)

    def descend(n):
        if n == 0:
            sys.setrecursionlimit(limit)
            try:
                shape.part
                return "ok"
            except RecursionError:
                return "RecursionError"
        return descend(n - 1)

    base = len(traceback.extract_stack())
    try:
        found.append(descend(limit - base - left))
    except RecursionError:
        found.append("outer")
sys.setrecursionlimit(5000)
print(" ".join(found))
"""


@pytest.mark.parametrize("groups", [0, 3])
def test_part_near_the_recursion_limit_matches_upstream(groups):
    def near(root):
        done = subprocess.run(
            [sys.executable, "-I", "-c", NEAR, root, str(groups)],
            env={"PYTHONPATH": os.pathsep.join(sys.path)},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert done.returncode == 0, done.stderr[-300:]
        return done.stdout.strip()

    assert near("rusty_pptx") == near("pptx")
    assert "RecursionError" in near("pptx")


PARTIAL = r"""
import importlib, sys
root, groups, low, high = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
pp = importlib.import_module(root)
shapes_enum = importlib.import_module(root + ".enum.shapes")
from lxml import etree

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
}

def fresh():
    sys.setrecursionlimit(5000)
    prs = pp.Presentation()
    tree = prs.slides.add_slide(prs.slide_layouts[6]).shapes
    for _ in range(groups):
        tree = tree.add_group_shape().shapes
    return prs, tree

# CPython 3.11 counts a builtin call until its instruction has specialized: sweep a warm interpreter.
for _ in range(60 if sys.version_info[:2] == (3, 11) else 1):
    fresh()[1].add_shape(shapes_enum.MSO_SHAPE.OVAL, -5, -7, 77777, 55555)
for limit in range(low, high):
    prs, tree = fresh()
    sys.setrecursionlimit(limit)
    try:
        tree.add_shape(shapes_enum.MSO_SHAPE.OVAL, -5, -7, 77777, 55555)
        outcome = "ok"
    except RecursionError:
        outcome = "RecursionError"
    sys.setrecursionlimit(5000)
    xml = prs.slides[0].shapes._spTree.xml
    doc = etree.fromstring(xml.encode() if isinstance(xml, str) else xml)
    states = []
    for group in doc.iter("{%s}grpSp" % NS["p"]):
        xfrm = group.find("p:grpSpPr/a:xfrm", NS)
        states.append(
            None
            if xfrm is None
            else [
                (child.tag.split("}")[1], tuple(sorted(child.attrib.items())))
                for child in xfrm
            ]
        )
    print(limit, outcome, states)
"""


@pytest.mark.parametrize(
    ("groups", "low", "high"), [(1, 8, 24), (2, 8, 30), (12, 8, 50)]
)
def test_recalculating_extents_leaves_upstreams_partial_state(groups, low, high):
    def sweep(root):
        done = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                PARTIAL,
                root,
                str(groups),
                str(low),
                str(high),
            ],
            env={"PYTHONPATH": os.pathsep.join(sys.path)},
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        assert done.returncode == 0, done.stderr[-300:]
        return done.stdout.splitlines()

    ours = sweep("rusty_pptx")
    assert ours == sweep("pptx")
    assert any("chOff" in line and "RecursionError" in line for line in ours)


REENTRY_MORE = r"""

import importlib, sys, threading, zipfile, os, tempfile
root, case, limit, depth, stack = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
def m(n): return importlib.import_module(root + "." + n)
ZIP = os.path.join(tempfile.gettempdir(), "r2probe.zip")
if not os.path.exists(ZIP):
    with zipfile.ZipFile(ZIP, "w") as z: z.writestr("a.xml", "<a/>")

def build():
    if case == "cxw_hash":
        CXW = m("chart.data").ChartXmlWriter
        class H:
            def __init__(s, d): s.d = d
            def __hash__(s):
                if s.d:
                    try: CXW(H(s.d - 1), None)
                    except NotImplementedError: pass
                return 0
        return lambda: CXW(H(depth), None)
    if case == "xy_x":
        XP = m("chart.data").XyDataPoint
        class P(XP):
            def __init__(s, d): s.d = d
            @property
            def _x(s): return P(s.d - 1).x if s.d else 0
        return lambda: P(depth).x
    if case == "cat_series_categories":
        CS = m("chart.data").CategorySeriesData
        class CD:
            def __init__(s, d): s.d = d
            @property
            def categories(s): return S(s.d - 1).categories if s.d else ()
        class S(CS):
            def __init__(s, d): s._chart_data = CD(d)
        return lambda: S(depth).categories
    if case == "zip_contains":
        R = m("opc.serialized")._ZipPkgReader
        r = R(ZIP)
        class K:
            def __init__(s, d): s.d = d
            def __hash__(s): return hash(K(s.d - 1) in r) if s.d else 0
        return lambda: K(depth) in r
    if case == "pkg_contains":
        R = m("opc.serialized").PackageReader
        r = R(ZIP)
        class K:
            def __init__(s, d): s.d = d
            def __hash__(s): return hash(K(s.d - 1) in r) if s.d else 0
        return lambda: K(depth) in r
    if case == "attrib_eq":
        el = m("oxml").parse_xml('<a xmlns="http://schemas.openxmlformats.org/presentationml/2006/main" x="1"/>')
        at = el.attrib
        class U:
            def __init__(s, d): s.d = d
            def __eq__(s, o): return (at == U(s.d - 1)) if s.d else False
            __hash__ = None
        return lambda: at == U(depth)
    raise SystemExit("bad case")

out = []
def work():
    try:
        run = build()
        sys.setrecursionlimit(limit)
        r = run()
        out.append("value " + type(r).__name__)
    except RecursionError as e:
        out.append("RecursionError")
    except BaseException as e:
        out.append(type(e).__name__ + ": " + str(e)[:100])
if stack:
    threading.stack_size(stack)
    t = threading.Thread(target=work); t.start(); t.join()
else:
    work()
print(out[0] if out else "NOTHING")

"""

MORE = [
    "cxw_hash",
    "xy_x",
    "cat_series_categories",
    "zip_contains",
    "pkg_contains",
    "attrib_eq",
]


def run_more(root, case, limit, depth, thread=0, stack=None):
    done = subprocess.run(
        argv(
            REENTRY_MORE,
            root,
            case,
            str(limit),
            str(depth),
            str(thread),
            roomy=stack is None and not thread,
        ),
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        preexec_fn=small_stack(stack) if stack is not None else None,
    )
    return done.returncode, done.stdout.strip()


@pytest.mark.parametrize("case", MORE)
def test_entries_the_round_2_checker_missed_survive_a_1mib_thread(case):
    assert run_more("rusty_pptx", case, 1000, 5000, thread=1 << 20) == (
        0,
        "RecursionError",
    )


@pytest.mark.parametrize("case", MORE)
def test_entries_the_round_2_checker_missed_survive_a_small_main_stack(case):
    assert run_more("rusty_pptx", case, 100000, 50000, stack=SMALL_STACK) == (
        0,
        "RecursionError",
    )


NEAR_ATTR = r"""

import importlib, sys, traceback
root, groups, attr = sys.argv[1], int(sys.argv[2]), sys.argv[3]
pp = importlib.import_module(root)
prs = pp.Presentation()
tree = prs.slides.add_slide(prs.slide_layouts[6]).shapes
for _ in range(groups):
    tree = tree.add_group_shape().shapes
shape = tree.add_textbox(0, 0, 10, 10)
shape.text_frame.text = "x"
limit = 400
found = []
for left in range(0, 14):
    sys.setrecursionlimit(5000)
    def descend(n):
        if n == 0:
            sys.setrecursionlimit(limit)
            try:
                o = shape
                for a in attr.split("."): o = getattr(o, a)
                return "ok"
            except RecursionError:
                return "RE"
        return descend(n - 1)
    base = len(traceback.extract_stack())
    try: found.append(descend(limit - base - left))
    except RecursionError: found.append("outer")
sys.setrecursionlimit(5000)
print(" ".join(found))

"""

# Probe of python-pptx 1.0.2 and rusty_pptx on CPython 3.13.11, limit 400, a textbox on a slide,
# the attribute read with 0 to 13 frames left (the first two are the outer call itself failing).
ORDINARY = {
    "left": (
        "outer outer RE RE RE RE RE RE RE RE ok ok ok ok",
        "outer outer ok ok ok ok ok ok ok ok ok ok ok ok",
    ),
    "name": (
        "outer outer RE RE RE RE ok ok ok ok ok ok ok ok",
        "outer outer ok ok ok ok ok ok ok ok ok ok ok ok",
    ),
    "text_frame.text": (
        "outer outer RE RE RE RE RE RE RE ok ok ok ok ok",
        "outer outer RE ok ok ok ok ok ok ok ok ok ok ok",
    ),
}


# The same probe on CPython 3.9.25 (there the counter also holds the C calls, so upstream's
# chain is deeper by the builtins it calls and the native getter is the shallower by as many).
ORDINARY_BEFORE_3_11 = {
    "left": (
        "outer outer outer RE RE RE RE RE RE RE RE RE RE RE",
        "outer outer outer RE ok ok ok ok ok ok ok ok ok ok",
    ),
    "name": (
        "outer outer outer RE RE RE RE RE RE RE RE ok ok ok",
        "outer outer outer RE ok ok ok ok ok ok ok ok ok ok",
    ),
    "text_frame.text": (
        "outer outer outer RE RE RE RE RE RE RE RE RE RE RE",
        "outer outer outer RE RE ok ok ok ok ok ok ok ok ok",
    ),
}


# The same probe on CPython 3.11.18.
ORDINARY_3_11 = {
    "left": (
        "outer outer outer RE RE RE RE RE RE RE RE RE ok ok",
        "outer outer outer ok ok ok ok ok ok ok ok ok ok ok",
    ),
    "name": (
        "outer outer outer RE RE RE RE RE RE RE ok ok ok ok",
        "outer outer outer ok ok ok ok ok ok ok ok ok ok ok",
    ),
    "text_frame.text": (
        "outer outer outer RE RE RE RE RE RE RE RE RE RE ok",
        "outer outer outer RE ok ok ok ok ok ok ok ok ok ok",
    ),
}


@pytest.mark.parametrize("attr", sorted(ORDINARY))
def test_div_086_ordinary_getters_answer_within_a_few_frames_of_the_limit(attr):
    def near(root):
        done = subprocess.run(
            [sys.executable, "-I", "-c", NEAR_ATTR, root, "0", attr],
            env={"PYTHONPATH": os.pathsep.join(sys.path)},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert done.returncode == 0, done.stderr[-300:]
        return done.stdout.strip()

    if sys.version_info >= (3, 12):
        table = ORDINARY
    elif sys.version_info >= (3, 11):
        table = ORDINARY_3_11
    else:
        table = ORDINARY_BEFORE_3_11
    assert (near("pptx"), near("rusty_pptx")) == table[attr]


@pytest.mark.skipif(
    sys.version_info < (3, 12), reason="the counter is read from 3.12 on"
)
def test_the_interpreters_recursion_counter_is_found_at_start_up():
    from rusty_pptx import _native

    assert isinstance(_native._recursion_counter_offset(), int)
