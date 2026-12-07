"""The signatures of the hand-written XML callables of pptx.oxml.text, against the frozen rows."""

from __future__ import annotations

import inspect
import json
import pathlib

import pytest
from rusty_pptx.oxml import text as oxml_text

ROWS = json.loads(
    (
        pathlib.Path(__file__).resolve().parent.parent / "contracts" / "oxml.json"
    ).read_text("utf-8")
)["rows"]
CALLABLES = [
    row
    for row in ROWS
    if row["id"].startswith("pptx.oxml.text.")
    and row["kind"] == "hand"
    and row["member_kind"] in ("classmethod", "staticmethod")
]


def declared(row):
    cls_name, _, member = row["id"].removeprefix("pptx.oxml.text.").partition(".")
    return getattr(getattr(oxml_text, cls_name), member), row


def wanted(row):
    params = [p["name"] for p in row["signature"]["params"]]
    return params[1:] if row["member_kind"] == "classmethod" else params


@pytest.mark.parametrize("row", CALLABLES, ids=lambda r: r["id"])
def test_oxml_text_callable_signatures(row):
    function, _ = declared(row)
    assert list(inspect.signature(function).parameters) == wanted(row)


def test_every_hand_callable_of_the_module_was_checked():
    assert len(CALLABLES) == 8


def test_element_text_answers_the_hand_member_of_every_ported_class():
    """`Element.text` is lxml's text except where the ledger lists a hand-written `text` and the
    class has it ported: a run, a break, a field and a paragraph answer their own."""
    from rusty_pptx.oxml import parse_xml

    ns = (
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        ' xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    )
    cases = {
        "a:r": (f"<a:r {ns}>raw<a:t>x</a:t></a:r>", "x"),
        "a:br": (f"<a:br {ns}>raw</a:br>", "\x0b"),
        "a:fld": (f"<a:fld {ns}>raw<a:t>7</a:t></a:fld>", "7"),
        "a:p": (f"<a:p {ns}>raw<a:r><a:t>y</a:t></a:r></a:p>", "y"),
    }
    for tag, (xml, expected) in cases.items():
        assert parse_xml(xml).text == expected, tag
    owners = {
        row["id"].rsplit(".", 2)[-2]
        for row in ROWS
        if row["kind"] == "hand" and row["id"].endswith(".text")
    }
    assert {
        "CT_RegularTextRun",
        "CT_TextField",
        "CT_TextLineBreak",
        "CT_TextParagraph",
    } <= owners
