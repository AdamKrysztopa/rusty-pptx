"""Before CPython 3.12 one counter holds frames and C calls, so a native `__len__` body costs what
upstream's body costs only if it is charged for exactly the calls it replaces, and the placeholder
walk reserves the depth of the Shape accessors only where it reads them.

The oracle is python-pptx 1.0.2 running the same chain."""

from __future__ import annotations

import json
import subprocess
import sys
from importlib import import_module

import pytest

from tests.probe_stack import argv

pytestmark = pytest.mark.skipif(
    sys.version_info >= (3, 12),
    reason="from 3.12 the C limit counts apart from the frame limit",
)

# Chains of the objects a production `__len__` asks: (module, class, the attributes read, in order).
LENGTHS = {
    "Categories": ("chart.data", "Categories", ["_categories"]),
    "_BaseChartData": ("chart.data", "_BaseChartData", ["_series"]),
    "_BaseSeriesData": ("chart.data", "_BaseSeriesData", ["_data_points"]),
    "FreeformBuilder": ("shapes.freeform", "FreeformBuilder", ["_drawing_operations"]),
    "AdjustmentCollection": (
        "shapes.autoshape",
        "AdjustmentCollection",
        ["_adjustments_"],
    ),
    "_GradientStops": ("dml.fill", "_GradientStops", ["_gsLst"]),
    "Slides": ("slide", "Slides", ["_sldIdLst"]),
    "SlideLayouts": ("slide", "SlideLayouts", ["_sldLayoutIdLst"]),
    "SlideMasters": ("slide", "SlideMasters", ["_sldMasterIdLst"]),
    "_CellCollection": ("table", "_CellCollection", ["_tr", "tc_lst"]),
    "_ColumnCollection": (
        "table",
        "_ColumnCollection",
        ["_tbl", "tblGrid", "gridCol_lst"],
    ),
    "_RowCollection": ("table", "_RowCollection", ["_tbl", "tr_lst"]),
}

PROBE = r"""
import json, sys
from importlib import import_module

root, kind, spec, room = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), int(sys.argv[4])


def chain_of_lengths(links):
    module, name, path = spec
    base = getattr(import_module(root + "." + module), name)
    first = path[0]
    node_class = type(
        "Node", (base,), {first: property(lambda self: self.__dict__["held"])}
    )
    inner = []
    for _ in range(links):
        held = inner
        for attribute in reversed(path[1:]):
            held = type("Holder", (), {})()
            setattr(held, attribute, inner)
            inner = held
        node = node_class.__new__(node_class)
        node.__dict__["held"] = held
        inner = node
    return lambda: len(inner)


def chain_of_placeholders(links):
    mixin = import_module(root + ".shapes.placeholder")._InheritsDimensions

    class Plain:
        height = None

    class Node(mixin, Plain):
        def __init__(self, base):
            self.base = base

        _base_placeholder = property(lambda self: self.base)

    head = Node(None)
    for _ in range(links):
        head = Node(head)
    return lambda: head.height


make = chain_of_placeholders if kind == "placeholder" else chain_of_lengths


def fails(links):
    call = make(links)
    sys.setrecursionlimit(room)
    try:
        call()
    except RecursionError:
        return True
    finally:
        sys.setrecursionlimit(10000)
    return False


for _ in range(100):
    make(3)()
low, high = 1, room
while low < high:
    middle = (low + high) // 2
    if fails(middle):
        high = middle
    else:
        low = middle + 1
print(low)
"""


def first_failing(root, kind, spec, room):
    done = subprocess.run(
        argv(PROBE, root, kind, json.dumps(spec), str(room)),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-600:]
    return int(done.stdout)


@pytest.mark.parametrize("room", [200, 1000])
@pytest.mark.parametrize("name", sorted(LENGTHS))
def test_a_length_chain_first_fails_where_python_pptx_does(name, room):
    spec = LENGTHS[name]
    assert first_failing("rusty_pptx", "length", spec, room) == first_failing(
        "pptx", "length", spec, room
    )


@pytest.mark.parametrize("room", [200, 1000])
def test_a_chain_of_plain_placeholders_first_fails_where_python_pptx_does(room):
    ours = first_failing("rusty_pptx", "placeholder", None, room)
    assert ours == first_failing("pptx", "placeholder", None, room)


@pytest.mark.parametrize("name", ["_Element", "_Attrib"])
def test_the_length_of_an_element_costs_what_lxmls_costs(name):
    # lxml's `__len__` is C: no Python frame stands behind it.
    def deepest(root):
        parse_xml = import_module(f"{root}.oxml").parse_xml
        element = parse_xml(
            '<a:p xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"/>'
        )
        subject = element if name == "_Element" else element.attrib

        def descend(n):
            len(subject)
            try:
                return descend(n + 1)
            except RecursionError:
                return n

        old = sys.getrecursionlimit()
        sys.setrecursionlimit(300)
        try:
            for _ in range(3):
                descend(0)
            return descend(0)
        finally:
            sys.setrecursionlimit(old)

    assert deepest("rusty_pptx") == deepest("pptx")


# The T13l review's own chains, at the top level of a script and at its limit of 200.
REVIEW = r"""
import importlib, sys

root, kind = sys.argv[1], sys.argv[2]
Categories = importlib.import_module(root + ".chart.data").Categories
Mixin = importlib.import_module(root + ".shapes.placeholder")._InheritsDimensions


class Plain:
    height = None


class Node(Mixin, Plain):
    def __init__(self, base):
        self.base = base

    _base_placeholder = property(lambda self: self.base)


for links in range(1, 400):
    if kind == "lengths":
        head = []
        for _ in range(links):
            node = Categories()
            node._categories = head
            head = node
    else:
        head = Node(None)
        for _ in range(links):
            head = Node(head)
    sys.setrecursionlimit(200)
    try:
        # The review read the length from one frame deeper than the height.
        (lambda: len(head))() if kind == "lengths" else head.height
    except RecursionError:
        break
    finally:
        sys.setrecursionlimit(1000)
print(links)
"""


@pytest.mark.parametrize(("kind", "on_3_9"), [("lengths", 197), ("placeholders", 49)])
def test_the_reviews_chains_first_fail_where_python_pptx_does(kind, on_3_9):
    def first(root):
        done = subprocess.run(
            [sys.executable, "-c", REVIEW, root, kind],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        assert done.returncode == 0, done.stderr[-600:]
        return int(done.stdout)

    upstream = first("pptx")
    if sys.version_info[:2] == (3, 9):
        assert upstream == on_3_9
    assert first("rusty_pptx") == upstream
