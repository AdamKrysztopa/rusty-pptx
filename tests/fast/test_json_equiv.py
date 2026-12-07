"""`_fast_parse_json` states the tree `parse` builds."""

from __future__ import annotations

import json
import math

import pytest
from rusty_pptx import _native, fast

from tests.fast import support
from tests.fast.tree import to_tree

DECK10 = support.REPO / "bench" / "fixtures" / "deck10.pptx"
TEXT = 'déjà 日本語 \U0001f600 "q" \\ / \t �'


def ids(paths):
    return [str(p.relative_to(support.REPO)) for p in paths]


def expected(source):
    return support.json_form(to_tree(fast.parse(source)))


def wire_diff(got, want, where="$"):
    """The first place two trees differ as the wire states them: by type (`True` is not `1`,
    `1.0` is not `1`), by the sign of a zero, and by every key and element."""
    if type(got) is not type(want):
        return f"{where}: {got!r} is a {type(got).__name__}, expected {type(want).__name__}"
    if isinstance(got, dict):
        if list(got) != list(want):
            return f"{where}: keys {list(got)} != {list(want)}"
        for key in got:
            found = wire_diff(got[key], want[key], f"{where}.{key}")
            if found:
                return found
    elif isinstance(got, list):
        if len(got) != len(want):
            return f"{where}: {len(got)} items, expected {len(want)}"
        for i, (a, b) in enumerate(zip(got, want)):
            found = wire_diff(a, b, f"{where}[{i}]")
            if found:
                return found
    elif isinstance(got, float):
        if got != want or math.copysign(1.0, got) != math.copysign(1.0, want):
            return f"{where}: {got!r} != {want!r}"
    elif got != want:
        return f"{where}: {got!r} != {want!r}"
    return None


def assert_same_wire(got, want):
    found = wire_diff(got, want)
    assert found is None, found


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_json_equals_the_tree(path):
    assert_same_wire(json.loads(_native._fast_parse_json(path)), expected(path))


def test_generated_deck_json_equals_the_tree(generated):
    assert_same_wire(
        json.loads(_native._fast_parse_json(generated)), expected(generated)
    )


def find(tree, test):
    """The first (container, key) holding a value `test` accepts, depth first."""
    if isinstance(tree, dict):
        items = list(tree.items())
    elif isinstance(tree, list):
        items = list(enumerate(tree))
    else:
        return None
    for key, value in items:
        if test(value):
            return tree, key
        found = find(value, test)
        if found:
            return found
    return None


def is_negative_zero(value):
    return isinstance(value, float) and value == 0.0 and math.copysign(1.0, value) < 0


def test_the_comparison_rejects_a_wire_type_change_that_python_equality_accepts():
    tree = expected(support.DECK300)
    holder, key = find(tree, lambda v: v is True)
    assert_same_wire(tree, expected(support.DECK300))
    holder[key] = 1
    assert holder[key] == True
    assert wire_diff(tree, expected(support.DECK300)) is not None
    assert "int" in wire_diff(tree, expected(support.DECK300))


def negative_zero_deck() -> bytes:
    return support.rewrite(
        support.CHARTS,
        {
            "ppt/charts/chart1.xml": support.replace_once(
                b"<c:v>1.0</c:v>", b"<c:v>-0.0</c:v>"
            )
        },
    )


def test_the_comparison_rejects_the_loss_of_a_negative_zero():
    blob = negative_zero_deck()
    tree = expected(blob)
    holder, key = find(tree, is_negative_zero)
    assert_same_wire(tree, expected(blob))
    holder[key] = 0.0
    assert holder[key] == -0.0
    assert wire_diff(tree, expected(blob)) is not None


def test_the_comparison_rejects_an_integer_written_as_a_float():
    assert wire_diff([1.0], [1]) is not None
    assert wire_diff({"a": 1}, {"a": True}) is not None
    assert wire_diff([0.0], [-0.0]) is not None
    assert wire_diff([0.0], [0.0]) is None


def test_the_wire_keeps_a_negative_zero_the_tree_reports():
    blob = negative_zero_deck()
    assert find(expected(blob), is_negative_zero) is not None
    assert_same_wire(json.loads(_native._fast_parse_json(blob)), expected(blob))
