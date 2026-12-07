"""T30b chart-kit regression tests."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest


def _run_subproc(
    code: str, *, timeout: float = 10.0
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-c", code],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def test_t30b_052_reentrant_args_unpacker_init_does_not_deadlock() -> None:
    """T30b-052 (p11-R1): tracing during kit/args.rs UNPACKERS init must not self-deadlock."""
    code = """
import sys
from rusty_pptx.oxml.ns import qn

class Tag(str):
    pass

reentered = False
def trace(frame, event, arg):
    global reentered
    if event == "call" and frame.f_code.co_filename == "rusty_pptx/args.rs":
        reentered = True
        sys.settrace(None)
        qn(Tag("p:sp"))
    return trace

sys.settrace(trace)
out = qn(Tag("p:sp"))
sys.settrace(None)
assert reentered, "trace hook never ran on rusty_pptx/args.rs"
assert out.endswith("}sp")
print("OK")
"""
    res = _run_subproc(code, timeout=5.0)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert res.stdout.strip() == "OK"


def test_t30b_052_reentrant_iter_reference_init_does_not_deadlock() -> None:
    """T30b-052 (p11-R1): tracing during kit/iter.rs REFERENCE init must not self-deadlock."""
    code = """
import sys
from rusty_pptx import Presentation

g = iter(Presentation().slides)
reentered = False
def trace(frame, event, arg):
    global reentered
    if event == "call" and not reentered:
        reentered = True
        sys.settrace(None)
        try:
            g.send()
        except TypeError:
            pass
    return trace

sys.settrace(trace)
try:
    g.send()
except TypeError:
    pass
sys.settrace(None)
assert reentered, "trace hook never fired"
print("OK")
"""
    res = _run_subproc(code, timeout=5.0)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert res.stdout.strip() == "OK"


def test_t30b_052_reentrant_surface_reference_init_does_not_deadlock() -> None:
    """T30b-052 (p12-R2): tracing during kit/surface.rs MethodSig::reference init must not self-deadlock."""
    code = """
import sys
from rusty_pptx.shared import ElementProxy

p = ElementProxy(None)
reentered = False
def trace(frame, event, arg):
    global reentered
    if event == "call" and not reentered:
        reentered = True
        sys.settrace(None)
        try:
            p.__init__()
        except TypeError:
            pass
    return trace

sys.settrace(trace)
try:
    p.__init__()
except TypeError:
    pass
sys.settrace(None)
assert reentered, "trace hook never fired"
print("OK")
"""
    res = _run_subproc(code, timeout=5.0)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert res.stdout.strip() == "OK"


def test_t30b_053_failed_forwarders_do_not_publish_source() -> None:
    code = """
import builtins
from rusty_pptx import Presentation, _native

slides = Presentation().slides
add_slide = slides.add_slide
source_count = len(_native._kit_sources())
original_import = builtins.__import__
failed = 0

def import_without_inspect(name, *args, **kwargs):
    global failed
    if name == "inspect":
        failed += 1
        raise ImportError("inspect unavailable")
    return original_import(name, *args, **kwargs)

try:
    builtins.__import__ = import_without_inspect
    for _ in range(3):
        try:
            add_slide()
        except TypeError:
            pass
        else:
            raise AssertionError("add_slide took no layout")
finally:
    builtins.__import__ = original_import

assert failed == 3
assert len(_native._kit_sources()) == source_count
try:
    add_slide()
except TypeError:
    pass
else:
    raise AssertionError("add_slide took no layout")
assert len(_native._kit_sources()) == source_count + 1
"""
    proc = _run_subproc(code)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)


def _deep_proxy_probe(
    factory: str, fault: str = ""
) -> subprocess.CompletedProcess[str]:
    code = f"""
import threading, weakref
from concurrent.futures import ThreadPoolExecutor
from rusty_pptx.shared import ElementProxy, PartElementProxy, ParentedElementProxy

def worker():
    node = object()
    refs = []
    for _ in range(5000):
        x = node
        if {fault!r} == "exception": raise RuntimeError("injected failure")
        node = {factory}
        refs.append(weakref.ref(node))
    if {fault!r} == "leak": leaked.append(node)
    del x, node
    assert all(ref() is None for ref in refs), "proxy chain leaked"

leaked = []
threading.stack_size(1 << 20)
with ThreadPoolExecutor(max_workers=1) as executor:
    executor.submit(worker).result()
print("OK")
"""
    return _run_subproc(code, timeout=30.0)


@pytest.mark.parametrize("fault", ["exception", "leak"])
def test_ck04_proxy_probe_rejects_worker_failures_and_leaks(fault: str) -> None:
    res = _deep_proxy_probe("ElementProxy(x)", fault)
    assert res.returncode != 0, (res.stdout, res.stderr)


@pytest.mark.parametrize(
    "factory",
    [
        "ElementProxy(x)",
        "PartElementProxy(object(), x)",
        "PartElementProxy(x, object())",
        "ParentedElementProxy(object(), x)",
    ],
)
def test_t30b_054_deep_proxy_chains_free_without_stack_overflow(factory: str) -> None:
    """T30b-054: python-pptx 1.0.2 on 3.13.18 freed all four 5,000-link chains."""
    res = _deep_proxy_probe(factory)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert res.stdout.strip() == "OK"


def test_t30b_069_sparse_categories_match_bounded_oracle() -> None:
    """python-pptx 1.0.2 / CPython 3.13.18: first, last, four labels, four slots."""
    from rusty_pptx.chart.category import Categories
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    xml = f"""<c:barChart {nsdecls("c")}><c:ser><c:idx val="0"/><c:order val="0"/>
    <c:cat><c:strRef><c:strCache><c:ptCount val="4"/>
    <c:pt idx="0"><c:v>first</c:v></c:pt><c:pt idx="3"><c:v>last</c:v></c:pt>
    </c:strCache></c:strRef></c:cat></c:ser></c:barChart>"""
    chart = parse_xml(xml)
    cats = Categories(chart)
    assert (
        cats[0].label,
        cats[-1].label,
        cats.flattened_labels,
        len(chart.cat_pts),
    ) == ("first", "last", (("first",), ("",), ("",), ("last",)), 4)


def test_t30b_083_cyclic_category_expansion_is_bounded() -> None:
    """A constant-size graph must not expand exponentially without a memory budget."""
    code = """
import sys
from rusty_pptx.chart.data import Categories
cats = Categories()
cat = cats.add_category("x")
cat.sub_categories.extend((cat, cat))
sys.setrecursionlimit(24)
try:
    next(cats.levels)
except MemoryError:
    print("OK")
else:
    raise AssertionError("category expansion was not bounded")
"""
    res = _run_subproc(code, timeout=30.0)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert res.stdout.strip() == "OK"


def test_ck07_linear_category_cycle_reaches_recursion_guard() -> None:
    """The 3.13 crash matrix observed RecursionError for a one-item cycle at limit 100000."""
    code = """
import sys
from rusty_pptx.chart.data import Categories
cats = Categories()
cat = cats.add_category("x")
cat.sub_categories.append(cat)
sys.setrecursionlimit(100000)
try:
    next(cats.levels)
except RecursionError:
    print("OK")
else:
    raise AssertionError("linear category cycle returned")
"""
    res = _run_subproc(code, timeout=60.0)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert res.stdout.strip() == "OK"


def test_ck07_linear_cycle_at_very_high_recursion_limit() -> None:
    code = """
import sys
from rusty_pptx.chart.data import Categories
cats = Categories()
cat = cats.add_category("x")
cat.sub_categories.append(cat)
sys.setrecursionlimit(2000000)
try:
    next(cats.levels)
except RecursionError:
    print("OK")
