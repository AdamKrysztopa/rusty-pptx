"""`Deck.sections`, on the decks of `make_section_deck.py` and on two real ones. Expected values
come from the XML."""

from __future__ import annotations

import copy
import io
import json
import pickle
import zipfile

import msgspec
import pytest
from lxml import etree
from rusty_pptx import _native, fast
from rusty_pptx.fast import msgspec as mirror_msgspec
from rusty_pptx.fast import pydantic as mirror_pydantic

from tests import child_watch
from tests.fast import support
from tests.fast.tree import to_tree

REAL = {
    support.CORPUS / "vendored" / "60810.pptx": 1,
    support.CORPUS / "vendored" / "bug65551.pptx": 10,
}
P14 = "{http://schemas.microsoft.com/office/powerpoint/2010/main}"

CLEAN = [
    ("{A}", "Intro", (257, 256)),
    ("{B}", "Empty", ()),
    ("{C}", "No list", ()),
    (None, None, (258,)),
    ("", "", ()),
]
FAULTY = [
    ("{A}", "One", (256, 999, 256)),
    ("{B}", "Two", (257, 256, 999)),
]


@pytest.fixture(scope="module")
def decks(tmp_path_factory):
    out = tmp_path_factory.mktemp("sections")
    script = support.REPO / "tests" / "fast" / "make_section_deck.py"
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), str(out)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    names = ("clean", "faulty", "lexical", "none", "foreign")
    return {name: out / f"{name}.pptx" for name in names}


def triples(sections):
    return [(s.section_id, s.name, s.slide_ids) for s in sections]


def test_sections_keep_their_order_membership_and_empties(decks):
    deck = fast.parse(decks["clean"], strict=True)
    assert triples(deck.sections) == CLEAN
    assert type(deck.sections) is tuple
    assert {type(s) for s in deck.sections} == {fast.Section}
    assert deck.diagnostics == ()


def test_a_signed_or_padded_slide_id_is_read_by_both_sides(decks):
    deck = fast.parse(decks["lexical"], strict=True)
    assert triples(deck.sections) == [("{A}", "Signed", (256, 257, 258))]
    support.differential(decks["lexical"])


@pytest.mark.parametrize("name", ["none", "foreign"])
def test_a_deck_without_the_powerpoint_list_has_no_sections(decks, name):
    deck = fast.parse(decks[name], strict=True)
    assert deck.sections == () and deck.diagnostics == ()


def test_dangling_and_repeated_ids_stay_and_are_reported(decks):
    deck = fast.parse(decks["faulty"])
    assert triples(deck.sections) == FAULTY
    assert [(d.code, d.slide_index, d.path) for d in deck.diagnostics] == [
        (code, None, None)
        for code in (
            "section-dangling-slide",  # 999
            "section-duplicate-slide",  # 256 again, same section
            "section-duplicate-slide",  # 256 in the second section
            "bad-int",  # no id
            "bad-int",  # id="x"
            "section-dangling-slide",  # 999 again
            "section-duplicate-slide",
        )
    ]
    assert {d.partname for d in deck.diagnostics} == {"/ppt/presentation.xml"}
    with pytest.raises(fast.ParseError, match="section-dangling-slide"):
        fast.parse(decks["faulty"], strict=True)


@pytest.mark.parametrize("name", ["clean", "faulty", "none", "foreign"])
def test_the_deck_agrees_with_the_oracle_tree_and_both_readers(decks, name):
    support.differential(decks[name])
    lean = to_tree(fast.parse(decks[name]))
    package = to_tree(_native._fast_parse_via_package(decks[name], strict=False))
    assert support.first_difference(lean, package) is None


def test_every_form_of_the_deck_carries_the_sections(decks):
    deck = fast.parse(decks["clean"])
    for blob in (deck.to_json(), fast.to_json(decks["clean"])):
        tree = json.loads(blob)
        assert list(tree)[-1] == "sections"
        assert tree["sections"][0] == {
            "_": "Section",
            "section_id": "{A}",
            "name": "Intro",
            "slide_ids": [257, 256],
        }
    assert deck.to_dict()["sections"][3] == {
        "_": "Section",
        "section_id": None,
        "name": None,
        "slide_ids": [258],
    }
    untagged = _native._fast_parse_json(decks["clean"])
    for made in (
        msgspec.json.decode(untagged, type=mirror_msgspec.Deck),
        mirror_pydantic.Deck.model_validate_json(untagged),
        mirror_msgspec.from_native(deck),
        mirror_pydantic.from_native(deck),
    ):
        assert triples(made.sections) == CLEAN
    for again in (pickle.loads(pickle.dumps(deck)), copy.deepcopy(deck)):
        assert again.sections == deck.sections
    assert repr(deck.sections[0]) == "<rusty_pptx.fast.Section 'Intro' slides=2>"
    assert hash(deck.sections[0]) == hash(fast.parse(decks["clean"]).sections[0])


def xml_sections(path):
    with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as archive:
        root = etree.fromstring(archive.read("ppt/presentation.xml"))
    return [
        (
            s.get("id"),
            s.get("name"),
            tuple(int(i.get("id")) for i in s.iterfind(f"{P14}sldIdLst/{P14}sldId")),
        )
        for s in root.iter(f"{P14}section")
    ]


@pytest.mark.parametrize("path", REAL, ids=lambda p: p.name)
def test_a_real_deck_reports_what_its_xml_says(path):
    expected = xml_sections(path)
    assert len(expected) == REAL[path]
    deck = fast.parse(path)
    assert triples(deck.sections) == expected
    support.differential(path)
    listed = {i for _, _, members in expected for i in members}
    assert listed <= {s.slide_id for s in deck.slides}
