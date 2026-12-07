"""Cases the Markdown export got wrong once: each deck comes from `make_export_deck.py --edge`,
and each is checked against the python-pptx reference and against what CommonMark makes of it."""

from __future__ import annotations

import pytest
from rusty_pptx import fast

from tests.fast import export_support as ex
from tests.fast import md_structure


def candidate(path, notes=True, tables=True):
    return fast.to_markdown(path, notes=notes, tables=tables)


def assert_matches_reference(path):
    for notes, tables in ex.FLAGS:
        expected = ex.run_reference(path)["markdown"][ex.key(notes, tables)]
        assert candidate(path, notes, tables) == expected, (notes, tables)


def test_a_table_selected_as_the_title_keeps_its_cells(edge_deck):
    path = edge_deck("table-title")
    text = candidate(path)
    assert "| head | other |\n| --- | --- |\n| a | b |" in text
    assert md_structure.blocks(text)[0] == ("h2", "Slide 1")
    assert "head" not in candidate(path, tables=False)
    assert_matches_reference(path)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("### foo ###", (3, "foo")),
        ("### foo \\###", (3, "foo ###")),
        ("## foo #\\##", (2, "foo ###")),
        ("# foo \\#", (1, "foo #")),
        ("## Slide 1 — Topic #", (2, "Slide 1 — Topic")),
        ("## Slide 1 — #", (2, "Slide 1 —")),
        ("## Slide 1 — a # b", (2, "Slide 1 — a # b")),
    ],
)
def test_the_structure_model_follows_the_commonmark_heading_examples(source, expected):
    assert md_structure.heading(source) == expected


def test_the_structure_model_lets_the_right_lines_interrupt_a_paragraph():
    for line in ("# h", "1. a", "- a", "> q", "```", "---", "<div>"):
        assert md_structure.interrupts_paragraph(line), line
    for line in ("2. a", "1.", "-", "<br>", "<span>", "text", "    indented"):
        assert not md_structure.interrupts_paragraph(line), line
    assert md_structure.blocks("a\n1. b") == [("p", "a"), ("list", "1. b")]
    assert md_structure.blocks("a\n2. b") == [("p", "a\n2. b")]
    assert md_structure.blocks("<br>\nrest") == [("html", "<br>\nrest")]
    assert md_structure.blocks("x<br>\n<br>\ny") == [("p", "x<br>\n<br>\ny")]


def test_a_title_keeps_its_closing_hashes(edge_deck):
    path = edge_deck("closing-hash")
    text = candidate(path)
    assert [b for b in md_structure.blocks(text)] == [
        ("h2", "Slide 1 — Topic #"),
        ("h2", "Slide 2 — Hashes ###"),
        ("h2", "Slide 3 — Slash \\#"),
        ("h2", "Slide 4 — #"),
        ("h2", "Slide 5 — Mid # word"),
    ]
    assert_matches_reference(path)


def test_ragged_rows_are_paragraph_text_whatever_their_first_cell_says(edge_deck):
    path = edge_deck("ragged-markers")
    text = candidate(path)
    structure = md_structure.blocks(text)
    assert [kind for kind, _ in structure] == ["h2", "p", "h2", "p", "h2", "p"]
    assert structure[1][1].split("\n")[:3] == [
        "# Heading | r0c1 | r0c2<br>",
        "1. Item<br>",
        "- bullet | r2c1 | r2c2<br>",
    ]
    assert structure[3][1].endswith("second | row")
    assert structure[5][1].startswith("last | slide")
    assert_matches_reference(path)


def test_a_deck_ending_in_a_row_without_cells_ends_in_one_line_feed(edge_deck):
    text = candidate(edge_deck("ragged-markers"))
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert "\n\n\n" not in text


def test_a_paragraph_of_only_breaks_is_kept_and_an_empty_one_is_not(edge_deck):
    path = edge_deck("break-only")
    text = candidate(path)
    assert text == "## Slide 1\n\nbefore\n\n<br>\n\n<br><br>\n\nafter\n"
    assert_matches_reference(path)


def test_notes_without_a_body_frame_are_absent_and_an_empty_frame_is_empty(edge_deck):
    path = edge_deck("notes-frame")
    records = fast.extract_text(path, notes=True)
    assert [r.notes for r in records] == [None, "", "kept"]
    text = candidate(path)
    assert text == (
        "## Slide 1\n\n## Slide 2\n\n### Notes\n\n## Slide 3\n\n### Notes\n\nkept\n"
    )
    assert_matches_reference(path)
    for notes, tables in ex.FLAGS:
        expected = ex.run_reference(path)["records"][ex.key(notes, tables)]
        assert ex.candidate_records(path, notes, tables) == expected


def test_parse_still_gives_notes_without_a_body_frame_an_empty_one(edge_deck):
    deck = fast.parse(edge_deck("notes-frame"))
    frames = [s.notes.text_frame for s in deck.slides]
    assert [[p.text for p in f.paragraphs] for f in frames] == [[""], [""], ["kept"]]