else:
    raise AssertionError("linear category cycle returned")
"""
    res = _run_subproc(code, timeout=60.0)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert res.stdout.strip() == "OK"


def test_ck07_repeated_category_does_not_read_top_level_length() -> None:
    import importlib

    for package in ("pptx", "rusty_pptx"):
        categories = importlib.import_module(package + ".chart.data").Categories

        class NoLength(categories):
            def __len__(self):
                raise RuntimeError("unexpected length")

        cats = NoLength()
        parent = cats.add_category("p")
        child = parent.add_sub_category("x")
        parent.sub_categories.append(child)
        assert list(cats.levels) == [[(0, "x"), (0, "x")], [(0, "p")]]


def test_t30b_083_acyclic_levels_match_bounded_oracle() -> None:
    """python-pptx 1.0.2 / 3.13.18: leaf b followed by root a."""
    from rusty_pptx.chart.data import Categories

    cats = Categories()
    cat = cats.add_category("a")
    cat.add_sub_category("b")
    assert list(cats.levels) == [[(0, "b")], [(0, "a")]]


def test_ck07_wide_distinct_category_tree_is_not_a_cycle() -> None:
    from types import SimpleNamespace

    from rusty_pptx.chart.data import Categories

    leaves = [
        SimpleNamespace(idx=i, label=str(i), sub_categories=[]) for i in range(65_537)
    ]
    cats = Categories()
    cats._categories.append(SimpleNamespace(idx=0, label="root", sub_categories=leaves))
    leaf_level, root_level = cats.levels
    assert len(leaf_level) == 65_537
    assert leaf_level[0] == (0, "0")
    assert leaf_level[-1] == (65_536, "65536")
    assert root_level == [(0, "root")]


def test_t30b_115_deep_timing_tree_does_not_overflow_native_stack() -> None:
    """Timing ID lookup must handle deep trees made through the public element API."""
    code = """
import threading
from rusty_pptx import Presentation
from rusty_pptx.oxml.xmlchemy import OxmlElement

def work():
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    root = slide._element.get_or_add_childTnLst()
    parent = root
    for n in range(10000):
        child = OxmlElement("p:cTn")
        child.set("id", str(n + 2))
        parent.append(child)
        parent = child
    assert root._next_cTn_id == 10002
    print("OK")
threading.stack_size(1 << 20)
t = threading.Thread(target=work)
t.start()
t.join()
"""
    res = _run_subproc(code, timeout=60.0)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert res.stdout.strip() == "OK"


def test_t30b_068_rejected_autoshape_ids_are_not_cached() -> None:
    """DIV-288 records the private cache difference for rejected shape ids."""
    code = """
import importlib
MSO_SHAPE = importlib.import_module(library + ".enum.shapes").MSO_SHAPE
AutoShapeType = importlib.import_module(library + ".shapes.autoshape").AutoShapeType

a = AutoShapeType(MSO_SHAPE.RECTANGLE)
b = AutoShapeType(MSO_SHAPE.RECTANGLE)
assert a is b
before = len(AutoShapeType._instances)
for bad in (-101, -102, -103, "not-a-shape"):
    try:
        AutoShapeType(bad)
    except KeyError:
        pass
    else:
        raise AssertionError(f"expected KeyError for {bad!r}")
print(len(AutoShapeType._instances) - before)
"""
    for library, growth in (("pptx", "4"), ("rusty_pptx", "0")):
        res = _run_subproc(f"library = {library!r}\n" + code)
        assert res.returncode == 0, (library, res.stdout, res.stderr)
        assert res.stdout.strip() == growth


@pytest.mark.parametrize(
    "module, name, args, member",
    [
        ("shapes.autoshape", "Adjustment", ("a", 5), "name"),
        ("shapes.autoshape", "AdjustmentCollection", (None,), "_prstGeom"),
        ("action", "ActionSetting", (None, None), "_element"),
        ("action", "Hyperlink", (None, None), "_element"),
        ("shapes", "Subshape", (None,), "_parent"),
    ],
)
@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_shape_constructors_call_the_next_initializer(
    library, module, name, args, member
):
    from importlib import import_module

    base = getattr(import_module(f"{library}.{module}"), name)
    observed = []

    class Mixin:
        def __init__(self):
            observed.append(hasattr(self, member))

    class Custom(base, Mixin):
        pass

    instance = Custom(*args)
    assert observed == [False]
    assert hasattr(instance, member)


def test_t30b_063_autoshape_new_reports_super_error_for_unrelated_class() -> None:
    from pptx.shapes.autoshape import AutoShapeType as OracleAutoShapeType
    from rusty_pptx.shapes.autoshape import AutoShapeType

    class Other:
        pass

    Other._instances = {}

    with pytest.raises(TypeError) as oracle:
        OracleAutoShapeType.__new__(Other, 1)
    assert str(oracle.value).startswith("super(type, obj):")
    with pytest.raises(TypeError) as candidate:
        AutoShapeType.__new__(Other, 1)
    assert str(candidate.value) == str(oracle.value)
    assert Other._instances == {}


def test_saved_native_allocator_requires_a_concrete_subtype():
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1] / "crates/rusty-pptx-py/src/kit/surface.rs"
    ).read_text(encoding="utf-8")
    allocation = source.split("pub fn allocate<'py", 1)[1].split("pub fn construct", 1)[
        0
    ]
    native_call = allocation.split("(stock.allocate)", 1)[0]
    assert (
        "ffi::PyType_IsSubtype(class.as_type_ptr(), base.as_type_ptr())" in native_call
    )
    assert "if !native_subtype ||" in native_call


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_autoshape_new_uses_subclass_mro_allocator_only_on_cache_miss(library):
    from importlib import import_module

    base = import_module(f"{library}.shapes.autoshape").AutoShapeType
    calls = []
    fail = True

    class Allocator:
        def __new__(cls):
            calls.append(cls)
            if fail:
                raise RuntimeError("custom allocator")
            return super().__new__(cls)

    class Custom(base, Allocator):
        pass

    Custom._instances = {}

    with pytest.raises(RuntimeError, match="custom allocator"):
        Custom(1)
    assert calls == [Custom]
    assert Custom._instances == {}
    sentinel = object()
    Custom._instances[1] = sentinel
    assert Custom(1) is sentinel
    assert calls == [Custom]
    Custom._instances.clear()
    fail = False
    allocated = Custom(1)
    assert type(allocated) is Custom
    assert Custom(1) is allocated
    assert calls == [Custom, Custom]


def test_generated_double_uses_float_subclass_conversion():
    from pptx.oxml import parse_xml as oracle_parse_xml
    from rusty_pptx.oxml import parse_xml

    class Converted(float):
        def __float__(self):
            return 12.5

    class Failing(float):
        def __float__(self):
            raise LookupError("float conversion")

    xml = b'<c:max xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"/>'
    for load in (oracle_parse_xml, parse_xml):
        target = load(xml)
        target.val = Converted(3.0)
        assert (target.get("val"), target.val) == ("12.5", 12.5)
        with pytest.raises(LookupError, match="float conversion"):
            target.val = Failing(7.0)
        assert target.val == 12.5


def test_table_subclass_signatures_follow_the_effective_constructor():
    from inspect import signature

    from pptx.table import Table as OracleTable
    from rusty_pptx.table import Table

    assert signature(Table) == signature(OracleTable)
    for base in (OracleTable, Table):

        class Custom(base):
            def __new__(cls, token, *, label=None):
                return super().__new__(cls)

        class Inherited(Custom):
            pass

        class Initialized(Custom):
            def __init__(self, value):
                pass

        assert str(signature(Custom)) == "(token, *, label=None)"
        assert str(signature(Inherited)) == "(token, *, label=None)"
        assert str(signature(Initialized)) == "(value)"


def test_ck01_autoshape_cache_uses_canonical_lookup_and_successful_init() -> None:
    code = """
