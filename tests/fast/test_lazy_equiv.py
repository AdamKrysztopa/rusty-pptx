"""The lazy handle builds, slide by slide, the objects `parse` builds all at once."""

from __future__ import annotations

import gc

import pytest
from rusty_pptx import _native, fast

from tests.fast import support
from tests.fast.tree import to_tree


def ids(paths):
    return [str(p.relative_to(support.REPO)) for p in paths]


def all_inputs(generated):
    return [*support.inputs(), generated]


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_slides_and_header_equal_the_eager_tree(path):
    eager = to_tree(fast.parse(path))
    handle = _native._fast_open(path)
    assert len(handle) == len(eager["slides"])
    assert [to_tree(handle.slide(i)) for i in range(len(handle))] == eager["slides"]
    header = to_tree(handle.header())
    assert header["slides"] == []
    assert header == {**eager, "slides": []}


def test_generated_deck_is_equal_too(generated):
    eager = to_tree(fast.parse(generated))
    handle = _native._fast_open(generated)
    assert len(handle) == len(eager["slides"]) > 1
    assert [to_tree(handle.slide(i)) for i in range(len(handle))] == eager["slides"]


def test_two_calls_give_distinct_objects_with_equal_trees():
    handle = _native._fast_open(support.DECK300)
    a, b = handle.slide(3), handle.slide(3)
    assert a is not b
    assert a.shapes[0] is not b.shapes[0]
    assert a.relationships and a.relationships[0] is not b.relationships[0]
    assert to_tree(a) == to_tree(b)


def test_a_slide_outlives_its_handle():
    handle = _native._fast_open(support.DECK300)
    slide = handle.slide(2)
    expected = to_tree(slide)
    del handle
    gc.collect()
    assert to_tree(slide) == expected
    assert slide.relationships == slide.relationships


@pytest.mark.parametrize("index", [10, 11, 1000, -1, -11, 2**40, 2**70, -(2**70)])
def test_an_index_out_of_range_is_an_index_error(index):
    handle = _native._fast_open(support.REPO / "bench" / "fixtures" / "deck10.pptx")
    assert len(handle) == 10
    with pytest.raises(IndexError):
        handle.slide(index)


@pytest.mark.parametrize("index", ["0", None, 1.5])
def test_a_non_integer_index_is_a_type_error(index):
    handle = _native._fast_open(support.REPO / "bench" / "fixtures" / "deck10.pptx")
    with pytest.raises(TypeError):
        handle.slide(index)


def test_handle_of_a_deck_without_slides_is_empty():
    path = next(p for p in support.corpus_inputs() if not fast.parse(p).slides)
    handle = _native._fast_open(path)
    assert len(handle) == 0
    assert handle.header().slides == ()
    with pytest.raises(IndexError):
        handle.slide(0)


def test_errors_are_the_parse_errors():
    with pytest.raises(fast.ParseError):
        _native._fast_open(b"not a zip")
    with pytest.raises(fast.ParseError):
        _native._fast_parse_json(b"not a zip")
    with pytest.raises(FileNotFoundError):
        _native._fast_open("/nonexistent/deck.pptx")


ENTRIES = {
    "parse": fast.parse,
    "open": _native._fast_open,
    "json": _native._fast_parse_json,
}


@pytest.mark.parametrize("name", ENTRIES)
def test_strict_reaches_each_entry_and_changes_its_outcome(name):
    entry = ENTRIES[name]
    entry(support.CHARTS)
    entry(support.CHARTS, strict=False)
    with pytest.raises(fast.ParseError, match="stockChart"):
        entry(support.CHARTS, strict=True)
