"""Hand-written members of pptx.oxml.chart against python-pptx's element classes (T26c).

Each case builds the same tree on python-pptx elements and, through `_native._oxml_script`, on
native elements, runs one member, and compares serialized XML, returned element identity, values as
(type repr, repr) and `"ErrorClass: message"` exactly like test_oxml_generated.py. The inputs are
the probes of plan T26c section 2 and seeded random trees. A member with no Python entry in T26c is
listed in DEFERRED_TO_T26A (read from the file the Rust goldens share); the test asserts those answer
NotImplementedError natively and that no other chart hand member does.
"""

from __future__ import annotations

import json
import random

import pptx.oxml  # noqa: F401 - registers the element classes
import pytest
from lxml import etree
from pptx.oxml import parse_xml
from pptx.oxml.ns import _nsmap, nsdecls
from test_oxml_generated import CLASSES, LEDGER, Script
from xmlsupport import REPO, native

_native = native()
NS = nsdecls("c", "a", "r")
DEFERRED_FILE = REPO / "crates/rusty-pptx-core/tests/fixtures/chart_oxml/deferred.json"
_deferred = json.loads(DEFERRED_FILE.read_text("utf-8"))
DEFERRED_TO_T26A: dict[str, str] = _deferred["members"]
TRUTHINESS: dict[str, str] = _deferred["truthiness"]
CHART_HAND = [r for r in LEDGER if r["kind"] == "hand" and r["owner"] == "T26"]
PREFIX = {uri: p for p, uri in _nsmap.items()}
NOARG = object()


def prefixed(clark: str) -> str:
    uri, local = clark[1:].split("}")
    return f"{PREFIX[uri]}:{local}"


class ChartScript(Script):
    def ret(self, v):
        """A tuple of elements (what sers and xCharts return) is the native list of nodes."""
        if isinstance(v, tuple) and all(isinstance(x, etree._Element) for x in v):
            return ("nodes", [self.handle(x) for x in v])
        return super().ret(v)

    def settext(self, h, text):
        return self._do(
            ["settext", h, text], lambda: setattr(self.handles[h], "text", text)
        )

    def callv(self, h, cls, member, arg):
        """A method with one argument; natively the call op with a value argument."""
        el = self.handles[h]
        return self._do(
            ["call", h, cls, member, ("value", arg)],
            lambda: self.ret(getattr(el, member)(arg)),
        )

    def read(self, h, cls, member):
        """getattr on python-pptx, the call op (which may mutate) natively."""
        el = self.handles[h]
        return self._do(
            ["call", h, cls, member, None], lambda: self.ret(getattr(el, member))
        )

    def build(self, el):
        h = self.new(prefixed(el.tag))
        for k, v in el.attrib.items():
            self.setraw(h, k, v)
        if el.text:
            self.settext(h, el.text)
        for child in el:
            if isinstance(child.tag, str):
                self.append(h, self.build(child))
        return h


def P(xml: str):
    return parse_xml(xml.replace("NS", NS, 1))


def descend(el, path):
    for i in path:
        el = el[i]
    return el


def run(xml, cls, member, kind, arg=NOARG, path=()):
    """One case: (bad differences, native outcome of the member's op)."""
    s = ChartScript()
    tree = P(xml)
    root = s.build(tree)
    # handles of the built elements follow preorder; map path -> handle by walking the python tree
    target = s.handles.index(descend(s.handles[root], path)) if path else root
    if kind == "get":
        s.read(target, cls, member)
    elif kind == "set":
        s.call(target, cls, member, ("value", arg))
    elif kind == "call":
        if arg is NOARG:
            s.call(target, cls, member, None)
        else:
            s.callv(target, cls, member, arg)
    s.xml(root)
    bad, hand = s.compare()
    return bad, hand, s


def check(xml, cls, member, kind, arg=NOARG, path=()):
    bad, hand, _ = run(xml, cls, member, kind, arg, path)
    assert not hand, f"{member}: native answered 'written by hand' for {xml[:60]}"
    assert not bad, "\n".join(
        f"{op}\n  upstream {e!r}\n  native   {g!r}" for op, e, g in bad[:6]
    )


# ----------------------------------------------------------------------------------------------
# the members and their instance trees


