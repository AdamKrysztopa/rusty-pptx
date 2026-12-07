"""scripts/gen_oxml.py: the committed schema is current, and unknown declarations fail."""

import copy
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import gen_oxml

LEDGER = json.loads((REPO / "contracts" / "oxml.json").read_text("utf-8"))


def test_committed_schema_is_current():
    assert gen_oxml.main(["--check"]) == 0


def mutated(fn):
    data = copy.deepcopy(LEDGER)
    fn(data["rows"])
    return data


def first(rows, kind, **match):
    return next(
        r
        for r in rows
        if r["kind"] == kind and all(r.get(k) == v for k, v in match.items())
    )


@pytest.mark.parametrize(
    "change, message",
    [
        (
            lambda rows: first(rows, "child").update(
                declared_by="ZeroOrTwo", cardinality="ZeroOrTwo"
            ),
            "unrecognised child declaration",
        ),
        (
            lambda rows: first(rows, "attribute").update(declared_by="MaybeAttribute"),
            "unrecognised attribute declaration",
        ),
        (
            lambda rows: first(rows, "attribute").update(
                simple_type="pptx.oxml.simpletypes.ST_Nope"
            ),
            "ST_Nope",
        ),
        (
            lambda rows: first(rows, "attribute").update(
                simple_type="pptx.oxml.simpletypes.XsdNope"
            ),
            "unrecognised simple type",
        ),
        (
            lambda rows: first(
                rows, "attribute", declared_by="OptionalAttribute"
            ).update(default={"complex": 1}),
            "unrecognised default",
        ),
        (
            lambda rows: (
                first(rows, "child").setdefault("generated", []).append("frobnicate_x")
            ),
            "unrecognised generated members",
        ),
        (
            lambda rows: rows.append(
                {"kind": "widget", "id": "pptx.oxml.action.CT_Hyperlink.w"}
            ),
            "unrecognised row kind",
        ),
        (
            lambda rows: rows.append(
                {"kind": "child", "id": "pptx.oxml.nope.CT_Nope.x"}
            ),
            "unknown element class",
        ),
    ],
)
def test_unrecognised_declaration_fails_generation(change, message):
    with pytest.raises(gen_oxml.GenError, match=message):
        gen_oxml.generate(mutated(change))
