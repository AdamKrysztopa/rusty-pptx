"""FP8 on the FP1 inputs: a rewrite keeps every member as it was, so both libraries and `fast.parse`
read the output as they read the source."""

from __future__ import annotations

import pytest
import rusty_pptx
from rusty_pptx import fast

from tests import fp8_support as s
from tests.fast import support
from tests.oracle import decks


def ids(paths):
    return [str(p.relative_to(support.REPO)) for p in paths]


def check(path, tmp_path, renamed=()):
    dst = tmp_path / "out.pptx"
    s.rewrite(path, dst)
    assert s.names(dst) == s.names(path)
    assert s.member_bytes(dst) == s.member_bytes(path)
    assert support.candidate_tree(fast.parse(dst)) == support.candidate_tree(
        fast.parse(path)
    )
    assert rusty_pptx.Presentation(str(dst)) is not None
    support.differential(dst)
    before, after = support.oracle(path), support.oracle(dst)
    assert after["changed_parts"] == before["changed_parts"] == []
    assert after["renamed_parts"] == before["renamed_parts"] == list(renamed)


def test_the_round_trip_covers_the_whole_fast_corpus():
    assert len(support.inputs()) >= 20
    assert support.DECK300 in support.inputs()
    assert support.CHARTS in support.inputs()


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_rewrite_without_an_edit_is_invisible_to_every_reader(path, tmp_path):
    check(path, tmp_path)


def test_rewrite_of_the_generated_deck_is_invisible_to_every_reader(
    generated, tmp_path
):
    check(generated, tmp_path)


def test_rewrite_keeps_a_slide_stored_under_a_noncanonical_name(tmp_path):
    src = decks.with_renamed_slide(
        str(s.UPSTREAM / "dml-fill.pptx"),
        str(tmp_path / "noncanonical.pptx"),
        "slide1",
        "noncanonical",
    )
    assert "ppt/slides/noncanonical.xml" in s.names(src)
    check(src, tmp_path, renamed=["/ppt/slides/noncanonical.xml"])