def ser(idx=None, order=None, extra=""):
    i = "" if idx is None else f'<c:idx val="{idx}"/>'
    o = "" if order is None else f'<c:order val="{order}"/>'
    return f"<c:ser>{i}{o}{extra}</c:ser>"


PA_MULTI = (
    "<c:plotArea NS><c:barChart/><c:catAx/><c:lineChart>"
    + ser(4, 7)
    + "</c:lineChart><c:fooChart/>"
    "<c:barChart>" + ser(1, 3) + ser(9, 1) + ser(2, 1) + "</c:barChart></c:plotArea>"
)
CAT = (
    '<c:barChart NS><c:ser><c:order val="1"/><c:cat><c:strRef><c:strCache><c:ptCount val="4"/>'
    '<c:pt idx="0"><c:v>a</c:v></c:pt><c:pt idx="2"><c:v>c</c:v></c:pt><c:pt idx="2"><c:v>c2</c:v></c:pt>'
    '<c:pt idx="7"><c:v>z</c:v></c:pt></c:strCache></c:strRef></c:cat></c:ser>'
    '<c:ser><c:order val="0"/><c:cat><c:strRef><c:strCache><c:ptCount val="9"/></c:strCache></c:strRef></c:cat></c:ser></c:barChart>'
)
NUM = (
    '<c:val NS><c:numRef><c:numCache><c:ptCount val="3"/><c:pt idx="0"><c:v>4</c:v></c:pt>'
    '<c:pt idx="2"><c:v>6</c:v></c:pt></c:numCache></c:numRef></c:val>'
)
DLBLS = '<c:dLbls NS><c:dLbl><c:idx val="4"/></c:dLbl><c:dLbl><c:idx val="1"/></c:dLbl><c:showVal val="1"/></c:dLbls>'
SER_FULL = (
    '<c:ser NS><c:idx val="0"/><c:order val="0"/><c:dLbls><c:dLbl><c:idx val="1"/></c:dLbl><c:showVal val="1"/></c:dLbls>'
    '<c:cat><c:strRef><c:strCache><c:ptCount val="3"/></c:strCache></c:strRef></c:cat>'
    '<c:val><c:numRef><c:numCache><c:ptCount val="3"/></c:numCache></c:numRef></c:val></c:ser>'
)
IDX = [0, 1, 2, 3, 5, 2.0, 2.7, 3.5, True, False, "1", None, -1, 10**30, 4294967295]
OFFS = [0.25, 0, -0.0, 1, True, False, "0.5", None, 2, float("nan")]
LIMITS = [7, 2.5, None, "3", True, float("nan"), 10**30]
BOOLS = [True, False, 0, 1, "0", "", None, "x", 2.5]

# member -> list of (instance class, xml, path); the key is the hand member's name
TREES = {
    "sers": [
        ("CT_PlotArea", "<c:plotArea NS><c:layout/></c:plotArea>"),
        ("CT_PlotArea", PA_MULTI),
        ("CT_BarChart", CAT),
        ("CT_BarChart", "<c:barChart NS/>"),
    ],
    "xCharts": [("CT_PlotArea", PA_MULTI), ("CT_PlotArea", "<c:plotArea NS/>")],
    "last_ser": [
        ("CT_PlotArea", PA_MULTI),
        ("CT_PlotArea", "<c:plotArea NS/>"),
        (
            "CT_PlotArea",
            "<c:plotArea NS><c:barChart>"
            + ser(1, 3)
            + "</c:barChart><c:lineChart/></c:plotArea>",
        ),
    ],
    "next_idx": [
        ("CT_PlotArea", PA_MULTI),
        ("CT_PlotArea", "<c:plotArea NS/>"),
        (
            "CT_PlotArea",
            "<c:plotArea NS><c:barChart>" + ser(None, 1) + "</c:barChart></c:plotArea>",
        ),
    ],
    "next_order": [
        ("CT_PlotArea", PA_MULTI),
        ("CT_PlotArea", "<c:plotArea NS/>"),
        (
            "CT_PlotArea",
            '<c:plotArea NS><c:barChart><c:ser><c:idx/><c:order val="x"/></c:ser></c:barChart></c:plotArea>',
        ),
    ],
    "cat": [("CT_BarChart", CAT), ("CT_BarChart", "<c:barChart NS/>")],
    "cat_pt_count": [
        ("CT_BarChart", CAT),
        ("CT_BarChart", "<c:barChart NS/>"),
        (
            "CT_BarChart",
            '<c:barChart NS><c:ser><c:order val="0"/><c:cat><c:numRef><c:numCache><c:ptCount/></c:numCache></c:numRef></c:cat></c:ser></c:barChart>',
        ),
    ],
    "grouping_val": [
        ("CT_BarChart", "<c:barChart NS/>"),
        ("CT_BarChart", '<c:barChart NS><c:grouping val="stacked"/></c:barChart>'),
        ("CT_LineChart", "<c:lineChart NS/>"),
        ("CT_LineChart", '<c:lineChart NS><c:grouping val="stacked"/></c:lineChart>'),
        ("CT_PieChart", "<c:pieChart NS/>"),
        ("CT_Area3DChart", "<c:area3DChart NS/>"),
    ],
}


