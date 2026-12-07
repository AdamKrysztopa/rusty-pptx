"""The classes T30d changed against python-pptx, each library in its own interpreter
(tests/t30d_probe.py): construction, copies, pickles and subclasses, memory per instance,
recursion depth of `len`, `bool` and iteration, and the slots those go through."""

from __future__ import annotations

import functools
import gc
import json
import pathlib
import re
import sys
import tempfile
import weakref

import pytest

from tests import child_watch
from tests.oracle import harness

PROBE = pathlib.Path(__file__).resolve().with_name("t30d_probe.py")
LIBRARIES = {"oracle": "pptx", "candidate": "rusty_pptx"}

# What differs and did before T30d changed these classes.
NATIVE = {"AutoShapeType.foreign_init": "AutoShapeType keeps a native layout"}
# A series holds its element, which is native: both libraries refuse to pickle it, each naming
# its own element class.
ELEMENT_REFUSED = re.compile(
    r"TypeError: cannot pickle '[\w.]*(ElementBase|OxmlElement|CT_SeriesComposite)' object"
)
# A native collection's `__len__` and `__iter__` already raised one level earlier than
# python-pptx's functions before T30d.
LEVELS_ALLOWED = 1
# Bytes of rounding between two libraries' allocations of the same layout.
SLACK = 1.0
# The collections whose class is native: `len` and `iter` go through the C slot.
NATIVE_SLOTS = {
    "pptx.shapes.autoshape.AdjustmentCollection": ("__len__",),
    "pptx.shapes.shapetree.SlidePlaceholders": ("__len__",),
    "pptx.shapes.shapetree._BaseShapes": ("__len__", "__iter__"),
    "pptx.slide.SlideLayouts": ("__len__", "__iter__"),
    "pptx.slide.SlideMasters": ("__len__", "__iter__"),
    "pptx.slide.Slides": ("__len__", "__iter__"),
    "pptx.table._CellCollection": ("__len__", "__iter__"),
    "pptx.table._ColumnCollection": ("__len__",),
    "pptx.table._RowCollection": ("__len__",),
}


@functools.cache
def probe(side: str, mode: str) -> dict:
    argv = [harness.default_python(side), "-I", str(PROBE), LIBRARIES[side], mode]
    with tempfile.TemporaryDirectory() as scratch:
        out = pathlib.Path(scratch) / "seen.json"
        verdict = child_watch.run([*argv, str(out)], 300.0)
        assert verdict.kind == "ok", f"{side}: {verdict.kind}\n{verdict.stderr[-3000:]}"
        return json.loads(out.read_text("utf-8"))


def refused_element(key, upstream, ours) -> bool:
    name, _, what = key.partition(".")
    return (
        name.endswith("Series")
        and what.startswith("pickle")
        and all(ELEMENT_REFUSED.fullmatch(text) for text in (upstream, ours))
    )


def test_the_changed_classes_construct_copy_and_pickle_as_upstreams():
    upstream, ours = probe("oracle", "protocols"), probe("candidate", "protocols")
    assert set(upstream) == set(ours) and len(upstream) > 400
    differs = {
        key: (upstream[key], ours[key])
        for key in upstream
        if ours[key] != upstream[key]
        and key not in NATIVE
        and not refused_element(key, upstream[key], ours[key])
    }
    assert differs == {}
    assert [key for key in NATIVE if ours[key] == upstream[key]] == []


def test_no_instance_takes_more_memory_than_upstreams():
    upstream, ours = probe("oracle", "memory"), probe("candidate", "memory")
    assert set(upstream) == set(ours) and len(upstream) > 25
    heavier = {
        name: (upstream[name], ours[name])
        for name in upstream
        if ours[name] > upstream[name] + SLACK
    }
    assert heavier == {}


def test_len_bool_and_iteration_recurse_as_deep_as_upstreams():
    upstream, ours = probe("oracle", "recursion"), probe("candidate", "recursion")
    assert len(upstream) > 80
    shallower = {
        key: upstream[key] - ours.get(key, 90)
        for key in upstream
        if ours.get(key, 90) < upstream[key] - LEVELS_ALLOWED
    }
    # DIV-285: before 3.12 `list(AdjustmentCollection)` has two levels fewer than upstream's
    # (measured on CPython 3.9.25 and 3.11.18); every other cell is within LEVELS_ALLOWED.
    expected = {"adjustments.list": 2} if sys.version_info < (3, 12) else {}
    assert shallower == expected


@pytest.mark.parametrize("class_id", sorted(NATIVE_SLOTS))
def test_a_native_collection_is_counted_and_iterated_through_the_slot(class_id):
    from tests.test_surface_parity import resolve

    cls = resolve(class_id)[2]
    kinds = {name: type(cls.__dict__[name]).__name__ for name in NATIVE_SLOTS[class_id]}
    assert kinds == dict.fromkeys(NATIVE_SLOTS[class_id], "wrapper_descriptor")


def converted():
    from rusty_pptx.chart import data, series, xlsx
    from rusty_pptx.opc import package, serialized

    modules = (data, series, xlsx, package, serialized)
    return {
        name: getattr(module, name)
        for name in probe("candidate", "memory")
        for module in modules
        if hasattr(module, name)
    }


def test_a_cycle_through_the_instance_dictionary_is_collected():
    class Marker:
        pass

    classes = converted()
    assert len(classes) > 25
    kept = []
    for name, cls in classes.items():

        class Sub(cls):
            pass

        for each in (cls, Sub):
            obj = each.__new__(each)
            obj.cycle, obj.witness = obj, Marker()
            gone = weakref.ref(obj.witness)
            del obj
            gc.collect()
            if gone() is not None:
                kept.append(name)
    assert kept == []
