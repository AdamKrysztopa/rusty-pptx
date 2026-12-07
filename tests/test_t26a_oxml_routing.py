"""No hand-written member of a `pptx.oxml.chart` class answers "written by hand upstream and is
ported by T26" through an element: each of the 77 ledger members is read, and called without
arguments when it is a method, on an element of a class that has it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import rusty_pptx
from rusty_pptx.exc import InvalidXmlError
from rusty_pptx.oxml import parse_xml
from rusty_pptx.oxml.ns import nsdecls

ROOT = Path(__file__).resolve().parent.parent
ROWS = json.loads((ROOT / "contracts/oxml.json").read_text("utf-8"))["rows"]
HAND = [
    r for r in ROWS if r["kind"] == "hand" and r["id"].startswith("pptx.oxml.chart.")
]
ELEMENTS = {r["id"]: r for r in ROWS if r["kind"] == "element"}

# Minimal valid arguments for the 8 chart hand methods that require parameters, so argument
# binding never short-circuits before member dispatch.
CALL_ARGS: dict[str, tuple[object, ...]] = {
    "pptx.oxml.chart.chart.CT_Chart.new_chart": ("rId1",),
    "pptx.oxml.chart.datalabel.CT_DLbls._insert_dLbl_in_sequence": (0,),
    "pptx.oxml.chart.datalabel.CT_DLbls.get_dLbl_for_point": (0,),
    "pptx.oxml.chart.datalabel.CT_DLbls.get_or_add_dLbl_for_point": (0,),
    "pptx.oxml.chart.series.CT_NumDataSource.pt_v": (0,),
    "pptx.oxml.chart.series.CT_SeriesComposite.get_dLbl": (0,),
    "pptx.oxml.chart.series.CT_SeriesComposite.get_or_add_dLbl": (0,),
    "pptx.oxml.chart.series.CT_SeriesComposite.get_or_add_dPt_for_point": (0,),
}

# Exact upstream exceptions on an empty root tag (probed on python-pptx 1.0.2).
EXPECTED_EMPTY_ERRORS: dict[str, tuple[type[Exception], str]] = {
    "pptx.oxml.chart.axis.BaseAxisElement.orientation": (
        InvalidXmlError,
        "required ``<c:scaling>`` child element not present",
    ),
    "pptx.oxml.chart.chart.CT_ChartSpace.catAx_lst": (
        InvalidXmlError,
        "required ``<c:chart>`` child element not present",
    ),
    "pptx.oxml.chart.chart.CT_ChartSpace.get_or_add_title": (
        InvalidXmlError,
        "required ``<c:chart>`` child element not present",
    ),
    "pptx.oxml.chart.chart.CT_ChartSpace.plotArea": (
        InvalidXmlError,
        "required ``<c:chart>`` child element not present",
    ),
    "pptx.oxml.chart.chart.CT_ChartSpace.valAx_lst": (
        InvalidXmlError,
        "required ``<c:chart>`` child element not present",
    ),
    "pptx.oxml.chart.chart.CT_PlotArea.last_ser": (
        IndexError,
        "tuple index out of range",
    ),
    "pptx.oxml.chart.datalabel.CT_DLbl.idx_val": (
        InvalidXmlError,
        "required ``<c:idx>`` child element not present",
    ),
    "pptx.oxml.chart.series.CT_StrVal_NumVal_Composite.value": (
        InvalidXmlError,
        "required ``<c:v>`` child element not present",
    ),
}


def tag_for(class_id):
    for row in ELEMENTS.values():
        if class_id in row["mro"] and row.get("tags"):
            return row["tags"][0]
    raise LookupError(class_id)


def test_the_ledger_holds_77_chart_hand_members():
    assert len(HAND) == 77
    assert rusty_pptx.__name__ == "rusty_pptx"


METHODS = ("method", "classmethod", "staticmethod")


def observe(value):
    """What a result shows of itself: simple values as they are, elements by tag and
    serialization, collections item by item, anything else by its class name."""
    if isinstance(value, (bool, int, float, str, bytes, type(None))):
        return value
    if isinstance(value, (list, tuple)):
        return [observe(v) for v in value]
    if hasattr(value, "tag") and hasattr(value, "xml"):
        return ("element", value.tag, str(value.xml))
    return ("object", type(value).__name__)


def outcome(element, member, kind, args):
    """The member read, called when a method (it must be callable), and what came of it."""
    try:
        value = getattr(element, member)
        if kind in METHODS:
            assert callable(value), f"{member} is not callable: {value!r}"
            value = value(*args)
        return ("value", observe(value))
    except AssertionError:
        raise
    except Exception as exc:  # noqa: BLE001
        return ("raised", type(exc).__name__, str(exc))


def test_a_noncallable_method_member_is_refused():
    class Planted:
        _new_title = None

    with pytest.raises(AssertionError, match="not callable"):
        outcome(Planted(), "_new_title", "method", ())


@pytest.mark.parametrize(
    "row", HAND, ids=[r["id"].removeprefix("pptx.oxml.chart.") for r in HAND]
)
def test_member_is_routed(row):
    """The member answers as python-pptx's does on the same empty element: the same value, or
    the same exception, and the 8 empty-element errors probed on python-pptx 1.0.2."""
    import pptx.oxml
    import pptx.oxml.ns

    class_id, _, member = row["id"].rpartition(".")
    tag = tag_for(class_id)
    prefix = tag.split(":")[0]
    xml = f"<{tag} {nsdecls(prefix)}/>"
    args = CALL_ARGS.get(row["id"], ())
    ours = outcome(parse_xml(xml), member, row["member_kind"], args)
    theirs = outcome(
        pptx.oxml.parse_xml(f"<{tag} {pptx.oxml.ns.nsdecls(prefix)}/>"),
        member,
        row["member_kind"],
        args,
    )
    assert ours == theirs
    expected = EXPECTED_EMPTY_ERRORS.get(row["id"])
    if expected is not None:
        assert ours == ("raised", expected[0].__name__, expected[1])
    else:
        assert ours[0] == "value"