def tree_cases():
    """Yield (id, xml, cls, member, kind, arg) over the §2 inputs."""
    for member in (
        "sers",
        "xCharts",
        "last_ser",
        "next_idx",
        "next_order",
        "cat",
        "cat_pt_count",
        "grouping_val",
    ):
        for cls, xml in TREES[member]:
            yield f"{cls}.{member}", xml, cls, member, "get", NOARG

    # chart.py
    for xml in (
        "<c:chart NS><c:plotArea/></c:chart>",
        "<c:chart NS><c:plotArea/><c:legend/></c:chart>",
        "<c:chart NS><c:plotArea/><c:plotVisOnly/></c:chart>",
    ):
        yield "has_legend", xml, "CT_Chart", "has_legend", "get", NOARG
        for v in BOOLS:
            yield "has_legend=", xml, "CT_Chart", "has_legend", "set", v
        yield "_new_title", xml, "CT_Chart", "_new_title", "call", NOARG
    for xml in (
        (
            "<c:chartSpace NS><c:date1904/><c:chart><c:plotArea><c:dateAx/><c:catAx/><c:valAx/><c:valAx/></c:plotArea></c:chart>"
            '<c:externalData r:id="rId1"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>'
        ),
        "<c:chartSpace NS/>",
        "<c:chartSpace NS><c:chart/></c:chartSpace>",
        "<c:chartSpace NS><c:chart><c:plotArea/></c:chart></c:chartSpace>",
        '<c:chartSpace NS><c:date1904 val="foo"/><c:chart><c:plotArea/></c:chart></c:chartSpace>',
    ):
        for m in (
            "catAx_lst",
            "dateAx_lst",
            "valAx_lst",
            "date_1904",
            "plotArea",
            "xlsx_part_rId",
        ):
            yield f"CT_ChartSpace.{m}", xml, "CT_ChartSpace", m, "get", NOARG
        for m in ("get_or_add_title", "_new_txPr"):
            yield f"CT_ChartSpace.{m}", xml, "CT_ChartSpace", m, "call", NOARG
    for xml in (
        "<c:chartSpace NS><c:chart/></c:chartSpace>",
        "<c:chartSpace NS><c:chart/><c:txPr/><c:printSettings/></c:chartSpace>",
        '<c:chartSpace NS><c:chart/><c:externalData r:id="rId9"/></c:chartSpace>',
        "<c:chartSpace NS/>",
    ):
        yield (
            "_add_externalData",
            xml,
            "CT_ChartSpace",
            "_add_externalData",
            "call",
            NOARG,
        )

    # shared.py
    for xml in (
        "<c:autoTitleDeleted NS/>",
        '<c:autoTitleDeleted NS val="foo"/>',
        '<c:autoTitleDeleted NS val="0"/>',
    ):
        yield "val", xml, "CT_Boolean_Explicit", "val", "get", NOARG
        for v in BOOLS:
            yield "val=", xml, "CT_Boolean_Explicit", "val", "set", v
    for cls, xml in (
        ("CT_Layout", "<c:layout NS/>"),
        (
            "CT_Layout",
            '<c:layout NS><c:manualLayout><c:xMode val="edge"/><c:x val="0.3"/></c:manualLayout></c:layout>',
        ),
        (
            "CT_Layout",
            '<c:layout NS><c:manualLayout><c:xMode/><c:x val="0.3"/></c:manualLayout></c:layout>',
        ),
        ("CT_Layout", "<c:layout NS><c:extLst/></c:layout>"),
        ("CT_ManualLayout", "<c:manualLayout NS/>"),
        (
            "CT_ManualLayout",
            '<c:manualLayout NS><c:xMode/><c:x val="0.3"/></c:manualLayout>',
        ),
        ("CT_ManualLayout", '<c:manualLayout NS><c:x val="0.3"/></c:manualLayout>'),
        (
            "CT_ManualLayout",
            '<c:manualLayout NS><c:layoutTarget/><c:y val="1"/></c:manualLayout>',
        ),
        ("CT_Legend", '<c:legend NS><c:legendPos val="r"/></c:legend>'),
        (
            "CT_Legend",
            '<c:legend NS><c:layout><c:manualLayout><c:xMode/><c:x val="0.2"/></c:manualLayout></c:layout></c:legend>',
        ),
        ("CT_Legend", "<c:legend NS/>"),
    ):
        yield f"{cls}.horz_offset", xml, cls, "horz_offset", "get", NOARG
        for v in OFFS:
            yield f"{cls}.horz_offset=", xml, cls, "horz_offset", "set", v
    for cls, xml in (
        ("CT_Title", "<c:title NS/>"),
        (
            "CT_Title",
            "<c:title NS><c:tx><c:strRef><c:f>x</c:f></c:strRef></c:tx></c:title>",
        ),
        ("CT_Title", "<c:title NS><c:tx><c:rich/></c:tx></c:title>"),
    ):
        yield "tx_rich", xml, cls, "tx_rich", "get", NOARG
        yield "get_or_add_tx_rich", xml, cls, "get_or_add_tx_rich", "call", NOARG
    for xml in ("<c:tx NS/>", "<c:tx NS><c:rich/></c:tx>"):
        yield "_new_rich", xml, "CT_Tx", "_new_rich", "call", NOARG

    # axis.py
    for xml in (
        '<c:scaling NS><c:orientation val="minMax"/><c:max val="5"/></c:scaling>',
        "<c:scaling NS/>",
        '<c:scaling NS><c:logBase val="10"/><c:max val="3"/><c:min val="1"/></c:scaling>',
        "<c:scaling NS><c:max/><c:min/></c:scaling>",
        '<c:scaling NS><c:max val="x"/></c:scaling>',
    ):
        for m in ("maximum", "minimum"):
            yield f"CT_Scaling.{m}", xml, "CT_Scaling", m, "get", NOARG
            for v in LIMITS:
                yield f"CT_Scaling.{m}=", xml, "CT_Scaling", m, "set", v
    for cls, xml in (
        ("CT_ValAx", '<c:valAx NS><c:scaling/><c:delete val="0"/></c:valAx>'),
        ("CT_ValAx", '<c:valAx NS><c:scaling/><c:crossAx val="1"/></c:valAx>'),
        (
            "CT_CatAx",
            '<c:catAx NS><c:scaling><c:orientation val="maxMin"/></c:scaling></c:catAx>',
        ),
        (
            "CT_DateAx",
            '<c:dateAx NS><c:scaling><c:orientation val="bogus"/></c:scaling></c:dateAx>',
        ),
        ("CT_ValAx", "<c:valAx NS/>"),
    ):
        yield "orientation", xml, cls, "orientation", "get", NOARG
        for v in ("maxMin", "minMax", "bogus", None, 3):
            yield "orientation=", xml, cls, "orientation", "set", v
        for m in ("defRPr", "_new_title", "_new_txPr"):
            yield m, xml, cls, m, "get" if m == "defRPr" else "call", NOARG
    for xml in ('<c:legend NS><c:legendPos val="r"/></c:legend>', "<c:legend NS/>"):
        yield "defRPr", xml, "CT_Legend", "defRPr", "get", NOARG
        yield "_new_txPr", xml, "CT_Legend", "_new_txPr", "call", NOARG

    # marker.py
    for xml in (
        '<c:marker NS><c:symbol val="circle"/><c:size val="7"/></c:marker>',
        "<c:marker NS><c:symbol/><c:size/></c:marker>",
        "<c:marker NS/>",
        '<c:marker NS><c:symbol val="blob"/><c:size val="x"/></c:marker>',
    ):
        for m in ("size_val", "symbol_val"):
            yield f"CT_Marker.{m}", xml, "CT_Marker", m, "get", NOARG

    # datalabel.py
    for xml in (
        '<c:dLbl NS><c:idx val="3"/><c:tx><c:strRef/></c:tx></c:dLbl>',
        '<c:dLbl NS><c:idx val="3"/><c:tx><c:rich/></c:tx></c:dLbl>',
        '<c:dLbl NS><c:idx val="3"/></c:dLbl>',
        "<c:dLbl NS/>",
    ):
        yield "idx_val", xml, "CT_DLbl", "idx_val", "get", NOARG
        for m in (
            "get_or_add_rich",
            "get_or_add_tx_rich",
            "remove_tx_rich",
            "_new_txPr",
        ):
            yield m, xml, "CT_DLbl", m, "call", NOARG
    for xml in (
        DLBLS,
        "<c:dLbls NS/>",
        '<c:dLbls NS><c:dLbl><c:idx val="2"/></c:dLbl><c:dLbl><c:idx val="2"/></c:dLbl></c:dLbls>',
        "<c:dLbls NS><c:dLbl/></c:dLbls>",
        '<c:dLbls NS><c:txPr/><c:showVal val="1"/></c:dLbls>',
    ):
        yield "defRPr", xml, "CT_DLbls", "defRPr", "get", NOARG
        for m in (
            "get_dLbl_for_point",
            "get_or_add_dLbl_for_point",
            "_insert_dLbl_in_sequence",
        ):
            for v in IDX:
                yield m, xml, "CT_DLbls", m, "call", v
        for m in (
            "_new_dLbl",
            "_new_showCatName",
            "_new_showLegendKey",
            "_new_showPercent",
            "_new_showSerName",
            "_new_showVal",
            "_new_txPr",
        ):
            yield m, xml, "CT_DLbls", m, "call", NOARG

    # series.py
    yield (
        "lvls",
        "<c:cat NS><c:multiLvlStrRef><c:multiLvlStrCache><c:lvl/><c:lvl><c:lvl/></c:lvl></c:multiLvlStrCache></c:multiLvlStrRef></c:cat>",
        "CT_AxDataSource",
        "lvls",
        "get",
        NOARG,
    )
    yield (
        "lvls",
        "<c:cat NS><c:strRef/></c:cat>",
        "CT_AxDataSource",
        "lvls",
        "get",
        NOARG,
    )
    for xml in (
        NUM,
        "<c:val NS/>",
        '<c:val NS><c:strRef><c:strCache><c:pt idx="0"><c:v>abc</c:v></c:pt></c:strCache></c:strRef></c:val>',
    ):
        yield "ptCount_val", xml, "CT_NumDataSource", "ptCount_val", "get", NOARG
        for v in (0, 1, 2, 1.9, True, "1", None, 10**30, -1):
            yield "pt_v", xml, "CT_NumDataSource", "pt_v", "call", v
    for txt in ("3.0", " 3 ", "0x3", "-1", "99999999999999999999999", "", "x"):
        yield (
            "ptCount_val",
            f'<c:val NS><c:numRef><c:numCache><c:ptCount val="{txt}"/></c:numCache></c:numRef></c:val>',
            "CT_NumDataSource",
            "ptCount_val",
            "get",
            NOARG,
        )
    for txt in ("abc", " 1.5 ", "1_0", "nan", "", "1e400", "-0", "1e5", "0x10"):
        yield (
            "value",
            f'<c:pt NS idx="0"><c:v>{txt}</c:v></c:pt>',
            "CT_StrVal_NumVal_Composite",
            "value",
            "get",
            NOARG,
        )
    yield (
        "value",
        '<c:pt NS idx="0"/>',
        "CT_StrVal_NumVal_Composite",
        "value",
        "get",
        NOARG,
    )
    yield (
        "value",
        '<c:pt NS idx="0"><c:v/></c:pt>',
        "CT_StrVal_NumVal_Composite",
        "value",
        "get",
        NOARG,
    )
    sers = {
        "cat": '<c:ser NS><c:idx val="0"/><c:order val="0"/><c:cat><c:strRef><c:strCache><c:ptCount val="3"/></c:strCache></c:strRef></c:cat></c:ser>',
        "xy": '<c:ser NS><c:xVal><c:numRef><c:numCache><c:ptCount val="4"/></c:numCache></c:numRef></c:xVal><c:yVal><c:numRef><c:numCache><c:ptCount val="5"/></c:numCache></c:numRef></c:yVal><c:bubbleSize><c:numRef><c:numCache><c:ptCount val="6"/></c:numCache></c:numRef></c:bubbleSize></c:ser>',
        "bare": "<c:ser NS/>",
        "bad": '<c:ser NS><c:cat><c:strRef><c:strCache><c:ptCount val="x"/></c:strCache></c:strRef></c:cat></c:ser>',
    }
    for xml in sers.values():
        for m in (
            "cat_ptCount_val",
            "xVal_ptCount_val",
            "yVal_ptCount_val",
            "bubbleSize_ptCount_val",
        ):
            yield m, xml, "CT_SeriesComposite", m, "get", NOARG
        for m in ("_new_dLbls", "_new_dPt"):
            yield m, xml, "CT_SeriesComposite", m, "call", NOARG
    for xml in (
        '<c:ser NS><c:idx val="0"/><c:order val="0"/></c:ser>',
        '<c:ser NS><c:idx val="0"/><c:order val="0"/><c:dPt><c:idx val="2"/></c:dPt></c:ser>',
        '<c:ser NS><c:idx val="0"/><c:dPt><c:idx val="5"/></c:dPt><c:cat/><c:val/></c:ser>',
        '<c:ser NS><c:idx val="0"/><c:dPt/></c:ser>',
        SER_FULL,
    ):
        for v in IDX:
            yield (
                "get_or_add_dPt_for_point",
                xml,
                "CT_SeriesComposite",
                "get_or_add_dPt_for_point",
                "call",
                v,
            )
            yield "get_dLbl", xml, "CT_SeriesComposite", "get_dLbl", "call", v
            yield (
                "get_or_add_dLbl",
                xml,
                "CT_SeriesComposite",
                "get_or_add_dLbl",
                "call",
                v,
            )


