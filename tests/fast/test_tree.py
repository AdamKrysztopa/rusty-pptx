"""`to_tree` refuses what the public API must not return, so a normalised comparison cannot hide it."""

from __future__ import annotations

import pytest
from rusty_pptx import fast

from tests.fast import support
from tests.fast.tree import to_tree


class DeckDiff:
    """Stands in for the native class: `to_tree` dispatches on the class name."""

    def __init__(self, shape_changes, moved_slides=()):
        self.added_slides = ()
        self.removed_slides = ()
        self.moved_slides = moved_slides
        self.shape_changes = shape_changes


KEY = ((0, 1, (0,)), None)


def test_a_real_diff_normalises():
    diff = fast.diff(support.CHARTS, support.CHARTS)
    assert to_tree(diff)["shape_changes"] == []


def test_a_list_valued_public_collection_is_refused():
    with pytest.raises(TypeError, match="list, not a tuple"):
        to_tree(DeckDiff((), moved_slides=[]))


def test_a_list_valued_address_path_is_refused_before_it_can_be_normalised():
    key = ((0, 1, [0]), None)
    with pytest.raises(TypeError, match="list, not a tuple"):
        to_tree(DeckDiff(((key, None),)))


def test_an_unhashable_key_is_refused():
    key = ({"slide": 0}, None)
    with pytest.raises(TypeError):
        to_tree(DeckDiff(((key, None),)))


def test_tuples_normalise_to_lists():
    assert to_tree(DeckDiff((), moved_slides=())) == {
        "_": "DeckDiff",
        "added_slides": [],
        "removed_slides": [],
        "moved_slides": [],
        "shape_changes": [],
    }
