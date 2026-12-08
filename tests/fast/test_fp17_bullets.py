"""`Paragraph.bullet` on the decks of `make_bullet_deck.py`. Each style source declares its own
marker, so an expected value names the source that has to win."""

from __future__ import annotations

import collections
import copy
import json
import pickle
import sys

import msgspec
import pytest
from rusty_pptx import _native, fast
from rusty_pptx.fast import msgspec as mirror_msgspec
from rusty_pptx.fast import pydantic as mirror_pydantic

from tests import child_watch
from tests.fast import support
from tests.fast.tree import to_tree


@pytest.fixture(scope="module")
def decks(tmp_path_factory):
    out = tmp_path_factory.mktemp("bullets")
    script = support.REPO / "tests" / "fast" / "make_bullet_deck.py"
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), str(out)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    names = (
        "chain",
        "faulty",
        "level",
        "conflict",
        "unused",
        "start",
        "matched",
        "unreadable",
        "repeated",
        "oversized",
    )
    return {name: out / f"{name}.pptx" for name in names}


def short(bullet):
    """The char of a char marker, `autonum:<scheme>:<start>`, `blip`, or None."""
    if bullet is None:
        return None
    if bullet.kind == "char":
        assert (bullet.scheme, bullet.start_at) == (None, None)
        return bullet.char
    assert bullet.char is None
    if bullet.kind == "autonum":
        return f"autonum:{bullet.scheme}:{bullet.start_at}"
    assert (bullet.scheme, bullet.start_at) == (None, None)
    return bullet.kind


def paragraphs(deck):
    """Every paragraph of the deck, in walk order."""

    def of_frame(frame):
        yield from () if frame is None else frame.paragraphs

    def of_shapes(shapes):
        for shape in shapes:
            yield from of_frame(shape.text_frame)
            if shape.table is not None:
                for row in shape.table.rows:
                    for cell in row.cells:
                        yield from of_frame(cell.text_frame)
            yield from of_shapes(shape.shapes)

    for slide in deck.slides:
        yield from of_shapes(slide.shapes)
        if slide.notes is not None:
            yield from of_frame(slide.notes.text_frame)


def bullets_of(slide):
    class One:
        slides = (slide,)

    return {p.text: short(p.bullet) for p in paragraphs(One) if p.text}


def by_shape(slide):
    return [
        [short(p.bullet) for p in shape.text_frame.paragraphs]
        for shape in slide.shapes
        if shape.text_frame is not None
    ]


@pytest.fixture(scope="module")
def chain(decks):
    return fast.parse(decks["chain"], strict=True)


def test_the_paragraphs_own_properties_win_over_every_style(chain):
    found = bullets_of(chain.slides[0])
    assert (found["own"], found["own none"]) == ("P", None)


def test_the_text_bodys_list_style_comes_next(chain):
    found = bullets_of(chain.slides[1])
    assert (found["body style"], found["body none"]) == ("S", None)


def test_a_placeholder_inherits_layout_then_master_then_body_style(chain):
    found = bullets_of(chain.slides[0])
    assert [found[f"level {n}"] for n in range(9)] == [
        "B0",  # txStyles
        "L",  # layout placeholder
        None,  # layout buNone, over the master's M2
        "M",  # master placeholder
        None,  # master buNone
        "B5",
        "B6",
        "B7",
        "B8",
    ]
    assert found["title"] == "T0"


def test_titles_subtitles_and_a_second_column(chain):
    assert by_shape(chain.slides[2]) == [["T0"], ["B0", None]]
    found = bullets_of(chain.slides[4])
    assert (found["second column 0"], found["second column 3"]) == ("B0", "M")


def test_date_footer_and_number_take_the_other_style_and_orphans_their_own_type(
    chain,
):
    assert by_shape(chain.slides[3])[:8] == [
        ["O0", "MD"],  # dt: the layout and master placeholders match
        ["O0"],  # ftr
        ["O0"],  # sldNum
        ["B0", "B3"],  # orphan obj: the master placeholder's M is not consulted
        ["T0"],  # orphan title
        ["O0", "O1"],  # orphan dt: not the master dt placeholder's MD
        ["O0"],  # orphan hdr
        ["B0"],  # orphan subTitle
    ]


def test_the_matched_placeholder_picks_the_master_sources(decks):
    (slide,) = fast.parse(decks["matched"], strict=True).slides
    assert by_shape(slide) == [
        ["T0"],  # a slide `obj` on a layout centred title: the title style
        ["M", "B1"],  # on a layout picture: the master body placeholder still
    ]
    support.differential(decks["matched"])


@pytest.mark.parametrize("strict", [False, True])
def test_an_unreadable_master_costs_the_inherited_bullets_only(decks, strict):
    deck = fast.parse(decks["unreadable"], strict=strict)
    assert [p.bullet for p in paragraphs(deck)] == [None, None]
    assert [d.code for d in deck.diagnostics] == ["style-unreadable"]
    assert "slideMaster1.xml" in deck.diagnostics[0].message
    (text,) = fast.extract_text(decks["unreadable"])
    assert "heading" in text.text and "item" in text.text
    assert len(fast.search([decks["unreadable"]], "item")) == 1