CASES = list(tree_cases())


@pytest.mark.parametrize("case", range(0, len(CASES), 1), ids=lambda i: CASES[i][0])
def test_chart_hand_member_matches_upstream(case):
    _id, xml, cls, member, kind, arg = CASES[case]
    check(xml, cls, member, kind, arg)


# ----------------------------------------------------------------------------- random trees

RNG_SEEDS = range(40)
TAGS = [
    "area3DChart",
    "areaChart",
    "bar3DChart",
    "barChart",
    "bubbleChart",
    "doughnutChart",
    "line3DChart",
    "lineChart",
    "ofPieChart",
    "pie3DChart",
    "pieChart",
    "radarChart",
    "scatterChart",
    "stockChart",
    "surface3DChart",
    "surfaceChart",
    "fooChart",
]


def rnd_val(r):
    return r.choice(
        ["0", "1", "2", "3", "7", "10", "-1", "99999999999999999999", "x", " 4 ", ""]
    )


def rnd_ser(r):
    parts = []
    if r.random() < 0.9:
        parts.append(f'<c:idx val="{rnd_val(r)}"/>')
    if r.random() < 0.9:
        parts.append(f'<c:order val="{rnd_val(r)}"/>')
    if r.random() < 0.5:
        pts = "".join(
            f'<c:pt idx="{r.randrange(0, 6)}"><c:v>{r.choice(["1", "2.5", "x", "", "1e400"])}</c:v></c:pt>'
            for _ in range(r.randrange(0, 4))
        )
        cnt = "" if r.random() < 0.2 else f'<c:ptCount val="{r.randrange(0, 7)}"/>'
        parts.append(
            f"<c:cat><c:strRef><c:strCache>{cnt}{pts}</c:strCache></c:strRef></c:cat>"
        )
    if r.random() < 0.4:
        dl = "".join(
            f'<c:dLbl><c:idx val="{r.randrange(0, 6)}"/></c:dLbl>'
            for _ in range(r.randrange(0, 4))
        )
        parts.append(f'<c:dLbls>{dl}<c:showVal val="1"/></c:dLbls>')
    if r.random() < 0.3:
        parts.append(f'<c:dPt><c:idx val="{r.randrange(0, 5)}"/></c:dPt>')
    return "<c:ser>" + "".join(parts) + "</c:ser>"


