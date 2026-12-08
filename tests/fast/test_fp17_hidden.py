"""`Slide.hidden`, `Shape.hidden`, the alternative text and `include_hidden`, on the deck of
`make_hidden_deck.py` and on two real decks. Expected values come from the XML."""

from __future__ import annotations

import io
import json
import re
import zipfile

import msgspec
import pytest
from lxml import etree
from rusty_pptx import _native, fast
from rusty_pptx.fast import msgspec as mirror_msgspec
from rusty_pptx.fast import pydantic as mirror_pydantic

from tests import child_watch
from tests.fast import search_reference as ref
from tests.fast import support
from tests.fast.tree import to_tree

VENDORED = support.CORPUS / "vendored"
REAL = [VENDORED / "60810.pptx", VENDORED / "hidden_group_shape.pptx"]
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"

SLIDES_HIDDEN = (False, True, True, False, False, False, False)

PLAIN = (False, None, None)
SHAPES = {
    "plain": PLAIN,
    "one": (True, None, None),
    "true": (True, None, None),
    "zero": PLAIN,
    "false": PLAIN,
    "garbage": PLAIN,
    "picture": (True, "a picture", "its title"),
    "table": (True, None, None),
    "connector": (True, "a line", None),
    "hidden group": (True, "a group", "grouped"),
    "unflagged child": PLAIN,
    "inner group": PLAIN,
    "grandchild": PLAIN,
    "shown group": PLAIN,
    "hidden child": (True, None, None),
    "shown child": PLAIN,
    "empty alt": (False, "", ""),
    "blank alt": (False, "   ", "\t"),
    "lines alt": (False, "one\ntwo", "a\r\nb"),
    "shown table": (False, "table alt", None),
}


@pytest.fixture(scope="module")
def deck_path(tmp_path_factory):
    out = tmp_path_factory.mktemp("hidden") / "hidden.pptx"
    script = support.REPO / "tests" / "fast" / "make_hidden_deck.py"
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), str(out)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return out


def walk(shapes):
    for shape in shapes:
        yield shape
        yield from walk(shape.shapes)


def facts(shape):
    return (shape.hidden, shape.alt_text, shape.alt_title)


def test_a_slide_reports_its_show_attribute(deck_path):
    assert tuple(s.hidden for s in fast.parse(deck_path).slides) == SLIDES_HIDDEN
    assert tuple(t.hidden for t in fast.extract_text(deck_path)) == SLIDES_HIDDEN


def test_a_shape_reports_its_own_flag_and_alternative_text(deck_path):
    shapes = {s.name: facts(s) for s in walk(fast.parse(deck_path).slides[0].shapes)}
    assert {name: shapes[name] for name in SHAPES} == SHAPES


def test_the_deck_agrees_with_the_oracle_tree(deck_path):
    support.differential(deck_path)


def test_a_bad_boolean_counts_as_shown_and_is_reported(deck_path):
    found = [(d.code, d.slide_index, d.path) for d in fast.parse(deck_path).diagnostics]
    assert found == [("bad-enum", 0, (6,)), ("bad-enum", 5, None)]
    with pytest.raises(fast.ParseError):
        fast.parse(deck_path, strict=True)


def test_both_readers_agree(deck_path):
    lean = to_tree(fast.parse(deck_path))
    package = to_tree(_native._fast_parse_via_package(deck_path, strict=False))
    assert support.first_difference(lean, package) is None
    assert lean["slides"][1]["hidden"] is True


def test_every_json_writer_carries_the_new_keys_last(deck_path):
    deck = fast.parse(deck_path)
    for blob in (deck.to_json(), fast.to_json(deck_path)):
        slide = json.loads(blob)["slides"][0]
        assert list(slide)[-1] == "hidden"
        assert list(slide["shapes"][0])[-3:] == ["hidden", "alt_text", "alt_title"]
    untagged = _native._fast_parse_json(deck_path)
    for made in (
        msgspec.json.decode(untagged, type=mirror_msgspec.Deck),
        mirror_pydantic.Deck.model_validate_json(untagged),
    ):
        assert tuple(s.hidden for s in made.slides) == SLIDES_HIDDEN
        shapes = {s.name: facts(s) for s in made.slides[0].shapes}
        assert shapes["picture"] == SHAPES["picture"]


def words(text):
    return set(re.findall(r"(?:OPEN|SECRET)[^\n|\t<]*", text))


def test_extract_text_drops_what_is_hidden_and_keeps_the_numbering(deck_path):
    every = fast.extract_text(deck_path, notes=True)
    shown = fast.extract_text(deck_path, notes=True, include_hidden=False)
    assert every == fast.extract_text(deck_path, notes=True, include_hidden=True)
    assert [t.index for t in shown] == [0, 3, 4, 5, 6]
    assert [t.slide_id for t in shown] == [every[i].slide_id for i in (0, 3, 4, 5, 6)]

    def all_words(records):
        return set().union(
            *(
                words("\n".join(filter(None, (t.title, t.text, t.notes))))
                for t in records
            )
        )

    assert any(w.startswith("SECRET") for w in all_words(every))
    assert all_words(shown) == {w for w in all_words(every) if w.startswith("OPEN")}
    assert shown[-1].title is None
    assert every[-1].notes == "SECRET hidden notes" and shown[-1].notes is None
    assert shown[-1].text == "OPEN body under a hidden title"