from rusty_pptx.shapes.autoshape import AutoShapeType
class Once:
    def __init__(self): self.calls = 0
    def __hash__(self): return 1
    def __eq__(self, other):
        self.calls += 1
        return self.calls == 1 and other == 1
before = len(AutoShapeType._instances)
for _ in range(10):
    try: AutoShapeType(Once())
    except KeyError: pass
assert len(AutoShapeType._instances) == before
class Five:
    def __hash__(self): return 5
    def __eq__(self, other):
        if other != 5: raise RuntimeError("unrelated key compared")
        return True
assert AutoShapeType(Five()).basename == "Rounded Rectangle"
assert len(AutoShapeType._instances) == before + 1
assert all(not isinstance(key, (Once, Five)) for key in AutoShapeType._instances)
"""
    res = _run_subproc(code)
    assert res.returncode == 0, (res.stdout, res.stderr)


def test_t30b_070_parentage_loop_checks_signals() -> None:
    """T30b-070 (p14-R3): Categories._parentage must honor KeyboardInterrupt in C iterators.
    The trigger is C only (starmap over the builtin): a Python function in the chain would let the
    eval loop deliver the interrupt itself and hide a loop that never checks signals."""
    code = """
import _thread
import itertools
import signal
from types import SimpleNamespace
from rusty_pptx.chart.category import Categories

# Reproduce a background launcher that leaves SIGINT ignored across exec.
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.signal(signal.SIGINT, signal.default_int_handler)

class StreamLevel:
    def __init__(self, tail):
        self._tail = tail

    def __bool__(self):
        return True

    def __getitem__(self, idx):
        return SimpleNamespace(idx=0)

    def __iter__(self):
        return itertools.chain(
            itertools.repeat(SimpleNamespace(idx=0), 10),
            filter(None, itertools.starmap(_thread.interrupt_main, [()])),
            self._tail,
        )

tail = itertools.repeat(SimpleNamespace(idx=0), 1000)
cats = Categories(None)
try:
    cats._parentage([SimpleNamespace(idx=1)], [StreamLevel(tail)])
except KeyboardInterrupt:
    rem = sum(1 for _ in tail)
    assert rem > 900, f"drained too many items before KeyboardInterrupt: remaining={rem}"
    print("OK")
else:
    raise AssertionError("KeyboardInterrupt was not raised")
"""
    res = _run_subproc(code, timeout=10.0)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert res.stdout.strip() == "OK"


def test_t30b_056_surrogate_kwarg_raises_type_error() -> None:
    """T30b-056 (p11-R5): oracle raises TypeError preserving the surrogate keyword."""
    from pptx import Presentation as OraclePresentation
    from rusty_pptx import Presentation

    with pytest.raises(TypeError) as oracle_error:
        OraclePresentation().slides._sldIdLst.add_sldId(**{"\ud800": 1})
    with pytest.raises(TypeError) as exc_info:
        Presentation().slides._sldIdLst.add_sldId(**{"\ud800": 1})
    assert exc_info.value.args == oracle_error.value.args


@pytest.mark.parametrize("case", ["leaf", "child", "replaced"])
@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_category_leaf_count_reads_children_again_after_truth_test(library, case):
    from importlib import import_module

    category_type = import_module(f"{library}.chart.data").Category
    values = {
        "leaf": [[]],
        "child": [[object()], [category_type("child", None)]],
        "replaced": [[object()], []],
    }[case]
    reads = []

    class Category(category_type):
        def __getattribute__(self, name):
            if name == "_sub_categories":
                value = values[len(reads)]
                reads.append(name)
                return value
            return super().__getattribute__(name)

    root = Category("root", None)
    assert root.leaf_count == (0 if case == "replaced" else 1)
    assert reads == ["_sub_categories"] * len(values)


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("root_type", ["category", "categories"])
def test_leaf_count_stops_consuming_children_at_first_error(library, root_type):
    from importlib import import_module

    data = import_module(f"{library}.chart.data")

    class Children:
        def __iter__(self):
            yield None
            raise AssertionError("consumed another item after the invalid child")

    roots = data.Categories()
    if root_type == "category":
        root = roots.add_category("root")
        root._sub_categories = Children()
    else:
        root = roots
        root._categories = Children()
    with pytest.raises(AttributeError, match="NoneType.*leaf_count"):
        _ = root.leaf_count


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_leaf_count_observes_children_appended_by_a_getter(library):
    from importlib import import_module

    root = import_module(f"{library}.chart.data").Categories().add_category("root")

    class Child:
        @property
        def leaf_count(self):
            root.add_sub_category("added")
            return 1

    root.sub_categories.append(Child())
    assert root.leaf_count == 2


def test_ck05_keyword_subclass_comparison_and_surrogate_message() -> None:
    from rusty_pptx import Presentation

    class Matching(str):
        def __eq__(self, other):
            return other == "rId"

        __hash__ = str.__hash__

    class Surrogate(str):
        def __radd__(self, other):
            raise RuntimeError("user arithmetic ran")

    slides = Presentation().slides._sldIdLst
    assert slides.add_sldId(**{Matching("other"): "rId1"}).rId == "rId1"
    for key in ("\ud800", Surrogate("\ud800")):
        with pytest.raises(TypeError) as error:
            slides.add_sldId(**{key: 1})
        assert "\ud800" in str(error.value)


@pytest.mark.parametrize("started", [False, True])
def test_ck06_throw_normalizes_before_closing_generator(started: bool) -> None:
    from rusty_pptx import Presentation

    prs = Presentation()
    for _ in range(3):
        prs.slides.add_slide(prs.slide_layouts[6])
    iterator = iter(prs.slides)
    if started:
        next(iterator)
    seen = []

    class ReentrantError(Exception):
        def __init__(self):
            seen.append(next(iterator))

    with pytest.raises(ReentrantError):
        iterator.throw(ReentrantError)
    assert seen == [prs.slides[1 if started else 0]]
    assert list(iterator) == []


def test_t30b_057_throw_legacy_signature_warns_before_touching_state() -> None:
    """T30b-057 (p11-R6, p13-R1): oracle raises DeprecationWarning on 3.12+ without closing g."""
    import warnings

    from rusty_pptx import Presentation

    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[6])
    g = iter(prs.slides)
    if sys.version_info >= (3, 12):
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            with pytest.raises(
                DeprecationWarning,
                match=r"the \(type, exc, tb\) signature of throw\(\) is deprecated",
            ):
                g.throw(ValueError, "x")
        slide = next(g)
        assert slide is not None
    else:
        with pytest.raises(ValueError, match="x"):
            g.throw(ValueError, "x")


def test_t30b_058_throw_failed_exc_construction_closes_iterator() -> None:
    """T30b-058 (p11-R7): oracle closes generator when exception construction fails."""
    from rusty_pptx import Presentation

    class Required(Exception):
        def __init__(self, message):
            super().__init__(message)

    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[6])
    g = iter(prs.slides)
    with pytest.raises(TypeError, match="missing 1 required positional argument"):
        g.throw(Required)
    with pytest.raises(StopIteration):
        next(g)

    g2 = iter(prs.slides)
    with pytest.raises(TypeError, match="exceptions must be classes or instances"):
        g2.throw(123)
    assert next(g2) is not None


def test_t30b_062_tuple_receiver_does_not_unpack_in_descriptor_get() -> None:
    """T30b-062 (p12-R1): oracle calls method on tuple-subclass receiver itself."""
    for order in ("tuple-first", "plain-first"):
        code = f"""