def rnd_plot_area(r):
    kids = []
    for _ in range(r.randrange(0, 5)):
        tag = r.choice(TAGS)
        kids.append(
            f"<c:{tag}>"
            + "".join(rnd_ser(r) for _ in range(r.randrange(0, 4)))
            + f"</c:{tag}>"
        )
        if r.random() < 0.2:
            kids.append("<c:catAx/>")
    return "<c:plotArea NS>" + "".join(kids) + "</c:plotArea>"


@pytest.mark.parametrize("seed", RNG_SEEDS)
def test_random_plot_areas_and_series_match_upstream(seed):
    r = random.Random(seed)
    for _ in range(8):
        xml = rnd_plot_area(r)
        for m in ("sers", "xCharts", "last_ser", "next_idx", "next_order"):
            check(xml, "CT_PlotArea", m, "get")
        pa = P(xml)
        for i, x in enumerate(pa):
            if not isinstance(x.tag, str) or x.tag.endswith("catAx"):
                continue
            name = type(x).__name__
            if name == "_Element":
                continue
            for m in ("cat", "cat_pt_count", "grouping_val", "sers"):
                check(xml, name, m, "get", path=(i,))
            for j, ch in enumerate(x):
                if ch.tag.endswith("}ser"):
                    for m in (
                        "cat_ptCount_val",
                        "xVal_ptCount_val",
                        "bubbleSize_ptCount_val",
                    ):
                        check(xml, "CT_SeriesComposite", m, "get", path=(i, j))
                    for v in (0, 1, 3, 5):
                        for m in (
                            "get_dLbl",
                            "get_or_add_dLbl",
                            "get_or_add_dPt_for_point",
                        ):
                            check(xml, "CT_SeriesComposite", m, "call", v, path=(i, j))