def test_a_long_marker_is_one_object_and_the_json_keeps_its_shape(decks):
    path = decks["repeated"]
    assert path.stat().st_size < 40_000
    deck = fast.parse(path)
    bullets = [p.bullet for p in paragraphs(deck)]
    assert len(bullets) == 121
    assert len({id(b) for b in bullets}) == 1
    assert len({id(b.char) for b in bullets}) == 1
    assert len(fast.to_json(path)) > 121 * 50_000


OVER_BUDGET = """
import sys
from rusty_pptx import _native, fast

call, big, small = sys.argv[1:]
try:
    if call == "to_json":
        fast.to_json(big)
    elif call == "parse_json":
        _native._fast_parse_json(big)
    elif call == "many":
        fast.to_json_many([big])
    else:
        first, second = fast.to_json_many([big, small], on_error="return")
        print(type(first).__name__, type(second).__name__)
except fast.ParseError as error:
    print(f"ParseError: {error}")
print(len(fast.parse(big).slides))
"""

REFUSED = "ParseError: the JSON output is over 536870912 bytes"


# One export per process: macOS keeps about 530 MB of each refused one after it is freed.
@pytest.mark.parametrize(
    "call, said",
    [
        ("to_json", REFUSED),
        ("parse_json", REFUSED),
        ("many", REFUSED),
        ("many_return", "ParseError bytes"),
    ],
)
def test_json_over_the_output_budget_is_a_parse_error(decks, call, said):
    argv = [sys.executable, "-c", OVER_BUDGET, call]
    verdict = child_watch.run(argv + [decks["oversized"], decks["repeated"]], 120)
    assert verdict.kind == "ok", (verdict.kind, verdict.why, verdict.stderr[-2000:])
    assert verdict.stdout.splitlines() == [said, "1"]


def test_other_shapes_take_the_presentation_default(chain):
    found = bullets_of(chain.slides[3])
    assert {k: found[k] for k in ("box 0", "box 4", "auto", "grouped")} == {
        "box 0": "D0",
        "box 4": "D4",
        "auto": "D0",
        "grouped": "D0",
    }
    assert (found["styled"], found["off"]) == ("S", None)


def test_table_cells_and_notes_stop_at_their_own_list_style(chain):
    found = bullets_of(chain.slides[3])
    assert {k: v for k, v in found.items() if k.startswith(("cell", "notes"))} == {
        "cell plain": None,
        "cell own": "P",
        "cell styled": "C",
        "notes plain": None,
        "notes styled": "N",
        "notes own": "P",
    }


def test_numbers_pictures_and_characters_are_as_written(chain):
    found = bullets_of(chain.slides[1])
    assert found["from three"] == "autonum:arabicPeriod:3"
    assert found["no start"] == "autonum:alphaLcParenR:None"
    assert found["picture"] == "blip"
    assert (found["no char"], found["empty char"]) == (None, "")
    assert found["private use"] == "\uf0b7"
    no_char = next(p for p in paragraphs(chain) if p.text == "no char")
    assert no_char.bullet is not None and no_char.bullet.kind == "char"


def test_bad_levels_and_conflicts_are_reported_and_the_first_declaration_wins(decks):
    deck = fast.parse(decks["faulty"])
    assert [(p.text, p.level, short(p.bullet)) for p in paragraphs(deck)] == [
        ("marker first", 0, "P"),
        ("none first", 0, None),
        ("too deep", 9, "D8"),
        ("negative", -1, "D0"),
        ("not a number", 0, "D0"),
        ("bad start", 0, "autonum:arabicPeriod:None"),
        ("styled", 1, "S"),
        ("past the integers", 0, "D8"),
        ("below the integers", 0, "D0"),
    ]
    assert [(d.code, d.slide_index, d.path) for d in deck.diagnostics] == [
        ("bullet-conflict", 0, (0,)),  # the list style, read with the frame
        ("bullet-conflict", 0, (0, 0)),
        ("bullet-conflict", 0, (0, 1)),
        ("bad-level", 0, (0, 2)),
        ("bad-level", 0, (0, 3)),
        ("bad-int", 0, (0, 4)),
        ("bad-int", 0, (0, 5)),
        ("bad-int", 0, (0, 7)),
        ("bad-int", 0, (0, 8)),
    ]
    # a level that is no integer raised before bullets were read, and still does
    with pytest.raises(fast.ParseError, match="bad-int: lvl"):
        fast.parse(decks["faulty"], strict=True)


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("level", "bad-level"),
        ("conflict", "bullet-conflict"),
        ("unused", "bullet-conflict"),
        ("start", "bad-int"),
    ],
)
def test_strict_records_a_bullet_fault_and_does_not_raise(decks, name, code):
    deck = fast.parse(decks[name], strict=True)
    assert [d.code for d in deck.diagnostics] == [code]
    assert deck.diagnostics == fast.parse(decks[name]).diagnostics