from rusty_pptx.opc.package import _RelatableMixin

class X(_RelatableMixin, tuple):
    @property
    def _rels(self):
        raise RuntimeError("rels read on len %d" % len(self))

class Plain(_RelatableMixin, list):
    @property
    def _rels(self):
        raise RuntimeError("plain")

inner = X(())
x = X((inner,))
if {order!r} == "plain-first":
    try:
        Plain().related_part("rId1")
    except RuntimeError as e:
        assert str(e) == "plain"
for obj, expected in ((x, "rels read on len 1"), (inner, "rels read on len 0"), (x, "rels read on len 1")):
    try:
        obj.related_part("rId1")
    except RuntimeError as e:
        assert str(e) == expected, (str(e), expected)
    else:
        raise AssertionError("expected RuntimeError")
print("OK")
"""
        res = _run_subproc(code, timeout=10.0)
        assert res.returncode == 0, (order, res.returncode, res.stdout, res.stderr)
        assert res.stdout.strip() == "OK"


def test_t30b_076_adjustment_guide_lookup_catches_key_hash_keyerror() -> None:
    """T30b-076 (p14-R10): oracle returns None when guide name __hash__ raises KeyError."""
    from types import SimpleNamespace

    from rusty_pptx.shapes.autoshape import AdjustmentCollection

    class Key:
        def __hash__(self):
            raise KeyError("key")

    res = AdjustmentCollection._update_adjustments_with_actuals(
        [], [SimpleNamespace(name=Key(), fmla="val 5")]
    )
    assert res is None


def test_t30b_084_marker_size_calls_int_subclass_comparisons() -> None:
    """T30b-084 (p15-R5): oracle calls __lt__ and leaves an empty <c:size/> on error."""
    from rusty_pptx.chart.marker import Marker
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    class Refusing(int):
        def __lt__(self, other):
            raise RuntimeError("compared_lt")

    ns = nsdecls("c")
    ser = parse_xml(f'<c:ser {ns}><c:idx val="0"/><c:order val="0"/></c:ser>')
    with pytest.raises(RuntimeError, match="compared_lt"):
        Marker(ser).size = Refusing(9)
    assert "<c:size/>" in ser.xml


def test_ck08_marker_virtual_integral_uses_original_comparison() -> None:
    import numbers

    from rusty_pptx.chart.marker import Marker
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    class VirtualIntegral:
        def __int__(self):
            return 8

        def __lt__(self, other):
            raise RuntimeError("virtual comparison")

    numbers.Integral.register(VirtualIntegral)
    ser = parse_xml(f'<c:ser {nsdecls("c")}><c:idx val="0"/></c:ser>')
    with pytest.raises(RuntimeError, match="virtual comparison"):
        Marker(ser).size = VirtualIntegral()
    assert "<c:size/>" in ser.xml


@pytest.mark.parametrize("value", [True, False, type("OutOfRange", (int,), {})(99)])
def test_t30b_084_marker_subclass_range_message(value) -> None:
    from rusty_pptx.chart.marker import Marker
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    ser = parse_xml(f'<c:ser {nsdecls("c")}><c:idx val="0"/><c:order val="0"/></c:ser>')
    with pytest.raises(ValueError) as exc:
        Marker(ser).size = value
    assert (
        str(exc.value) == f"value must be in range 2 to 72 inclusive, got {int(value)}"
    )


def test_t30b_087_worksheet_refs_and_offsets_keep_python_int_and_chr() -> None:
    """T30b-087 (p16-R3, p34-R6): oracle keeps big ints, surrogates, and large offsets."""
    from io import BytesIO
    from types import SimpleNamespace
    from zipfile import ZipFile

    from rusty_pptx.chart.xlsx import CategoryWorkbookWriter

    w = CategoryWorkbookWriter(
        SimpleNamespace(categories=SimpleNamespace(depth=1, leaf_count=2**64 - 1))
    )
    assert w.categories_ref == "Sheet1!$A$2:$A$18446744073709551616"

    w2 = CategoryWorkbookWriter(
        SimpleNamespace(categories=SimpleNamespace(depth=0xD800 - 64, leaf_count=1))
    )
    assert w2.categories_ref == "Sheet1!$A$2:$\ud800$2"

    # Large category offset (2**63) is outside Excel bounds and silently skipped, not OverflowError
    class BigChartData:
        categories = SimpleNamespace(
            depth=1,
            number_format="General",
            levels=[[(0, "retained"), (2**63, "omitted")]],
        )

        def __iter__(self):
            return iter(())

    blob = CategoryWorkbookWriter(BigChartData()).xlsx_blob
    with ZipFile(BytesIO(blob)) as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml")
        strings = workbook.read("xl/sharedStrings.xml")
    assert b'r="A2"' in sheet
    assert b"retained" in strings
    assert b"omitted" not in strings


def test_ck10_workbook_reads_depth_twice() -> None:
    from types import SimpleNamespace

    from rusty_pptx.chart.xlsx import CategoryWorkbookWriter

    class ChangingDepth:
        leaf_count = 1

        def __init__(self):
            self.reads = 0

        @property
        def depth(self):
            self.reads += 1
            return self.reads

    categories = ChangingDepth()
    assert CategoryWorkbookWriter(
        SimpleNamespace(categories=categories)
    ).categories_ref == ("Sheet1!$A$2:$B$2")
    assert categories.reads == 2


def test_ck10_workbook_series_uses_reflected_addition() -> None:
    from io import BytesIO
    from types import SimpleNamespace
    from zipfile import ZipFile

    from rusty_pptx.chart.xlsx import CategoryWorkbookWriter

    class Depth(int):
        def __add__(self, other):
            return 3

        def __radd__(self, other):
            return 2

    class Chart:
        categories = SimpleNamespace(depth=Depth(1), number_format="General", levels=[])

        def __iter__(self):
            return iter(
                [SimpleNamespace(number_format="General", name="name", values=[])]
            )

    with ZipFile(BytesIO(CategoryWorkbookWriter(Chart()).xlsx_blob)) as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml")
    assert b'r="C1"' in sheet


def test_ck11_validated_url_survives_escaping_expansion() -> None:
    import warnings
    from io import BytesIO
    from zipfile import ZipFile

    import xlsxwriter.url
    from rusty_pptx.chart.data import CategoryChartData

    url = xlsxwriter.url.Url("https://example.org/" + "a " * 900)
    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("series", [url])
    with warnings.catch_warnings(record=True) as emitted:
        warnings.simplefilter("always")
        blob = data.xlsx_blob
    assert not emitted
    with ZipFile(BytesIO(blob)) as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml")
        rels = workbook.read("xl/worksheets/_rels/sheet1.xml.rels")
    assert b'<hyperlink ref="B2"' in sheet
    assert b"https://example.org/" in rels
    assert b"a%20" in rels


def test_ck12_float_subclass_does_not_call_float_override() -> None:
    from io import BytesIO
    from zipfile import ZipFile

    from rusty_pptx.chart.data import CategoryChartData

    class FloatWithOverride(float):
        def __float__(self):
            raise RuntimeError("float override called")

    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("series", [FloatWithOverride(1.25)])
    with ZipFile(BytesIO(data.xlsx_blob)) as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml")
    assert b"<v>1.25</v>" in sheet


def test_ck12_fraction_checks_conversion_twice() -> None:
    from fractions import Fraction

    from rusty_pptx.chart.data import CategoryChartData

    calls = []

    class TracedFraction(Fraction):
        def __float__(self):
            calls.append("float")
            return super().__float__()

    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("series", [TracedFraction(1, 2)])
    if sys.version_info >= (3, 12):
        assert data.xlsx_blob
    else:
        with pytest.raises(
            TypeError, match="unsupported format string passed to TracedFraction"
        ):
            _ = data.xlsx_blob
    assert calls == ["float", "float"]


def test_ck12_an_exact_fraction_is_written_as_the_float_it_converts_to() -> None:
    """XlsxWriter's `_write_number` stores `float(number)` for an exact `Fraction`: 2**53 + 1 is
    written as 9007199254740992, not 9007199254740993, and CPython before 3.12 never sees a
    format spec on the Fraction, which it refuses."""
    from fractions import Fraction
    from io import BytesIO
    from zipfile import ZipFile

    from rusty_pptx.chart.data import CategoryChartData

    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("series", [Fraction(2**53 + 1)])
    with ZipFile(BytesIO(data.xlsx_blob)) as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml")
    assert b"<v>9007199254740992</v>" in sheet


def test_ck14_doughnut_explosion_comparison_waits_for_a_series() -> None:
    from rusty_pptx.chart.data import CategoryChartData
    from rusty_pptx.chart.xmlwriter import _DoughnutChartXmlWriter

    class Tag:
        def __eq__(self, other):
            raise RuntimeError("chart type compared")

    data = CategoryChartData()
    assert "<c:doughnutChart>" in _DoughnutChartXmlWriter(Tag(), data).xml
    data.categories = ["a"]
    data.add_series("s", [1])
    with pytest.raises(RuntimeError, match="chart type compared"):
        _ = _DoughnutChartXmlWriter(Tag(), data).xml


def test_t30b_090_xlsxwriter_url_value_writes_hyperlink() -> None:
    """T30b-090 (p16-R7): oracle writes xlsxwriter.url.Url as a worksheet hyperlink."""
    import io
    import zipfile

    import xlsxwriter
    from rusty_pptx.chart.data import CategoryChartData

    u = xlsxwriter.url.Url("https://example.org#top")
    u.text = "Ex"
    u.tip = "Tip"
    cd = CategoryChartData()
    cd.categories = ["a"]
    cd.add_series("s", [u])
    with zipfile.ZipFile(io.BytesIO(cd.xlsx_blob)) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
        rels = z.read("xl/worksheets/_rels/sheet1.xml.rels").decode()
    assert 'location="top"' in sheet
    assert 'tooltip="Tip"' in sheet
    assert 'Target="https://example.org"' in rels


def test_t30b_091_numeric_conversion_defers_format_and_preserves_near_max_decimal() -> (
    None
):
    """T30b-091 (p16-R8, p34-R1): float subclass __format__, close-time order, near-max Decimal."""
    import io
    import zipfile
    from decimal import Decimal

    from rusty_pptx.chart.data import CategoryChartData

    class FmtFloat(float):
        def __format__(self, spec):
            return "12345"

    cd = CategoryChartData()
    cd.categories = ["a"]
    cd.add_series("s", [FmtFloat(1.5)])
    with zipfile.ZipFile(io.BytesIO(cd.xlsx_blob)) as z:
        assert "<v>12345</v>" in z.read("xl/worksheets/sheet1.xml").decode()

    class BadDec(Decimal):
        def __format__(self, spec):
            raise RuntimeError("fmt_err")

    cd2 = CategoryChartData()
    cd2.categories = ["a", "b"]
    cd2.add_series("s", [BadDec("1"), float("nan")])
    with pytest.raises(TypeError, match="NAN/INF not supported"):
        _ = cd2.xlsx_blob

    cd3 = CategoryChartData()
    cd3.categories = ["a"]
    cd3.add_series("s", [Decimal("1.7976931348623158E+308")])
    with zipfile.ZipFile(io.BytesIO(cd3.xlsx_blob)) as z:
        assert "1.797693134862316E+308" in z.read("xl/worksheets/sheet1.xml").decode()


def test_t30b_092_concrete_xml_writers_match_upstream_chart_type_dispatch() -> None:
    """T30b-092 (p16-R9, p35-R2): concrete XML writers only check chart_type as upstream does."""
    from rusty_pptx.chart.data import BubbleChartData, CategoryChartData
    from rusty_pptx.chart.xmlwriter import (
        _AreaChartXmlWriter,
        _BarChartXmlWriter,
        _BubbleChartXmlWriter,
        _PieChartXmlWriter,
    )
    from rusty_pptx.enum.chart import XL_CHART_TYPE

    cd = CategoryChartData()
    cd.categories = ["a"]
    cd.add_series("s", [1])
    assert len(_PieChartXmlWriter(None, cd).xml) == 1710

    bd = BubbleChartData()
    s = bd.add_series("s")
    s.add_data_point(1, 2, 3)
    assert len(_BubbleChartXmlWriter(None, bd).xml) == 3799

    with pytest.raises(KeyError) as exc_area:
        _ = _AreaChartXmlWriter(XL_CHART_TYPE.BAR_CLUSTERED, cd).xml
    assert exc_area.value.args == (XL_CHART_TYPE.BAR_CLUSTERED,)

    with pytest.raises(
        NotImplementedError,
        match=r"no _barDir_xml\(\) for chart type CONE_BAR_CLUSTERED \(102\)",
    ):
        _ = _BarChartXmlWriter(XL_CHART_TYPE.CONE_BAR_CLUSTERED, cd).xml

    with pytest.raises(
        NotImplementedError, match=r"no _barDir_xml\(\) for chart type 5$"
    ):
        _ = _BarChartXmlWriter(5, cd).xml


def test_t30b_121_slide_and_theme_factories_use_kit_bind() -> None:
    """T30b-121 (p21-R1): oracle CT_Slide / CT_OfficeStyleSheet factory TypeErrors."""
    from pptx.oxml.slide import CT_Slide as OracleSlide
    from pptx.oxml.theme import CT_OfficeStyleSheet as OracleTheme
    from rusty_pptx.oxml.slide import CT_Slide
    from rusty_pptx.oxml.theme import CT_OfficeStyleSheet

    cases = [
        (OracleSlide.new, CT_Slide.new, (1,), {}),
        (OracleSlide.new, CT_Slide.new, (), {"_cls": 1}),
        (OracleSlide._sld_xml, CT_Slide._sld_xml, (1,), {}),
        (OracleSlide._childTnLst_timing_xml, CT_Slide._childTnLst_timing_xml, (1,), {}),
        (OracleTheme.new_default, CT_OfficeStyleSheet.new_default, (1,), {}),
        (OracleTheme.new_default, CT_OfficeStyleSheet.new_default, (), {"cls": 1}),
    ]
    for oracle, actual, args, kwargs in cases:
        with pytest.raises(TypeError) as oracle_error:
            oracle(*args, **kwargs)
        with pytest.raises(TypeError) as actual_error:
            actual(*args, **kwargs)
        assert actual_error.value.args == oracle_error.value.args


@pytest.mark.parametrize("factory", ["slide", "theme"])
def test_ck16_class_factories_accept_keyword_receiver(factory: str) -> None:
    from rusty_pptx.oxml.slide import CT_Slide
    from rusty_pptx.oxml.theme import CT_OfficeStyleSheet

    cls, name = {
        "slide": (CT_Slide, "new"),
        "theme": (CT_OfficeStyleSheet, "new_default"),
    }[factory]
    method = getattr(cls, name)
    assert method().tag == method.__func__(cls=cls).tag


def test_t30b_122_new_placeholder_sp_uses_format_not_str() -> None:
    """T30b-122 (p21-R2): oracle uses format() for id_ and name in new_placeholder_sp."""
    from rusty_pptx.enum.shapes import PP_PLACEHOLDER
    from rusty_pptx.oxml.shapes.autoshape import CT_Shape

    class FmtStr(str):
        def __format__(self, spec):
            return "FMT"

    class FmtInt(int):
        def __format__(self, spec):
            return "7"

    sp = CT_Shape.new_placeholder_sp(
        FmtInt(3), FmtStr("STR"), PP_PLACEHOLDER.TITLE, "horz", "full", 0
    )
    assert (sp.nvSpPr.cNvPr.id, sp.nvSpPr.cNvPr.name) == (7, "FMT")


def test_t30b_123_surrogate_in_direct_factory_raises_xml_syntax_error() -> None:
    """T30b-123 (p21-R3): oracle raises XMLSyntaxError on lone surrogate in factory XML."""
    from lxml.etree import XMLSyntaxError
    from rusty_pptx.enum.shapes import PP_PLACEHOLDER
    from rusty_pptx.oxml.shapes.autoshape import CT_Shape
    from rusty_pptx.oxml.shapes.graphfrm import CT_GraphicalObjectFrame

    with pytest.raises(XMLSyntaxError, match="Invalid bytes in character encoding"):
        CT_Shape.new_placeholder_sp(
            1, "\ud800", PP_PLACEHOLDER.TITLE, "horz", "full", 0
        )
    with pytest.raises(XMLSyntaxError, match="Invalid bytes in character encoding"):
        CT_GraphicalObjectFrame.new_graphicFrame(1, "\ud800", 0, 0, 10, 10)
    with pytest.raises(XMLSyntaxError, match="Invalid bytes in character encoding"):
        CT_GraphicalObjectFrame.new_ole_object_graphicFrame(
            1, "obj", "rId1", "\ud800", "rId2", 0, 0, 10, 10, 10, 10
        )


def test_t30b_124_ole_graphic_frame_formats_coords_twice_in_template_order() -> None:
    """T30b-124 (p21-R4): oracle f-string formats x, y, cx, cy twice in template order."""
    from rusty_pptx.oxml.shapes.graphfrm import CT_GraphicalObjectFrame

    order: list[str] = []

    class Probe:
        def __init__(self, tag: str, val: str):
            self.tag = tag
            self.val = val

        def __format__(self, spec: str) -> str:
            order.append(self.tag)
            return self.val

    CT_GraphicalObjectFrame.new_ole_object_graphicFrame(
        Probe("id_", "1"),
        Probe("name", "obj"),
        Probe("ole", "rId1"),
        Probe("prog", "Prog"),
        Probe("icon", "rId2"),
        Probe("x", "10"),
        Probe("y", "20"),
        Probe("cx", "30"),
        Probe("cy", "40"),
        Probe("imgW", "50"),
        Probe("imgH", "60"),
    )
    assert order == [
        "id_",
        "name",
        "x",
        "y",
        "cx",
        "cy",
        "ole",
        "imgW",
        "imgH",
        "prog",
        "icon",
        "x",
        "y",
        "cx",
        "cy",
    ]


def test_t30b_125_get_xfrm_attr_falls_back_to_inherited_element_properties() -> None:
    """T30b-125 (p21-R5): oracle _get_xfrm_attr('tag') returns a:xfrm Clark tag."""
    from rusty_pptx.oxml.shapes.autoshape import CT_Shape

    sp = CT_Shape.new_autoshape_sp(1, "s", "rect", 0, 0, 100, 100)
    assert (
        sp._get_xfrm_attr("tag")
        == "{http://schemas.openxmlformats.org/drawingml/2006/main}xfrm"
    )


def test_ck18_xfrm_lookup_returns_methods_and_preserves_missing_names() -> None:
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls
    from rusty_pptx.oxml.shapes.autoshape import CT_Shape

    shape = CT_Shape.new_autoshape_sp(1, "s", "rect", 0, 0, 100, 100)
    for name in ("get_or_add_off", "_new_off"):
        assert callable(shape._get_xfrm_attr(name))

    class Name(str):
        def __str__(self):
            raise RuntimeError("name conversion called")

    for name in ("\ud800", Name("\ud800")):
        with pytest.raises(AttributeError) as error:
            shape._get_xfrm_attr(name)
        if sys.version_info >= (3, 10):
            assert error.value.name is name
    without_xfrm = parse_xml(f"<p:sp {nsdecls('p')}><p:spPr/></p:sp>")
    assert without_xfrm._get_xfrm_attr(object()) is None


def test_ck19_axis_orientation_preserves_original_string_subclass() -> None:
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    class Orientation(str):
        def __eq__(self, other):
            return other == "maxMin"

    axis = parse_xml(f"<c:catAx {nsdecls('c')}><c:scaling/></c:catAx>")
    axis.orientation = Orientation("descending")
    assert '<c:orientation val="descending"/>' in axis.xml


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize(
    ("cls", "xml", "member"),
    [
        ("ValueAxis", "<c:valAx {ns}><c:scaling/></c:valAx>", "has_major_gridlines"),
        ("ValueAxis", "<c:valAx {ns}><c:scaling/></c:valAx>", "has_minor_gridlines"),
        ("ValueAxis", "<c:valAx {ns}><c:scaling/></c:valAx>", "has_title"),
        ("ValueAxis", "<c:valAx {ns}><c:scaling/></c:valAx>", "reverse_order"),
        ("AxisTitle", "<c:title {ns}/>", "has_text_frame"),
    ],
)
def test_chart_axis_boolean_setters_use_the_module_conversion(
    monkeypatch, library, cls, xml, member
):
    from importlib import import_module

    axis = import_module(f"{library}.chart.axis")
    parse_xml = import_module(f"{library}.oxml").parse_xml
    ns = import_module(f"{library}.oxml.ns").nsdecls("c")
    receiver = getattr(axis, cls)(parse_xml(xml.format(ns=ns)))
    calls = []

    def convert(value):
        calls.append(value)
        return 1 if value else True

    monkeypatch.setattr(axis, "bool", convert, raising=False)
    setattr(receiver, member, True)
    assert getattr(receiver, member) is False
    setattr(receiver, member, False)
    assert getattr(receiver, member) is True
    assert calls == [True, False]


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_missing_axis_enum_is_a_name_error(monkeypatch, library):
    from importlib import import_module

    axis = import_module(f"{library}.chart.axis")
    parse_xml = import_module(f"{library}.oxml").parse_xml
    ns = import_module(f"{library}.oxml.ns").nsdecls("c")
    receiver = axis.ValueAxis(parse_xml(f"<c:valAx {ns}/>"))
    monkeypatch.delattr(axis, "XL_TICK_MARK")
    with pytest.raises(NameError, match="name 'XL_TICK_MARK' is not defined"):
        _ = receiver.major_tick_mark


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("missing", [False, True])
def test_categories_constructor_resolves_its_module_class(
    monkeypatch, library, missing
):
    from importlib import import_module

    category = import_module(f"{library}.chart.category")
    original = category.Categories
    if missing:
        monkeypatch.delattr(category, "Categories")
        with pytest.raises(NameError, match="name 'Categories' is not defined"):
            original(None)
    else:
        monkeypatch.setattr(category, "Categories", int)
        with pytest.raises(TypeError, match=r"super\(type, obj\)"):
            original(None)


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_categories_constructor_can_resolve_object_as_its_module_class(
    monkeypatch, library
):
    from importlib import import_module

    category = import_module(f"{library}.chart.category")
    original = category.Categories
    monkeypatch.setattr(category, "Categories", object)
    chart = object()

    assert original(chart)._xChart is chart


def test_t30b_146_sld_id_lookup_raises_attribute_error_for_non_sld_id_nodes() -> None:
    """T30b-146 (p25-R1): oracle raises AttributeError on comment child of p:sldIdLst."""
    from rusty_pptx import Presentation
    from rusty_pptx.oxml import parse_xml

    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    comment = parse_xml("<p:root xmlns:p='urn:p'><!--c--></p:root>")[0]
    prs.slides._sldIdLst.insert(0, comment)

    with pytest.raises(AttributeError, match="no attribute 'rId'"):
        prs.part.slide_id(s.part)
    with pytest.raises(AttributeError, match="no attribute 'id'"):
        prs.part.get_slide(256)


def test_t30b_150_is_latent_fallback_compares_member_first_and_short_circuits() -> None:
    """T30b-150 (p25-R5): oracle `ph_type not in (DATE, FOOTER, SLIDE_NUMBER)` short-circuits."""
    from types import SimpleNamespace

    from rusty_pptx.enum.shapes import PP_PLACEHOLDER
    from rusty_pptx.slide import SlideLayout

    seen: list[object] = []

    class ProbeEq:
        def __eq__(self, other):
            seen.append(other)
            return other == PP_PLACEHOLDER.DATE

    class FakePh:
        element = SimpleNamespace(ph_type=ProbeEq())

    class FakeLayout(SlideLayout):
        @property
        def placeholders(self):
            return [FakePh()]

    layout = FakeLayout(None, None)
    assert list(layout.iter_cloneable_placeholders()) == []
    assert seen == [PP_PLACEHOLDER.DATE]


def test_t30b_195_overlong_url_emits_user_warning() -> None:
    """T30b-195 (p34-R2): oracle emits UserWarning on URL > 2079 chars (and raises under -W error)."""
    import warnings

    from rusty_pptx.chart.data import CategoryChartData

    cd = CategoryChartData()
    cd.categories = ["a"]
    cd.add_series("s", ["http://x/" + "a" * 2100])
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        _ = cd.xlsx_blob
    assert any(
        issubclass(w.category, UserWarning)
        and "exceeds Excel's limit for URLs" in str(w.message)
        for w in caught
    ), caught

    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        with pytest.raises(UserWarning, match="exceeds Excel's limit for URLs"):
            _ = cd.xlsx_blob


def test_t30b_199_multilevel_tuple_category_label_percent_formatting() -> None:
    """T30b-199 (p35-R1): oracle applies `"%s" % name` without wrapping tuple labels."""
    from rusty_pptx.chart.data import CategoryChartData
    from rusty_pptx.chart.xmlwriter import ChartXmlWriter
    from rusty_pptx.enum.chart import XL_CHART_TYPE

    cd2 = CategoryChartData()
    a = cd2.add_category("A")
    a.add_sub_category(("x", "y"))
    cd2.add_series("S", (1,))
    with pytest.raises(
        TypeError, match="not all arguments converted during string formatting"
    ):
        _ = ChartXmlWriter(XL_CHART_TYPE.BAR_CLUSTERED, cd2).xml

    cd1 = CategoryChartData()
    a1 = cd1.add_category("A")
    a1.add_sub_category(("only",))
    cd1.add_series("S", (1,))
    xml1 = ChartXmlWriter(XL_CHART_TYPE.BAR_CLUSTERED, cd1).xml
    assert "<c:v>only</c:v>" in xml1


def test_t30b_206_py_float_str_matches_python_repr_for_powers_of_two() -> None:
    """T30b-206 (p37-R1): oracle prints 6.189700196426902e+26 for 2.0**89."""
    from rusty_pptx import Presentation
    from rusty_pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    p = slide.shapes.add_textbox(
        Inches(1), Inches(1), Inches(1), Inches(1)
    ).text_frame.paragraphs[0]
    with pytest.raises(ValueError, match=r"got 6\.189700196426902e\+26"):
        p.line_spacing = 2.0**89


def test_t30b_208_universal_measure_unknown_unit_key_error_arg() -> None:
    """T30b-208 (p37-R3): oracle raises KeyError('ip'), not KeyError(\"'ip'\")."""
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    ns = nsdecls("a", "p")
    sp = parse_xml(
        f'<p:sp {ns}><p:nvSpPr><p:cNvPr id="2" name="s"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="1ip" y="0"/><a:ext cx="1" cy="1"/></a:xfrm></p:spPr></p:sp>'
    )
    with pytest.raises(KeyError) as exc_info:
        _ = sp.x
    assert exc_info.value.args == ("ip",)


def test_t30b_211_hex_color_does_not_strip_ascii_separators() -> None:
    """T30b-211 (p37-M1): oracle rejects \\x1c in ST_HexColorRGB (int() does not strip 0x1c-0x1f)."""
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    ns = nsdecls("a")
    srgb = parse_xml(f"<a:srgbClr {ns}/>")
    with pytest.raises(ValueError, match="RGB string must be valid hex string"):
        srgb.val = "\x1c12345"


def test_t30b_215_shape_iteration_keeps_comment_resume_point_under_mutation() -> None:
    """T30b-215 (p39-R3): oracle yields ['S0', 'S2'] when S1 after comment is removed during S0."""
    from rusty_pptx import Presentation
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    s0 = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(1), Inches(1))
    s0.name = "S0"
    comment = parse_xml("<p:root xmlns:p='urn:p'><!--c--></p:root>")[0]
    slide.shapes._spTree.append(comment)
    s1 = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(1), Inches(1))
    s1.name = "S1"
    s2 = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(1), Inches(1))
    s2.name = "S2"

    seen: list[str] = []
    for sh in slide.shapes:
        seen.append(sh.name)
        if sh.name == "S0":
            s1._element.getparent().remove(s1._element)
    assert seen == ["S0", "S2"]