def test_to_markdown_drops_what_is_hidden_and_keeps_the_numbering(deck_path):
    every = fast.to_markdown(deck_path, notes=True)
    shown = fast.to_markdown(deck_path, notes=True, include_hidden=False)
    assert every == fast.to_markdown(deck_path, notes=True, include_hidden=True)
    assert "SECRET" in every and "SECRET" not in shown
    assert words(shown) == {w for w in words(every) if w.startswith("OPEN")}
    assert re.findall(r"^## Slide \d+.*$", shown, re.MULTILINE) == [
        "## Slide 1 — OPEN title",
        "## Slide 4 — OPEN title show=1",
        "## Slide 5 — OPEN title show=true",
        "## Slide 6 — OPEN title show=garbage",
        "## Slide 7",
    ]


# every `SECRET` of the deck: (slide index, path)
HIDDEN_HITS = [
    *((0, path) for path in [(2, 0), (3, 0), (8, 0, 0, 0), (10, 0, 0)]),
    *((0, path) for path in [(10, 1, 0, 0), (11, 0, 0)]),
    *((i, path) for i in (1, 2) for path in [(0, 0), (1, 0), (-1, 1, 0)]),
    (6, (0, 0)),
    (6, (-1, 1, 0)),
]


def test_search_drops_what_is_hidden_and_keeps_the_paths(deck_path):
    for options, wanted in (
        ({}, HIDDEN_HITS),
        ({"include_hidden": True}, HIDDEN_HITS),
        ({"include_hidden": False}, []),
    ):
        found = fast.search([deck_path], "SECRET", notes=True, **options)
        assert [(h.slide_index, h.path) for h in found] == wanted, options

    def run(**options):
        found = fast.search([deck_path], "OPEN", notes=True, **options)
        found += fast.search([deck_path], "SECRET", notes=True, **options)
        return [ref.as_tuple(h) for h in found]

    every, shown = run(), run(include_hidden=False)
    assert every == run(include_hidden=True)
    assert [h for h in shown if h[-1] == "SECRET"] == []
    assert shown == [h for h in every if h[-1] == "OPEN"]


def test_extract_text_many_takes_the_same_keyword(deck_path):
    sources = [deck_path, deck_path.read_bytes()]
    for options in ({}, {"include_hidden": True}):
        for records in fast.extract_text_many(sources, notes=True, **options):
            assert [r.hidden for r in records] == list(SLIDES_HIDDEN), options
            assert "SECRET one" in records[0].text
            assert records[1].title == "SECRET title show=0"
            assert records[-1].notes == "SECRET hidden notes"
    assert fast.extract_text_many(sources, notes=True, include_hidden=False) == [
        fast.extract_text(deck_path, notes=True, include_hidden=False)
    ] * len(sources)


def xml_facts(path):
    """(hidden slides, hidden shapes per slide) read from the slide parts, in deck order."""
    deck = fast.parse(path)
    slides, shapes = [], []
    with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as archive:
        for slide in deck.slides:
            root = etree.fromstring(archive.read(slide.partname.lstrip("/")))
            slides.append(root.get("show") in ("0", "false"))
            tree = root.find(f"{P}cSld/{P}spTree")
            shapes.append(
                sorted(
                    int(nv.get("id"))
                    for nv in tree.iterfind(f".//*/{P}cNvPr")
                    if nv.get("hidden") in ("1", "true")
                    and not any(
                        a.tag.endswith("}AlternateContent") for a in nv.iterancestors()
                    )
                )
            )
    return slides, shapes


@pytest.mark.parametrize("path", REAL, ids=lambda p: p.name)
def test_a_real_deck_reports_what_its_xml_says(path):
    slides, shapes = xml_facts(path)
    deck = fast.parse(path)
    assert [s.hidden for s in deck.slides] == slides
    assert [
        sorted(s.shape_id for s in walk(slide.shapes) if s.hidden)
        for slide in deck.slides
    ] == shapes
    support.differential(path)
    assert any(slides) or any(shapes), "the deck no longer holds anything hidden"
    shown = fast.extract_text(path, include_hidden=False)
    assert [t.index for t in shown] == [i for i, h in enumerate(slides) if not h]


@pytest.fixture(scope="module")
def padded(tmp_path_factory):
    out = tmp_path_factory.mktemp("padded") / "padded.pptx"
    script = support.REPO / "tests" / "fast" / "make_padded_deck.py"
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), str(out)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return out


def test_booleans_with_white_space_hide_what_they_say(padded):
    deck = fast.parse(padded, strict=True)
    assert [s.hidden for s in deck.slides] == [False, True, False]
    assert deck.slides[0].notes is not None
    texts = fast.extract_text(padded, notes=True, include_hidden=False)
    (many,) = fast.extract_text_many([padded], notes=True, include_hidden=False)
    shown = (
        " ".join(f"{t.title} {t.text} {t.notes}" for t in texts),
        " ".join(f"{t.title} {t.text} {t.notes}" for t in many),
        fast.to_markdown(padded, include_hidden=False),
    )
    for text in shown:
        assert "SECRET" not in text and "OPEN padded false" in text, text
    assert fast.search([padded], "SECRET", include_hidden=False) == []
    assert len(fast.search([padded], "SECRET")) == 5
    (chart,) = fast.chart_data(padded)
    labels = [f.source_linked for f in chart.number_formats if f.source == "dLbls"]
    assert labels == [False]
