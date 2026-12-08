"""`fast.to_markdown` against the python-pptx reference and the committed goldens."""

from __future__ import annotations

import pathlib

import pytest
from rusty_pptx import fast

from tests.fast import export_support as ex
from tests.fast import support

INPUTS = support.inputs()
GOLDENS = support.REPO / "tests" / "fast" / "fixtures" / "markdown"
GOLDEN_FLAGS = {
    "full": (True, True),
    "no-notes": (False, True),
    "no-tables": (True, False),
    "bare": (False, False),
}


def golden(name: str) -> str:
    """The golden without its `<!-- TODO(docs) ... -->` first line."""
    raw = (GOLDENS / f"exports-{name}.md").read_bytes().decode("utf-8")
    first, _, rest = raw.partition("\n")
    assert first.startswith("<!-- TODO(docs)") and first.endswith("-->"), first
    return rest


def compare(path, notes, tables, plant=None):
    expected = ex.reference(path)["markdown"][ex.key(notes, tables)]
    got = fast.to_markdown(path, notes=notes, tables=tables)
    if plant is not None:
        got = plant(got)
    assert got == expected


@pytest.mark.parametrize("path", INPUTS, ids=ex.corpus_ids(INPUTS))
def test_markdown_equals_the_reference_for_every_flag_combination(path):
    for notes, tables in ex.FLAGS:
        compare(path, notes, tables)


def test_generated_decks_equal_the_reference(generated, exports_deck, reordered_deck):
    for path in (generated, exports_deck, reordered_deck):
        for notes, tables in ex.FLAGS:
            compare(path, notes, tables)


@pytest.mark.parametrize("name", sorted(GOLDEN_FLAGS))
def test_the_export_deck_equals_its_golden_byte_for_byte(exports_deck, name):
    notes, tables = GOLDEN_FLAGS[name]
    got = fast.to_markdown(exports_deck, notes=notes, tables=tables)
    assert got.encode("utf-8") == golden(name).encode("utf-8")
    assert ex.reference(exports_deck)["markdown"][ex.key(notes, tables)] == golden(name)


def test_every_golden_opens_with_its_wording_marker():
    files = sorted(GOLDENS.glob("*.md"))
    assert len(files) == len(GOLDEN_FLAGS)
    for path in files:
        first = path.read_bytes().decode("utf-8").split("\n", 1)[0]
        assert first.startswith("<!-- TODO(docs) ") and first.endswith(" -->")


def test_the_goldens_cover_what_the_markdown_must_decide():
    full = golden("full")
    for needle, why in (
        ("## Slide 1 — Spaced title with break", "title with collapsed white space"),
        ("## Slide 3\n", "an empty title has no suffix"),
        ("## Slide 5\n", "no title shape"),
        ("## Slide 2 — Centered title\n\nsub", "a centered title is not repeated"),
        ("## Slide 4 — Same\n\n- Same\n", "a body paragraph equal to the title stays"),
        ("deep\n\nshallow\n\nafter groups", "nested groups depth first"),
        (
            "a\\*b\\_c\\[d\\]e\\`f\\|g\\\\h \\~ &amp; &lt; &gt; ok<br>after break7",
            "escapes",
        ),
        ("\\# not a heading", "block marker"),
        ("12\\. not numbered", "ordered list marker"),
        ("&#32;leading space", "indent"),
        ("soft<br>break<br>and<br>carriage", "line feed, CRLF and CR"),
        (
            "| head \\| one | two |  |\n| --- | --- | --- |\n",
            "pipe table, header, blank cell",
        ),
        ("| merged |  | first<br>second |", "merge origin and a blank spanned cell"),
        ("r0c0 \\| r0c1 \\| r0c2<br>\nr1c0 \\| r1c1", "a ragged table as text rows"),
        ("### Notes\n\nspeaker \\*notes\\*\n\nsecond line", "notes text"),
        (
            "## Slide 3\n\nbelow an empty title\n\n### Notes\n\n## Slide 4",
            "an empty notes frame",
        ),
    ):
        assert needle in full, why
    assert "### Notes" not in golden("no-notes")
    assert "### Notes" not in golden("bare")
    assert "| --- |" not in golden("no-tables")
    assert "| --- |" not in golden("bare")
    assert "r0c0" not in golden("no-tables")
    assert golden("no-notes").endswith("## Slide 13\n")
    assert "## Slide 12\n\n## Slide 13\n" in golden("full")


def test_notes_and_tables_toggle_separately(exports_deck):
    base = fast.to_markdown(exports_deck, notes=False, tables=False)
    notes = fast.to_markdown(exports_deck, notes=True, tables=False)
    tables = fast.to_markdown(exports_deck, notes=False, tables=True)
    both = fast.to_markdown(exports_deck)
    assert len({base, notes, tables, both}) == 4
    assert both == fast.to_markdown(exports_deck, notes=True, tables=True)
    assert "### Notes" in notes and "### Notes" not in tables
    assert "| --- |" in tables and "| --- |" not in notes


def test_a_deck_without_slides_is_the_empty_string(exports_deck):
    def empty(data: bytes) -> bytes:
        start = data.index(b"<p:sldIdLst>")
        end = data.index(b"</p:sldIdLst>") + len(b"</p:sldIdLst>")
        return data[:start] + b"<p:sldIdLst/>" + data[end:]

    assert (
        fast.to_markdown(support.rewrite(exports_deck, {"ppt/presentation.xml": empty}))
        == ""
    )


def test_a_deck_with_slides_ends_in_one_line_feed(exports_deck):
    text = fast.to_markdown(exports_deck)
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert "\r" not in text


def test_user_text_cannot_make_html_or_a_table_row(exports_deck):
    text = fast.to_markdown(exports_deck)
    body = [line for line in text.split("\n") if not line.startswith("|")]
    assert all("<" not in line.replace("<br>", "") for line in body)
    assert "&lt;" in text and "&gt;" in text and "&amp;" in text


def test_the_reference_sees_the_package_unchanged(exports_deck):
    result = ex.reference(exports_deck)
    assert (result["changed_parts"], result["renamed_parts"]) == ([], [])


@pytest.mark.parametrize(
    "plant",
    [
        lambda got: got.replace("\\|", "|", 1),
        lambda got: got.replace("<br>", "\n", 1),
        lambda got: got.replace("&amp;", "&", 1),
        lambda got: got.replace("## Slide 1 — ", "## Slide 1 - ", 1),
        lambda got: got.replace("| --- | --- | --- |", "|---|---|---|", 1),
        lambda got: got.rstrip("\n"),
        lambda got: got + "\n",
        lambda got: got.replace("### Notes\n\n", "### Notes\n", 1),
        lambda got: got.replace("\\# ", "# ", 1),
        lambda got: got.replace("&#32;", " ", 1),
    ],
    ids=[
        "pipe",
        "break",
        "ampersand",
        "dash",
        "delimiter",
        "final line feed",
        "extra line feed",
        "blank line",
        "block marker",
        "indent",
    ],
)
def test_a_planted_difference_fails_the_comparison(exports_deck, plant):
    with pytest.raises(AssertionError):
        compare(exports_deck, True, True, plant=plant)


def test_the_goldens_are_utf8_without_a_byte_order_mark():
    for path in pathlib.Path(GOLDENS).glob("*.md"):
        assert not path.read_bytes().startswith(b"\xef\xbb\xbf")