def test_t30b_222_st_orientation_supports_validate_and_xml_conversion() -> None:
    """T30b-222 (p40-R4): oracle ST_Orientation exposes validate, from_xml, to_xml."""
    from rusty_pptx.oxml.chart.axis import ST_Orientation

    assert ST_Orientation.from_xml("maxMin") == "maxMin"
    assert ST_Orientation.to_xml("minMax") == "minMax"
    with pytest.raises(
        ValueError, match=r"must be one of \('maxMin', 'minMax'\), got 'x'"
    ):
        ST_Orientation.validate("x")


def test_t30b_440_chart_data_len_follows_python_negative_and_overflow_rules() -> None:
    """T30b-440 (S043): oracle raises ValueError on <0 and index-sized OverflowError on huge __len__."""
    from rusty_pptx.chart.data import Categories, CategoryChartData, CategorySeriesData

    class BadLen:
        def __init__(self, value):
            self.value = value

        def __len__(self):
            return self.value

    cd = CategoryChartData()
    cats = Categories()
    ser = CategorySeriesData(cd, "s", None)
    for obj, attr in ((cd, "_series"), (cats, "_categories"), (ser, "_data_points")):
        setattr(obj, attr, BadLen(-1))
        with pytest.raises(ValueError, match=r"__len__\(\) should return >= 0"):
            len(obj)
        setattr(obj, attr, BadLen(2**100))
        with pytest.raises(
            OverflowError, match=r"cannot fit 'int' into an index-sized integer"
        ):
            len(obj)


