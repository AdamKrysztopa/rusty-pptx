"""`fast.extract_text` against the python-pptx reference, flag by flag."""

from __future__ import annotations

import pytest
from rusty_pptx import fast

from tests.fast import export_support as ex
from tests.fast import support

INPUTS = support.inputs()


def compare(path, notes, tables, plant=None):
    expected = ex.reference(path)["records"][ex.key(notes, tables)]
    got = ex.candidate_records(path, notes, tables)
    if plant is not None:
        plant(got)
    found = support.first_difference(got, expected, "records")
    assert found is None, found


@pytest.mark.parametrize("path", INPUTS, ids=ex.corpus_ids(INPUTS))
def test_records_equal_the_reference_for_every_flag_combination(path):
    for notes, tables in ex.FLAGS:
        compare(path, notes, tables)


def test_generated_decks_equal_the_reference(generated, exports_deck, reordered_deck):
    for path in (generated, exports_deck, reordered_deck):
        for notes, tables in ex.FLAGS:
            compare(path, notes, tables)


@pytest.mark.parametrize("path", INPUTS, ids=ex.corpus_ids(INPUTS))
def test_the_reference_walk_leaves_the_package_as_it_found_it(path):
    result = ex.reference(path)
    assert result["changed_parts"] == []
    assert result["renamed_parts"] == []


def test_the_reference_walk_leaves_the_generated_decks_alone(
    generated, exports_deck, reordered_deck
):
    for path in (generated, exports_deck, reordered_deck):
        result = ex.reference(path)
        assert (result["changed_parts"], result["renamed_parts"]) == ([], [])


def test_an_unguarded_text_frame_read_is_reported_by_the_snapshot(exports_deck):
    planted = ex.run_reference(exports_deck, "--plant-unguarded")
    assert any(c.startswith("bytes /ppt/slides/") for c in planted["changed_parts"])
    assert ex.reference(exports_deck)["changed_parts"] == []


def test_the_slides_follow_the_slide_list_not_the_part_names(reordered_deck):
    records = fast.extract_text(reordered_deck)
    assert [r.slide_id for r in records][:3] == [257, 256, 258]
    assert [r.index for r in records] == list(range(len(records)))
    deck = fast.parse(reordered_deck)
    assert [s.partname for s in deck.slides][:2] == [
        "/ppt/slides/part-2-x.xml",
        "/ppt/slides/part-1-x.xml",
    ]
    reference = ex.reference(reordered_deck)["records"][ex.key(False, True)]
    assert [r["slide_id"] for r in reference][:3] == [257, 256, 258]
    assert reference[0]["title"] == "Centered title"


def test_a_deck_without_a_slide_list_has_no_records(exports_deck):
    def drop(data: bytes) -> bytes:
        start = data.index(b"<p:sldIdLst>")
        end = data.index(b"</p:sldIdLst>") + len(b"</p:sldIdLst>")
        return data[:start] + data[end:]

    blob = support.rewrite(exports_deck, {"ppt/presentation.xml": drop})
    assert fast.extract_text(blob) == ()
    assert fast.to_markdown(blob) == ""


def test_a_deck_without_slides_has_no_records_and_an_empty_document(exports_deck):
    def empty(data: bytes) -> bytes:
        start = data.index(b"<p:sldIdLst>")
        end = data.index(b"</p:sldIdLst>") + len(b"</p:sldIdLst>")
        return data[:start] + b"<p:sldIdLst/>" + data[end:]

    blob = support.rewrite(exports_deck, {"ppt/presentation.xml": empty})
    assert fast.extract_text(blob) == ()
    assert fast.to_markdown(blob) == ""


def test_the_cases_the_exports_must_decide_are_all_present(
    generated, exports_deck, reordered_deck
):
    seen = set()
    for path in (*INPUTS, generated, exports_deck, reordered_deck):
        for r in ex.reference(path)["records"][ex.key(True, True)]:
            title, text, notes = r["title"], r["text"], r["notes"]
            seen.add(
                "title none"
                if title is None
                else "title empty"
                if title == ""
                else "title text"
            )
            seen.add(
                "notes none"
                if notes is None
                else "notes empty"
                if notes == ""
                else "notes text"
            )
            if text == "":
                seen.add("empty text")
            for mark, label in (
                ("\x0b", "line break"),
                ("\t", "tab"),
                ("\n\n", "empty paragraph"),
                ("\n", "several blocks"),
            ):
                if mark in text:
                    seen.add(label)
            if any(ord(c) > 0x7F for c in text):
                seen.add("non-ascii")
    assert seen == {
        "title none",
        "title empty",
        "title text",
        "notes none",
        "notes empty",
        "notes text",
        "empty text",
        "line break",
        "tab",
        "empty paragraph",
        "several blocks",
        "non-ascii",
    }, seen


def test_notes_and_tables_are_off_or_on_independently(exports_deck):
    plain = ex.candidate_records(exports_deck, False, False)
    with_notes = ex.candidate_records(exports_deck, True, False)
    with_tables = ex.candidate_records(exports_deck, False, True)
    assert all(r["notes"] is None for r in plain + with_tables)
    assert any(r["notes"] for r in with_notes)
    assert [r["text"] for r in plain] == [r["text"] for r in with_notes]
    assert [r["text"] for r in plain] != [r["text"] for r in with_tables]
    assert [r["title"] for r in plain] == [r["title"] for r in with_tables]


def test_the_defaults_are_no_notes_and_tables(exports_deck):
    assert [ex.as_dict(r) for r in fast.extract_text(exports_deck)] == (
        ex.candidate_records(exports_deck, False, True)
    )


def test_a_title_that_is_not_a_top_level_placeholder_is_not_the_title(exports_deck):
    records = fast.extract_text(exports_deck)
    assert records[8].title is None
    assert records[4].title is None
    assert records[1].title == "Centered title"
    assert records[2].title == ""
    assert records[0].title == "  Spaced \t title\x0bwith break  "


def test_a_field_a_break_and_an_empty_paragraph_keep_their_place(exports_deck):
    text = fast.extract_text(exports_deck)[0].text
    assert "ok\x0bafter break7\n\n# not a heading" in text


def test_each_slide_has_a_record_even_without_content(exports_deck):
    records = fast.extract_text(exports_deck)
    assert [r.text for r in records if r.text == ""] != []
    assert len(records) == len(fast.parse(exports_deck).slides)


@pytest.mark.parametrize(
    "plant",
    [
        lambda got: got[0].update(text=got[0]["text"] + " "),
        lambda got: got[0].update(title=None),
        lambda got: got[2].update(title=None),
        lambda got: got[0].update(notes=""),
        lambda got: got[0].update(slide_id=got[0]["slide_id"] + 1),
        lambda got: got[0].update(index=float(got[0]["index"])),
        lambda got: got.pop(),
        lambda got: got[0].update(text=got[0]["text"].replace("\x0b", "\n")),
        lambda got: got[6].update(text=got[6]["text"].replace("\t", " ")),
    ],
    ids=[
        "text",
        "title lost",
        "empty title lost",
        "notes",
        "slide id",
        "index type",
        "slide dropped",
        "break as line feed",
        "tab lost",
    ],
)
def test_a_planted_difference_fails_the_comparison(exports_deck, plant):
    with pytest.raises(AssertionError):
        compare(exports_deck, True, True, plant=plant)
