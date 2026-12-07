"""Round-1 review findings of T17 (Sol), each pinned by running the same calls on python-pptx 1.0.2
(installed beside rusty_pptx in the development environment) and on rusty_pptx."""

from __future__ import annotations

import importlib
import inspect
import json
import platform
import re
import subprocess
import sys
import typing
from types import SimpleNamespace

import pptx
import pytest
import rusty_pptx

BOTH = pytest.mark.parametrize("pkg", [pptx, rusty_pptx], ids=["upstream", "ours"])
P_NS = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
A_NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def strip(text):
    return re.sub(r"0x[0-9a-f]+", "0x?", str(text))


def result(call):
    try:
        return ("ok", call())
    except Exception as exc:  # noqa: BLE001
        return ("raised", type(exc).__name__, strip(exc))


def same(call):
    expected, actual = result(lambda: call(pptx)), result(lambda: call(rusty_pptx))
    assert actual == expected
    return expected


def module(pkg, suffix):
    return importlib.import_module(pkg.__name__ + suffix)


REBASE = """
import gc
import importlib
import json
import sys
import weakref

root, mode = sys.argv[1:]
slide_id = importlib.import_module(root + ".oxml.presentation").CT_SlideId
hyperlink = importlib.import_module(root + ".oxml.action").CT_Hyperlink

class FirstBase(slide_id):
    pass

class Switching(FirstBase):
    pass

class Descendant(Switching):
    pass

node = (Descendant if mode == "ancestor" else Switching)()

def observe():
    try:
        return ["ok", node.rId]
    except Exception as exc:
        return ["raised", type(exc).__name__, str(exc)]

before = observe()
Switching.__bases__ = (hyperlink,)
if mode == "collect":
    ref = weakref.ref(FirstBase)
    del FirstBase
    gc.collect()
    print(json.dumps(ref() is None))
else:
    optional = observe()
    Switching.__bases__ = (FirstBase,)
    print(json.dumps([before, optional, observe()]))
"""


def observe_rebase(root, mode):
    done = subprocess.run(
        [sys.executable, "-I", "-c", REBASE, root, mode],
        capture_output=True,
        check=True,
        text=True,
        timeout=30,
    )
    return json.loads(done.stdout)


@pytest.mark.parametrize("mode", ["direct", "ancestor"])
def test_generated_attribute_follows_rebased_element_class(mode):
    # A fresh process ensures the pre-FIX6 bounded memo admits the test class.
    upstream = observe_rebase("pptx", mode)
    assert upstream[0][1] == "InvalidXmlError"
    assert upstream[1] == ["ok", None]
    assert upstream[2] == upstream[0]
    assert observe_rebase("rusty_pptx", mode) == upstream


def test_rebased_element_does_not_keep_its_retired_base_alive():
    assert observe_rebase("pptx", "collect") is True
    assert observe_rebase("rusty_pptx", "collect") is True


@pytest.mark.parametrize(
    ("values", "expected"),
    [((10, 20), (20, 2)), ((None,), (0.0, 1)), ((10, None), (None, 2))],
)
def test_rotation_honors_each_transform_rotation_read(monkeypatch, values, expected):
    def observe(pkg):
        prs = pkg.Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        shape = slide.shapes.add_textbox(0, 0, 1, 1)
        transform = type(shape._element.xfrm)
        remaining = iter(values)
        reads = []

        def rotation(element):
            reads.append(element)
            return next(remaining)

        with monkeypatch.context() as patch:
            patch.setattr(transform, "rot", property(rotation))
            return shape.rotation, len(reads)

    # python-pptx 1.0.2: an initial None short-circuits the second read (shared.py:147).
    assert observe(pptx) == expected
    assert observe(rusty_pptx) == expected


ROTATION_BOUNDARY = """
import importlib
import json
import sys

root = sys.argv[1]
pkg = importlib.import_module(root)
prs = pkg.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])
text = slide.shapes.add_textbox(0, 0, 1, 1)
group = slide.shapes.add_group_shape()
table = slide.shapes.add_table(1, 1, 0, 0, 1, 1)
missing = slide.shapes.add_textbox(0, 0, 1, 1)
transform = missing._element.xfrm
transform.getparent().remove(transform)
angled = slide.shapes.add_textbox(0, 0, 1, 1)
angled.rotation = 35

def read(shape, depth):
    if depth:
        return read(shape, depth - 1)
    return shape.rotation

seen = {}
for limit in (64, 120):
    for label, shape in (
        ("text", text), ("group", group), ("table", table), ("missing", missing),
        ("angle", angled),
    ):
        cell = []
        prior = sys.getrecursionlimit()
        try:
            sys.setrecursionlimit(limit)
            for depth in range(limit - 16, limit - 1):
                try:
                    angle = read(shape, depth)
                except RecursionError as exc:
                    cell.append(["RecursionError", str(exc)])
                else:
                    cell.append(angle)
        finally:
            sys.setrecursionlimit(prior)
        seen[f"{label}-{limit}"] = cell
print(json.dumps(seen))
"""