def test_t30b_442_values_ref_uses_format_and_date_subclass_uses_toordinal() -> None:
    """T30b-442 (S043): oracle uses str.format in values_ref and toordinal() for date subclasses."""
    import datetime
    import io
    import zipfile

    from rusty_pptx.chart.data import CategoryChartData
    from rusty_pptx.chart.xlsx import CategoryWorkbookWriter

    class FmtCol(str):
        def __format__(self, spec: str) -> str:
            return "FMT"

    class CustomWriter(CategoryWorkbookWriter):
        def _series_col_letter(self, series):
            return FmtCol("B")

    assert CustomWriter(None).values_ref([1, 2]) == "Sheet1!$FMT$2:$FMT$3"

    class CustomDate(datetime.date):
        def toordinal(self) -> int:
            return datetime.date(2020, 1, 2).toordinal()

    cd = CategoryChartData()
    cd.categories = ["A"]
    cd.add_series("S", [CustomDate(2000, 1, 1)])
    with zipfile.ZipFile(io.BytesIO(cd.xlsx_blob)) as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    # 2020-01-02 is Excel serial 43832 (2000-01-01 would be 36526)
    assert "<v>43832</v>" in sheet_xml, sheet_xml


def _assert_recursion_probe_pair(
    oracle: str, actual: str, limit: int, *, expected_delta: int = 0
) -> None:
    def depth(result: str) -> int:
        parts = result.split()
        assert len(parts) == 2 and parts[0] == "RecursionError", (limit, result)
        reached = int(parts[1])
        assert reached > 0, (limit, result)
        return reached

    upstream_depth = depth(oracle)
    assert depth(actual) - upstream_depth == expected_delta, (limit, actual, oracle)