def test_deferred_members_answer_not_implemented_and_nothing_else_does():
    answered, deferred_seen = 0, set()
    for row in CHART_HAND:
        member = row["id"].rsplit(".", 1)[1]
        cid = row["id"].rsplit(".", 1)[0]
        tag = next(
            t
            for k, v in CLASSES.items()
            if cid in v["mro"] and v["tags"]
            for t in v["tags"][:1]
        )
        s = ChartScript()
        h = s.build(P(f"<{tag} NS/>"))
        s.call(h, "BaseOxmlElement", member, None)
        got = _native._oxml_script(s.ops)[-1]
        is_hand = (
            isinstance(got, str)
            and got.startswith("NotImplementedError:")
            and "written by hand" in got
        )
        if member in DEFERRED_TO_T26A:
            assert is_hand, f"{cid}.{member}: {got!r}"
            deferred_seen.add(member)
        else:
            assert not is_hand, f"{cid}.{member} answers NotImplementedError: {got!r}"
            answered += 1
    assert deferred_seen == set(DEFERRED_TO_T26A)
    assert (
        answered
        + sum(1 for r in CHART_HAND if r["id"].rsplit(".", 1)[1] in DEFERRED_TO_T26A)
        == len(CHART_HAND)
        == 77
    )


@pytest.mark.parametrize(
    "member, tag, cls",
    [
        ("has_legend", "c:chart", "CT_Chart"),
        ("val", "c:autoTitleDeleted", "CT_Boolean_Explicit"),
    ],
)
@pytest.mark.parametrize("value", [[], [1], {}, object()])
def test_truthiness_of_a_foreign_object_is_deferred(member, tag, cls, value):
    """bool(value) of an arbitrary object is CPython's: the native setter declines it and leaves the tree alone."""
    assert member in TRUTHINESS
    ops = [
        ["new", tag],
        ["xml", 0],
        ["call", 0, cls, member, ("value", value)],
        ["xml", 0],
    ]
    _, before, got, after = _native._oxml_script(ops)
    assert isinstance(got, str)
    assert got.startswith("NotImplementedError:") and "written by hand" in got
    assert after == before