def test_stock_shape_rotation_reaches_the_oracle_recursion_boundary():
    def observe(root):
        done = subprocess.run(
            [sys.executable, "-I", "-c", ROTATION_BOUNDARY, root],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return json.loads(done.stdout)

    want, got = (observe(root) for root in ("pptx", "rusty_pptx"))
    assert len(want) == 10
    for name, outcomes in want.items():
        assert outcomes[0] == (35.0 if name.startswith("angle-") else 0.0)
        assert outcomes[-1][0] == "RecursionError"

    def verdicts(cells):
        return {
            name: [item[0] if isinstance(item, list) else item for item in outcomes]
            for name, outcomes in cells.items()
        }

    assert verdicts(got) == verdicts(want)
    if sys.version_info >= (3, 12):
        assert got == want
    elif (
        sys.version_info.minor in (9, 11)
        and sys.platform == "darwin"
        and platform.machine() == "arm64"
    ):
        # DIV-309: depths 57 and 61 in the stock textbox's 48..62 sweep.
        bare = ["RecursionError", "maximum recursion depth exceeded"]
        calling = [
            "RecursionError",
            "maximum recursion depth exceeded while calling a Python object",
        ]
        assert want["text-64"][57 - 48] == got["text-64"][61 - 48] == calling
        assert got["text-64"][57 - 48] == want["text-64"][61 - 48] == bare


@BOTH
def test_turbo_shape_id_uses_in_place_addition(pkg):
    shapes_type = module(pkg, ".shapes.shapetree").SlideShapes
    reads = []

    class Counter(int):
        def __iadd__(self, value):
            reads.append(value)
            return 17

    shapes = shapes_type(None, None)
    shapes._cached_max_shape_id = Counter(4)
    assert shapes._next_shape_id == 17
    assert shapes._cached_max_shape_id == 17
    assert reads == [1]


@BOTH
def test_shape_id_uses_reflected_addition_with_foreign_tree(pkg):
    shapes_type = module(pkg, ".shapes.shapetree").SlideShapes

    class Counter(int):
        def __add__(self, value):
            return NotImplemented

    shapes = shapes_type(SimpleNamespace(max_shape_id=Counter(8)), None)
    assert shapes._next_shape_id == 9


@BOTH
def test_placeholder_name_collision_uses_in_place_addition(pkg):
    shapes_type = module(pkg, ".shapes.shapetree").SlideShapes

    class Counter(int):
        def __iadd__(self, value):
            assert value == 1
            return 17

    class StartingId:
        def __sub__(self, other):
            assert other == 1
            return Counter(4)

    class Shapes(shapes_type):
        def ph_basename(self, ph_type):
            return "Text Placeholder"

    shapes = Shapes(SimpleNamespace(xpath=lambda path: ["Text Placeholder 4"]), None)
    assert shapes._next_ph_name(None, StartingId(), "horz") == "Text Placeholder 17"


@BOTH
def test_picture_name_uses_reflected_subtraction(pkg):
    shapes_type = module(pkg, ".shapes.shapetree").SlideShapes

    class Identifier(int):
        def __sub__(self, value):
            return NotImplemented

    class Shapes(shapes_type):
        _next_shape_id = property(lambda self: Identifier(8))

    shapes = Shapes(SimpleNamespace(add_pic=lambda *args: args), None)
    part = SimpleNamespace(scale=lambda cx, cy: (cx, cy), desc="picture")
    assert shapes._add_pic_from_image_part(part, "rId3", 0, 0, 10, 10) == (
        8,
        "Picture 7",
        "picture",
        "rId3",
        0,
        0,
        10,
        10,
    )


def run_child(pkg, source, timeout=30):
    """Run *source* in a fresh interpreter with the package bound to `lib`."""
    program = f"import importlib\nimport {pkg.__name__} as lib\n" + source
    return subprocess.run(
        [sys.executable, "-B", "-c", program],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


DEEP = """
import threading
parse_xml = importlib.import_module(lib.__name__ + ".oxml").parse_xml
OxmlElement = importlib.import_module(lib.__name__ + ".oxml.xmlchemy").OxmlElement
tr = parse_xml('<p:spTree @P_NS@/>')
cur = tr
for _ in range(@DEPTH@):
    child = OxmlElement("p:extLst")
    cur.append(child)
    cur = child
cur.set("id", "7")
try:
    threading.stack_size(@STACK@)
except ValueError:
    print("unsupported stack size")
    raise SystemExit(0)
def run():
    try:
        print(tr.max_shape_id, flush=True)
    except RecursionError:
        print("RecursionError", flush=True)
t = threading.Thread(target=run)
t.start()
t.join()
"""


@BOTH
@pytest.mark.parametrize("stack", [77824, 65536])
def test_max_shape_id_deep_tree_small_thread_stack(pkg, stack):
    """python-pptx answers on any stack CPython accepts. rusty_pptx keeps 64 KiB of the thread's
    stack for the interpreter and raises `RecursionError` below that (DIV-284), and the process
    survives. A 65536-byte request leaves 65536 bytes on Linux (x86-64: it refuses up to 69632
    and answers from 73728) and 77824 on macOS, which answers; Linux/aarch64 refuses stacks under
    128 KiB, which the child reports instead of running."""
    source = (
        DEEP.replace("@P_NS@", P_NS)
        .replace("@DEPTH@", "1000")
        .replace("@STACK@", str(stack))
    )
    done = run_child(pkg, source)
    if done.stdout.strip() == "unsupported stack size":
        pytest.skip(f"this platform refuses a {stack}-byte thread stack")
    refused = pkg is rusty_pptx and stack == 65536 and sys.platform == "linux"
    expected = "RecursionError" if refused else "7"
    assert (done.returncode, done.stdout.strip()) == (0, expected), done.stderr[-400:]


@BOTH
def test_shape_ids_survive_a_deep_tree(pkg):
    source = """
prs = lib.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])
OxmlElement = importlib.import_module(lib.__name__ + ".oxml.xmlchemy").OxmlElement
cur = slide.shapes._spTree.xpath("p:nvGrpSpPr/p:nvPr")[0]
for _ in range(20000):
    child = OxmlElement("p:extLst")
    cur.append(child)
    cur = child
shape = slide.shapes.add_shape(1, 0, 0, 1, 1)
print(shape.shape_id, slide.shapes._spTree._next_shape_id, flush=True)
"""
    done = run_child(pkg, source)
    assert (done.returncode, done.stdout.strip()) == (0, "2 3"), done.stderr[-400:]


UNPACK = """
import itertools
geom = importlib.import_module(lib.__name__ + ".oxml").parse_xml(
    '<a:prstGeom @A_NS@ prst="rect"/>'
)
try:
    geom.rewrite_guides([@ITEM@])
except Exception as exc:
    print(type(exc).__name__, exc, @TAIL@)
""".replace("@A_NS@", A_NS)


@BOTH
def test_guide_unpacking_reads_at_most_three_items(pkg):
    endless = UNPACK.replace("@ITEM@", "itertools.repeat(0)").replace("@TAIL@", "''")
    done = run_child(pkg, endless, timeout=10)
    assert done.stdout.strip() == "ValueError too many values to unpack (expected 2)"
    finite = "pair = iter(['adj', 1, 2, 3])" + UNPACK.replace("@ITEM@", "pair").replace(
        "@TAIL@", "list(pair)"
    )
    done = run_child(pkg, finite)
    assert (
        done.stdout.strip() == "ValueError too many values to unpack (expected 2) [3]"
    )


def test_group_extents_preserve_arbitrary_precision():
    def run(M):
        parse_xml = module(M, ".oxml").parse_xml
        xml = f"<p:spTree {P_NS} {A_NS}>"
        for x in (2**128 + 10, 2**128):
            xml += (
                f'<p:sp><p:spPr><a:xfrm><a:off x="{x}" y="0"/><a:ext cx="1" cy="1"/>'
                "</a:xfrm></p:spPr></p:sp>"
            )
        return tuple(int(v) for v in parse_xml(xml + "</p:spTree>")._child_extents)

    assert same(run)[1] == (2**128, 0, 11, 1)


def test_adjustment_collection_reversed():
    same(
        lambda M: list(
            reversed(module(M, ".shapes.autoshape").AdjustmentCollection(None))
        )
    )


def test_shape_argument_contracts():
    def run_all(M):
        shapes = module(M, ".shapes.shapetree").SlideShapes(None, None)
        factory = module(M, ".shapes.shapetree").BaseShapeFactory
        base = module(M, ".shapes.base").BaseShape(None, None)
        coll = module(M, ".shapes.autoshape").AdjustmentCollection(None)
        calls = (
            lambda: shapes.add_textbox(self=None),
            lambda: shapes.add_textbox(heightt=1),
            lambda: shapes.add_textbox(1, 2, 3, 4, 5, bogus=1),
            lambda: shapes.add_textbox(1, 2, 3, 4, left=1),
            lambda: shapes.add_textbox(1, 2),
            lambda: factory(1, 2, 3, extra=True),
            lambda: factory(1, 2, 3, shape_elm=None),
            lambda: factory(1, 2, 3),
            lambda: factory(),
            base.__eq__,
            coll.__getitem__,
            coll.__setitem__,
        )
        return [result(c) for c in calls]

    assert run_all(rusty_pptx) == run_all(pptx)


def test_shape_xml_factory_signatures():
    def shape(M):
        cls = module(M, ".oxml.shapes.autoshape").CT_Shape
        group = module(M, ".oxml.shapes.groupshape").CT_GroupShape
        found = [
            getattr(cls, n)
            for n in ("new_autoshape_sp", "new_placeholder_sp", "new_textbox_sp")
        ]
        found.append(group.new_grpSp)
        return [
            [
                (p.name, p.kind, p.default)
                for p in inspect.signature(f).parameters.values()
            ]
            for f in found
        ]

    assert shape(rusty_pptx) == shape(pptx)


def test_base_shape_element_instance_attribute():
    def run(M):
        obj = module(M, ".shapes.base").BaseShape(None, None)
        seen = ["_element" in obj.__dict__]
        obj.__dict__["_element"] = 42
        seen.append(obj.element)
        del obj._element
        seen.append(result(lambda: obj._element))
        obj._element = 7
        seen.append(obj.__dict__["_element"])
        return seen

    assert run(rusty_pptx) == run(pptx)


def test_slide_shape_factory_raw_element_error():
    def run(M):
        parse = module(M, ".oxml").parse_xml
        return module(M, ".shapes.shapetree").SlideShapeFactory(parse("<x/>"), None)

    same(run)


class Slicing(str):
    seen: typing.ClassVar[list] = []

    def __getitem__(self, key):
        Slicing.seen.append(key)
        return "5"


def test_guide_formula_is_sliced_as_upstream_slices_it():
    def run(M):
        Slicing.seen = []
        adjustments = [module(M, ".shapes.autoshape").Adjustment("adj", 1)]

        class Guide:
            name = "adj"
            fmla = Slicing("val 5")

        coll = module(M, ".shapes.autoshape").AdjustmentCollection
        coll._update_adjustments_with_actuals(adjustments, [Guide()])
        return Slicing.seen, adjustments[0].actual

    assert run(rusty_pptx) == run(pptx)


def test_next_shape_id_override_is_subtracted_with_the_binary_operator():
    class Ident:
        def __sub__(self, other):
            return NotImplemented

    def run(M):
        slide = M.Presentation().slides.add_slide(M.Presentation().slide_layouts[6])
        tree = module(M, ".shapes.shapetree")

        class Shapes(tree.SlideShapes):
            _next_shape_id = property(lambda self: Ident())

        prs = M.Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        return Shapes(slide.shapes._spTree, slide)._add_textbox_sp(0, 0, 1, 1)

    same(run)


def test_shape_properties_read_the_first_value_xpath_finds_across_every_xfrm():
    bodies = (
        '<a:xfrm/><a:xfrm><a:off x="7" y="8"/><a:ext cx="9" cy="10"/></a:xfrm>',
        '<a:xfrm><a:off y="2"/><a:off x="3" y="4"/></a:xfrm>',
        '<a:xfrm><a:off y="2"/></a:xfrm><a:xfrm><a:off x="3" y="4"/></a:xfrm>',
    )

    def run(M):
        parse = module(M, ".oxml").parse_xml
        out = []
        for body in bodies:
            sp_pr = parse(f"<p:spPr {P_NS} {A_NS}>{body}</p:spPr>")
            out.append(
                [
                    result(lambda a=a, el=sp_pr: getattr(el, a))
                    for a in ("x", "y", "cx", "cy")
                ]
            )
        return out

    assert run(rusty_pptx) == run(pptx)


class Counted(int):
    def __str__(self):
        return "1"

    __repr__ = __str__

    def __abs__(self):
        return Counted(1)

    def __format__(self, spec):
        return "1"

    def bit_length(self):
        return 1

    def __lt__(self, other):
        return False


def test_an_oversize_int_is_read_by_value_whatever_its_subclass_overrides():
    deck = "tests/corpus/upstream/shp-shapes.pptx"

    def run(M):
        shape = M.Presentation(deck).slides[1].shapes[2]
        seen = []
        for attr, value in (
            ("left", Counted(2**200)),
            ("left", -(2**200)),
            ("name", 10**5000),
            ("left", 10**5000),
            ("rotation", 10**5000),
        ):
            seen.append(result(lambda a=attr, v=value: setattr(shape, a, v)))
        return seen, shape.left, shape.name

    assert run(rusty_pptx) == run(pptx)


def test_percent_operands_are_passed_as_upstream_passes_them():
    def run(M):
        prs = M.Presentation()
        shapes = prs.slides.add_slide(prs.slide_layouts[6]).shapes
        autoshape = module(M, ".shapes.autoshape")
        seen = [
            result(lambda: shapes.add_shape((3, 4), 0, 0, 1, 1)),
            result(lambda: autoshape.AutoShapeType(())),
            result(lambda: autoshape.AutoShapeType((1, 2))),
        ]
        shape = shapes.add_shape(1, 0, 0, 1, 1)
        shape.adjustments._adjustments_.append(autoshape.Adjustment("adj", 1, (12345,)))
        seen.append(result(lambda: shape.adjustments._rewrite_guides()))
        seen.append(str(shape.element.xpath(".//a:gd")[0].get("fmla")))
        return seen

    assert run(rusty_pptx) == run(pptx)


def test_an_oversize_rotation_is_reduced_exactly():
    values = (
        10**5000 + 1,
        10**5000 + 17,
        2**20000,
        3**10000 + 7,
        -(10**5000) - 13,
        -(2**20000),
    )

    def run(M):
        prs = M.Presentation()
        shape = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_shape(
            1, 0, 0, 10, 10
        )
        seen = []
        for value in values:
            seen.append(result(lambda v=value: setattr(shape, "rotation", v)))
            seen.append(shape.rotation)
            seen.append(str(shape.element.xpath("./p:spPr/a:xfrm/@rot")))
        return seen

    assert run(rusty_pptx) == run(pptx)


def test_an_oversize_rotation_is_reduced_exactly_under_a_lowered_limit():
    source = """
import sys
sys.set_int_max_str_digits(640)
prs = lib.Presentation()
shape = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_shape(1, 0, 0, 10, 10)
for v in (10**645 + 1, -(10**645) - 5, 10**639 + 3):
    shape.rotation = v
    print(shape.rotation, shape.element.xpath("./p:spPr/a:xfrm/@rot"))
try:
    shape.left = 10**645
except ValueError as exc:
    print(exc)
"""
    ours = run_child(rusty_pptx, source)
    theirs = run_child(pptx, source)
    assert ours.returncode == theirs.returncode == 0, ours.stderr[-300:]
    assert ours.stdout == theirs.stdout


def test_an_unlimited_oversize_int_is_converted_by_the_interpreter():
    source = """
import sys, time
sys.set_int_max_str_digits(0)
prs = lib.Presentation()
shape = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_shape(1, 0, 0, 10, 10)
start = time.process_time()
try:
    shape.left = 10**200000
except ValueError as exc:
    elapsed = time.process_time() - start
    print(str(exc)[:60])
print(shape.left == 0)
print(elapsed)
"""
    ours = run_child(rusty_pptx, source)
    theirs = run_child(pptx, source)
    assert ours.returncode == theirs.returncode == 0, ours.stderr[-300:]
    our_result, our_elapsed = ours.stdout.strip().rsplit("\n", 1)
    their_result, their_elapsed = theirs.stdout.strip().rsplit("\n", 1)
    assert our_result == their_result
    # One decimal conversion dominates the CPU time on 3.9. A second one is a regression.
    assert float(our_elapsed) <= 1.25 * float(their_elapsed), (
        our_elapsed,
        their_elapsed,
    )


def test_huge_boolean_validation_honors_int_digit_limit():
    source = """
import sys, time
sys.set_int_max_str_digits(640)
prs = lib.Presentation()
shape = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_shape(1, 0, 0, 1, 1)
for exponent in (20000, 100000):
    start = time.perf_counter()
    try:
        shape.element.flipH = 10**exponent
    except Exception as exc:
        print(type(exc).__name__, len(str(exc)), str(exc)[:60])
    print(time.perf_counter() - start < 0.5)
"""
    ours = run_child(rusty_pptx, source)
    theirs = run_child(pptx, source)
    assert ours.returncode == theirs.returncode == 0, ours.stderr[-300:]
    assert ours.stdout == theirs.stdout
    assert "Exceeds the limit" in ours.stdout