# DIV-295: the 3.9 and 3.10 chart replacement probes differ at exactly these limits.
_CK25_LEGACY_DELTAS = {200: 1, 201: 0, 202: 1}


def test_ck25_recursion_probe_rejects_matching_non_recursion_failures() -> None:
    with pytest.raises(AssertionError):
        _assert_recursion_probe_pair(
            "AttributeError 0", "AttributeError 0", 200, expected_delta=1
        )


@pytest.mark.parametrize(
    ("limit", "oracle", "actual"),
    [(200, 93, 95), (200, 93, 92), (201, 94, 93), (201, 94, 95)],
)
def test_ck25_legacy_recursion_probe_rejects_unregistered_depth_deltas(
    limit, oracle, actual
) -> None:
    with pytest.raises(AssertionError, match=f"RecursionError {actual}"):
        _assert_recursion_probe_pair(
            f"RecursionError {oracle}",
            f"RecursionError {actual}",
            limit,
            expected_delta=_CK25_LEGACY_DELTAS[limit],
        )


def _ck25_probe(script: str, library: str, limit: int) -> str:
    return subprocess.run(
        [sys.executable, "-I", "-c", script, library, str(limit)],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    ).stdout.strip()


def test_t30b_293_lazyproperty_depths_match_python_pptx() -> None:
    """T30b-293 (S097): slide and workbook-writer lazyproperties match python-pptx depth."""
    probe_slide = """
import importlib, sys
root, limit = sys.argv[1], int(sys.argv[2])
cls = importlib.import_module(root + ".slide").SlideMaster
depth = [0]
def again(self):
    depth[0] += 1
    return Stand().slide_layouts
Stand = type("Stand", (), {"slide_layouts": vars(cls)["slide_layouts"], "_element": property(again)})
sys.setrecursionlimit(limit)
try:
    Stand().slide_layouts
    out = "returned"
except BaseException as exc:
    out = type(exc).__name__
finally:
    sys.setrecursionlimit(1000)
print(out, depth[0])
"""
    probe_wb = """
import importlib, sys
root, limit = sys.argv[1], int(sys.argv[2])
cd_mod = importlib.import_module(root + ".chart.data")
depth = [0]
def hook(self):
    depth[0] += 1
    return cd_mod.CategoryChartData()._workbook_writer
cd_mod.CategoryWorkbookWriter = hook
sys.setrecursionlimit(limit)
try:
    cd_mod.CategoryChartData()._workbook_writer
    out = "returned"
except BaseException as exc:
    out = type(exc).__name__
finally:
    sys.setrecursionlimit(1000)
print(out, depth[0])
"""
    for script, lim in ((probe_slide, 201), (probe_slide, 600), (probe_wb, 1000)):
        o = _ck25_probe(script, "pptx", lim)
        r = _ck25_probe(script, "rusty_pptx", lim)
        _assert_recursion_probe_pair(o, r, lim)