def test_effective_does_not_change_a_bullet(decks, chain):
    effective = fast.parse(decks["chain"], effective=True)
    assert [p.bullet for p in paragraphs(effective)] == [
        p.bullet for p in paragraphs(chain)
    ]


def test_equal_bullets_are_one_object(chain):
    found = [p.bullet for p in paragraphs(chain) if p.bullet is not None]
    assert len({id(b) for b in found}) == len(set(found)) < len(found)


def test_both_readers_agree_with_the_oracle_tree(decks):
    support.differential(decks["chain"])
    for name in ("chain", "faulty"):
        lean = fast.parse(decks[name])
        package = _native._fast_parse_via_package(decks[name], strict=False)
        assert support.first_difference(to_tree(lean), to_tree(package)) is None
        assert lean.diagnostics == package.diagnostics


def test_every_form_of_the_deck_carries_the_bullets(decks, chain):
    wanted = [short(p.bullet) for p in paragraphs(chain)]
    for blob in (chain.to_json(), fast.to_json(decks["chain"])):
        frame = json.loads(blob)["slides"][0]["shapes"][0]["text_frame"]
        first = frame["paragraphs"][0]
        assert list(first)[-1] == "bullet"
        assert first["bullet"] == {
            "_": "Bullet",
            "kind": "char",
            "char": "T0",
            "scheme": None,
            "start_at": None,
        }
    untagged = _native._fast_parse_json(decks["chain"])
    for made in (
        msgspec.json.decode(untagged, type=mirror_msgspec.Deck),
        mirror_pydantic.Deck.model_validate_json(untagged),
        mirror_msgspec.from_native(chain),
        mirror_pydantic.from_native(chain),
    ):
        assert [short(p.bullet) for p in paragraphs(made)] == wanted
    for again in (pickle.loads(pickle.dumps(chain)), copy.deepcopy(chain)):
        assert [p.bullet for p in paragraphs(again)] == [
            p.bullet for p in paragraphs(chain)
        ]


def test_a_bullet_is_a_value(chain):
    bullet = next(paragraphs(chain)).bullet
    assert type(bullet) is fast.Bullet
    assert repr(bullet) == "<rusty_pptx.fast.Bullet char 'T0'>"
    assert hash(bullet) == hash(pickle.loads(pickle.dumps(bullet)))
    assert bullet == pickle.loads(pickle.dumps(bullet))
    numbered = next(p for p in paragraphs(chain) if p.text == "from three").bullet
    assert repr(numbered) == "<rusty_pptx.fast.Bullet autonum 'arabicPeriod'>"
    assert bullet != numbered


VENDORED = support.CORPUS / "vendored"
CORPUS = [*support.inputs(), *sorted(VENDORED.glob("*.pptx"))]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("ph-inherit-props.pptx", {"Title Text": None, "Body Text": "\u2022"}),
        ("test.pptx", {"Subtitle Text": None}),
    ],
)
def test_the_bullets_powerpoint_shows(name, expected):
    deck = fast.parse(support.CORPUS / "upstream" / name)
    found = bullets_of(deck.slides[0])
    assert {text: found[text] for text in expected} == expected


@pytest.mark.parametrize(
    ("name", "kinds"),
    [
        ("layouts.pptx", {"char": 39, None: 23}),
        ("tdf173712-liststyle.pptx", {"autonum": 20, None: 6}),
        ("NumberedList-12ab-ab-34.pptx", {"autonum": 9, None: 2}),
        ("60810.pptx", {"char": 189, "autonum": 21, None: 112}),
    ],
)
def test_a_real_deck_agrees_with_the_reference(name, kinds):
    support.differential(VENDORED / name)
    deck = fast.parse(VENDORED / name)
    found = (None if p.bullet is None else p.bullet.kind for p in paragraphs(deck))
    assert collections.Counter(found) == kinds


def test_a_real_decks_levels_take_the_masters_markers():
    deck = fast.parse(VENDORED / "layouts.pptx")
    body = deck.slides[1].shapes[1].text_frame.paragraphs
    assert [short(p.bullet) for p in body[:6]] == list(
        "\u2022\u2013\u2022\u2013\u00bb\u2022"
    )


def bullets_in(tree):
    return [n["bullet"] for n in support.walk(tree) if n.get("_") == "Paragraph"]


def test_every_paragraph_of_the_corpus_has_the_references_bullet():
    assert len(list(VENDORED.glob("*.pptx"))) >= 6
    seen = collections.Counter()
    for path in CORPUS:
        expected = bullets_in(support.oracle(path)["tree"])
        found = bullets_in(support.candidate_tree(fast.parse(path)))
        assert found == expected, path.name
        seen.update(None if b is None else b["kind"] for b in expected)
    assert seen["char"] > 1000 and seen["autonum"] > 40 and seen[None] > 1000, seen