def test_t30b_300_replace_data_reentry_depth_matches_python_pptx() -> None:
    """T30b-300 (S105): recursive replace_data terminates within the measured depth."""
    script = """
import importlib, sys
root, limit = sys.argv[1], int(sys.argv[2])
mod = importlib.import_module(root)
cd_mod = importlib.import_module(root + ".chart.data")
enum = importlib.import_module(root + ".enum.chart")
util = importlib.import_module(root + ".util")
prs = mod.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])
cd0 = cd_mod.CategoryChartData()
cd0.categories = ["A"]
cd0.add_series("S", [1])
chart = slide.shapes.add_chart(
    enum.XL_CHART_TYPE.COLUMN_CLUSTERED, util.Inches(1), util.Inches(1), util.Inches(3), util.Inches(2), cd0
).chart
depth = [0]
class RecCD(cd_mod.CategoryChartData):
    @property
    def xlsx_blob(self):
        depth[0] += 1
        c = RecCD()
        c.categories = ["A"]
        c.add_series("S", [1])
        return chart.replace_data(c)
c = RecCD()
c.categories = ["A"]
c.add_series("S", [1])
sys.setrecursionlimit(limit)
try:
    chart.replace_data(c)
    out = "returned"
except BaseException as exc:
    out = type(exc).__name__
finally:
    sys.setrecursionlimit(1000)
print(out, depth[0])
"""
    for lim, legacy_delta in _CK25_LEGACY_DELTAS.items():
        o = _ck25_probe(script, "pptx", lim)
        r = _ck25_probe(script, "rusty_pptx", lim)
        expected = legacy_delta if sys.version_info[:2] in ((3, 9), (3, 10)) else 0
        _assert_recursion_probe_pair(o, r, lim, expected_delta=expected)


def test_t30b_309_classmethod_and_staticmethod_arity_wording() -> None:
    """T30b-309 (S116): classmethod/staticmethod arity errors follow CPython wording."""
    import pptx.opc.package as op
    import pptx.shapes.autoshape as oa
    import rusty_pptx.opc.package as rp
    import rusty_pptx.shapes.autoshape as ra

    for rfn, ofn in (
        (rp.OpcPackage.open, op.OpcPackage.open),
        (rp.Part.load, op.Part.load),
        (rp.XmlPart.load, op.XmlPart.load),
        (ra.AutoShapeType.id_from_prst, oa.AutoShapeType.id_from_prst),
        (ra.Adjustment._denormalize, oa.Adjustment._denormalize),
        (
            ra.AdjustmentCollection._update_adjustments_with_actuals,
            oa.AdjustmentCollection._update_adjustments_with_actuals,
        ),
    ):
        with pytest.raises(TypeError) as oe:
            ofn(*range(10))
        with pytest.raises(TypeError) as re_exc:
            rfn(*range(10))
        assert str(re_exc.value) == str(oe.value)


def test_t30b_309_private_classmethod_preserves_bound_argument():
    import inspect
    from io import BytesIO

    from rusty_pptx.opc.serialized import _PhysPkgWriter

    assert list(inspect.signature(_PhysPkgWriter.factory).parameters) == ["pkg_file"]
    assert _PhysPkgWriter.factory(BytesIO()).__class__.__name__ == "_ZipPkgWriter"


def test_ck02_iterator_defers_overridable_chart_read() -> None:
    from rusty_pptx.chart.category import Categories
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    reads = []

    class Watched(Categories):
        def __getattribute__(self, name):
            if name == "_xChart":
                reads.append(name)
            return super().__getattribute__(name)

    chart = parse_xml(f"<c:barChart {nsdecls('c')}/>")
    cats = Watched(chart)
    reads.clear()
    iterator = iter(cats)
    assert reads == []
    assert list(iterator) == []
    assert reads == ["_xChart"]
