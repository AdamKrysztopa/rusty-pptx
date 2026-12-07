"""Oracle goldens for the hand-written members of pptx.oxml.chart (T26c).

Runs under any interpreter with python-pptx 1.0.2 (the dev environment or .venv-oracle) and writes
crates/rusty-pptx-core/tests/fixtures/chart_oxml/<upstream file>.json. Each case runs one member on
a fresh copy of an XML tree: `kind` is get (getattr), set (setattr), call (method, optional one argument)
or static (class-level factory, no element). Elements are named by their child-element index path
from the root; `doc` and `xml_after` are keys into the file's `docs` table. `--check` re-derives the files and compares; it needs the oracle to be installed.
"""

from __future__ import annotations

import copy
import hashlib
import json
import pathlib
import sys
import zipfile

REPO = pathlib.Path(__file__).resolve().parent.parent
OUT = REPO / "crates/rusty-pptx-core/tests/fixtures/chart_oxml"
CHART_FILES = sorted((REPO / "features/steps/test_files").glob("cht-*.pptx"))
FILES = ("axis", "chart", "datalabel", "legend", "marker", "plot", "series", "shared")

import pptx
from lxml import etree
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls

if pptx.__version__ != "1.0.2":
    sys.exit(f"python-pptx 1.0.2 required, found {pptx.__version__}")

NS = nsdecls("c", "a", "r")
NOARG = object()
INF = float("inf")

CASES: dict[str, list[dict]] = {f: [] for f in FILES}
DOCS: dict[str, str] = {}


def P(xml: str):
    return parse_xml(xml.replace("NS", NS, 1))


def S(el) -> str:
    return etree.tostring(el, encoding="unicode")


def path_of(root, el):
    out = []
    while el is not root:
        parent = el.getparent()
        if parent is None:
            return None
        out.append(list(parent).index(el))
        el = parent
    return out[::-1]


def at(root, path):
    for i in path:
        root = root[i]
    return root


def enc_arg(v):
    if v is NOARG:
        return None
    if v is None:
        return {"t": "none"}
    if isinstance(v, bool):
        return {"t": "bool", "v": v}
    if isinstance(v, int):
        return {"t": "int", "v": str(v)}
    if isinstance(v, float):
        return {"t": "float", "v": repr(v)}
    if isinstance(v, str):
        return {"t": "str", "v": v}
    return {"t": "other", "v": repr(v)}


def enc_result(root, v):
    if v is None:
        return {"none": True}
    if isinstance(v, etree._Element):
        p = path_of(root, v)
        return {"node": p} if p is not None else {"detached": S(v)}
    if isinstance(v, (list, tuple)) or hasattr(v, "__next__"):
        items = list(v)
        if all(i is None or isinstance(i, etree._Element) for i in items):
            enc = [None if i is None else path_of(root, i) for i in items]
            return {"nodes": enc}
        return {"values": [enc_result(root, i) for i in items]}
    return {"type": repr(type(v)), "repr": repr(v)}


def doc_key(xml: str) -> str:
    k = hashlib.sha256(xml.encode()).hexdigest()[:12]
    DOCS[k] = xml
    return k


def case(fname, label, xml, cls, member, kind="get", arg=NOARG, path=()):
    root = P(xml) if isinstance(xml, str) else xml
    base = S(root)
    work = copy.deepcopy(root)
    el = at(work, path)
    try:
        if kind == "get":
            res = enc_result(work, getattr(el, member))
        elif kind == "set":
            setattr(el, member, arg)
            res = {"none": True}
        elif kind == "call":
            f = getattr(el, member)
            res = enc_result(work, f() if arg is NOARG else f(arg))
        else:
            raise AssertionError(kind)
    except BaseException as e:  # noqa: BLE001 - the exception is the observation
        res = {"error": [type(e).__module__ + "." + type(e).__name__, str(e)]}
    after = S(work)
    CASES[fname].append(
        {
            "id": f"{label}",
            "class": cls,
            "member": member,
            "kind": kind,
            "path": list(path),
            "arg": enc_arg(arg),
            "doc": doc_key(base),
            "result": res,
            "xml_after": None if after == base else doc_key(after),
        }
    )


SEEN: dict = {}


def rcase(fname, label, xml, cls, member, kind="get", arg=NOARG, path=()):
    key = (label.split(".")[1], cls, member, repr(arg))
    SEEN[key] = SEEN.get(key, 0) + 1
    if SEEN[key] <= 2:
        if path:
            xml, path = parse_xml(S(at(xml, path))), ()
        case(fname, label, xml, cls, member, kind, arg, path)


def static(fname, label, cls, member, arg=NOARG):
    import importlib

    mod = {
        "CT_Chart": "pptx.oxml.chart.chart",
        "CT_Title": "pptx.oxml.chart.shared",
        "CT_DPt": "pptx.oxml.chart.series",
        "CT_DLbl": "pptx.oxml.chart.datalabel",
        "CT_DLbls": "pptx.oxml.chart.datalabel",
    }[cls]
    f = getattr(getattr(importlib.import_module(mod), cls), member)
    try:
        r = f() if arg is NOARG else f(arg)
        res = {"detached": S(r)}
    except BaseException as e:  # noqa: BLE001
        res = {"error": [type(e).__module__ + "." + type(e).__name__, str(e)]}
    CASES[fname].append(
        {
            "id": label,
            "class": cls,
            "member": member,
            "kind": "static",
            "path": [],
            "arg": enc_arg(arg),
            "doc": None,
            "result": res,
            "xml_after": None,
        }
    )


def ser(idx=None, order=None, extra=""):
    i = "" if idx is None else f'<c:idx val="{idx}"/>'
    o = "" if order is None else f'<c:order val="{order}"/>'
    return f"<c:ser>{i}{o}{extra}</c:ser>"


# ----------------------------------------------------------------------------- plot.py + chart.py
PA_MULTI = (
    "<c:plotArea NS><c:barChart/><c:catAx/><c:lineChart>"
    + ser(4, 7)
    + "</c:lineChart><c:fooChart/>"
    "<c:barChart>" + ser(1, 3) + ser(9, 1) + ser(2, 1) + "</c:barChart></c:plotArea>"
)
PA_TIED = (
    "<c:plotArea NS><c:barChart>"
    + ser(5, 2)
    + ser(6, 2)
    + ser(7, 1)
    + "</c:barChart></c:plotArea>"
)
PA_EMPTYLAST = (
    "<c:plotArea NS><c:barChart>"
    + ser(1, 3)
    + "</c:barChart><c:lineChart/></c:plotArea>"
)
PA_BIG = (
    "<c:plotArea NS><c:barChart>"
    + ser(99999999999999999999, 3)
    + ser(2, -5)
    + "</c:barChart></c:plotArea>"
)
ALL_TAGS = [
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
]
PA_ALLTAGS = (
    "<c:plotArea NS>"
    + "".join(f"<c:{t}>" + ser(i, i) + f"</c:{t}>" for i, t in enumerate(ALL_TAGS))
    + "<c:pie4DChart/></c:plotArea>"
)
for label, xml in (
    ("empty", "<c:plotArea NS><c:layout/></c:plotArea>"),
    ("multi", PA_MULTI),
    ("tied", PA_TIED),
    ("emptylast", PA_EMPTYLAST),
    ("big", PA_BIG),
    ("alltags", PA_ALLTAGS),
    (
        "noorder",
        "<c:plotArea NS><c:barChart>"
        + ser(1)
        + ser(None, 0)
        + "</c:barChart></c:plotArea>",
    ),
    (
        "badorder",
        '<c:plotArea NS><c:barChart><c:ser><c:idx/><c:order val="x"/></c:ser></c:barChart></c:plotArea>',
    ),
    (
        "noidx",
        "<c:plotArea NS><c:barChart>" + ser(None, 1) + "</c:barChart></c:plotArea>",
    ),
):
    for m in ("sers", "xCharts", "last_ser", "next_idx", "next_order"):
        case("chart", f"plotArea.{label}.{m}", xml, "CT_PlotArea", m)
    for m in ("iter_sers", "iter_xCharts"):
        case("chart", f"plotArea.{label}.{m}", xml, "CT_PlotArea", m, "call")

BAR_CAT = (
    '<c:barChart NS><c:ser><c:order val="1"/><c:cat><c:strRef><c:strCache><c:ptCount val="4"/>'
    '<c:pt idx="0"><c:v>a</c:v></c:pt><c:pt idx="2"><c:v>c</c:v></c:pt><c:pt idx="2"><c:v>c2</c:v></c:pt>'
    '<c:pt idx="7"><c:v>z</c:v></c:pt></c:strCache></c:strRef></c:cat></c:ser>'
    '<c:ser><c:order val="0"/><c:cat><c:strRef><c:strCache><c:ptCount val="9"/></c:strCache></c:strRef></c:cat></c:ser></c:barChart>'
)
ML_CAT = (
    '<c:barChart NS><c:ser><c:order val="0"/><c:cat><c:multiLvlStrRef><c:multiLvlStrCache><c:ptCount val="2"/>'
    '<c:lvl><c:pt idx="0"><c:v>L0a</c:v></c:pt><c:pt idx="1"><c:v>L0b</c:v></c:pt></c:lvl>'
    '<c:lvl><c:pt idx="0"><c:v>L1</c:v></c:pt></c:lvl></c:multiLvlStrCache></c:multiLvlStrRef></c:cat></c:ser></c:barChart>'
)
NOVAL_CAT = (
    '<c:barChart NS><c:ser><c:order val="0"/><c:cat><c:numRef><c:numCache><c:ptCount/>'
    '<c:pt idx="0"><c:v>1</c:v></c:pt></c:numCache></c:numRef></c:cat></c:ser></c:barChart>'
)
HUGE_CAT = (
    '<c:barChart NS><c:ser><c:order val="0"/><c:cat><c:strRef><c:strCache><c:ptCount val="99999999999999999999999"/>'
    '<c:pt idx="1"><c:v>b</c:v></c:pt></c:strCache></c:strRef></c:cat></c:ser></c:barChart>'
)
for label, xml in (
    ("dup", BAR_CAT),
    ("multilvl", ML_CAT),
    ("noval", NOVAL_CAT),
    ("huge", HUGE_CAT),
    ("empty", "<c:barChart NS/>"),
):
    for m in ("cat", "cat_pt_count", "cat_pts", "grouping_val", "sers"):
        if label == "huge" and m == "cat_pts":
            continue  # upstream builds range(ptCount) as a list: it exhausts memory
        case("plot", f"xChart.{label}.{m}", xml, "CT_BarChart", m)
    case("plot", f"xChart.{label}.iter_sers", xml, "CT_BarChart", "iter_sers", "call")
    case("plot", f"xChart.{label}._new_dLbls", xml, "CT_BarChart", "_new_dLbls", "call")
for label, xml, cls in (
    ("bar-none", "<c:barChart NS/>", "CT_BarChart"),
    ("bar-empty", "<c:barChart NS><c:grouping/></c:barChart>", "CT_BarChart"),
    (
        "bar-stacked",
        '<c:barChart NS><c:grouping val="stacked"/></c:barChart>',
        "CT_BarChart",
    ),
    ("line-none", "<c:lineChart NS/>", "CT_LineChart"),
    ("line-empty", "<c:lineChart NS><c:grouping/></c:lineChart>", "CT_LineChart"),
    (
        "line-stacked",
        '<c:lineChart NS><c:grouping val="stacked"/></c:lineChart>',
        "CT_LineChart",
    ),
    ("area3d-none", "<c:area3DChart NS/>", "CT_Area3DChart"),
    (
        "area3d-percent",
        '<c:area3DChart NS><c:grouping val="percentStacked"/></c:area3DChart>',
        "CT_Area3DChart",
    ),
    ("pie-none", "<c:pieChart NS/>", "CT_PieChart"),
    ("scatter-none", "<c:scatterChart NS/>", "CT_ScatterChart"),
    (
        "bar-bogus",
        '<c:barChart NS><c:grouping val="bogus"/></c:barChart>',
        "CT_BarChart",
    ),
):
    case("plot", f"grouping.{label}", xml, cls, "grouping_val")

# chart.py: CT_Chart, CT_ChartSpace
CH = "<c:chart NS><c:plotArea/></c:chart>"
for label, xml in (
    ("nolegend", CH),
    ("legend", "<c:chart NS><c:plotArea/><c:legend/></c:chart>"),
    ("legend+later", "<c:chart NS><c:plotArea/><c:legend/><c:plotVisOnly/></c:chart>"),
    ("later", "<c:chart NS><c:plotArea/><c:plotVisOnly/></c:chart>"),
):
    case("chart", f"chart.{label}.has_legend", xml, "CT_Chart", "has_legend")
    for v in (1, "x", True, 0, None, [], "", 0.0, 2.5, False):
        case(
            "chart",
            f"chart.{label}.has_legend=",
            xml,
            "CT_Chart",
            "has_legend",
            "set",
            v,
        )
    case(
        "chart",
        f"chart.{label}.get_or_add_title",
        xml,
        "CT_Chart",
        "get_or_add_title",
        "call",
    )
    case("chart", f"chart.{label}._new_title", xml, "CT_Chart", "_new_title", "call")
case(
    "chart",
    "chart.title+later.get_or_add_title",
    "<c:chart NS><c:title/><c:autoTitleDeleted/><c:plotArea/></c:chart>",
    "CT_Chart",
    "get_or_add_title",
    "call",
)
static("chart", "CT_Chart.new_chart.rId1", "CT_Chart", "new_chart", "rId1")
for v in (None, 7, 'a"b', "x&y", "", "a<b", "é"):
    static("chart", f"CT_Chart.new_chart.{v!r}", "CT_Chart", "new_chart", v)

CSP = '<c:chartSpace NS><c:date1904/><c:chart><c:plotArea><c:dateAx/><c:catAx/><c:valAx/><c:valAx/></c:plotArea></c:chart><c:externalData r:id="rId1"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>'
for label, xml in (
    ("full", CSP),
    ("bare", "<c:chartSpace NS/>"),
    ("chart-only", "<c:chartSpace NS><c:chart/></c:chartSpace>"),
    ("no1904", "<c:chartSpace NS><c:chart><c:plotArea/></c:chart></c:chartSpace>"),
    (
        "1904f",
        '<c:chartSpace NS><c:date1904 val="0"/><c:chart><c:plotArea/></c:chart></c:chartSpace>',
    ),
    (
        "1904foo",
        '<c:chartSpace NS><c:date1904 val="foo"/><c:chart><c:plotArea/></c:chart></c:chartSpace>',
    ),
    (
        "ext-norid",
        "<c:chartSpace NS><c:chart><c:plotArea/></c:chart><c:externalData/></c:chartSpace>",
    ),
):
    for m in (
        "catAx_lst",
        "dateAx_lst",
        "valAx_lst",
        "date_1904",
        "plotArea",
        "xlsx_part_rId",
    ):
        case("chart", f"chartSpace.{label}.{m}", xml, "CT_ChartSpace", m)
    case(
        "chart",
        f"chartSpace.{label}.get_or_add_title",
        xml,
        "CT_ChartSpace",
        "get_or_add_title",
        "call",
    )
    case(
        "chart",
        f"chartSpace.{label}._new_txPr",
        xml,
        "CT_ChartSpace",
        "_new_txPr",
        "call",
    )
for label, xml in (
    ("chart-only", "<c:chartSpace NS><c:chart/></c:chartSpace>"),
    (
        "with-later",
        "<c:chartSpace NS><c:chart/><c:txPr/><c:printSettings/></c:chartSpace>",
    ),
    (
        "with-ext",
        '<c:chartSpace NS><c:chart/><c:externalData r:id="rId9"/></c:chartSpace>',
    ),
    ("bare", "<c:chartSpace NS/>"),
):
    case(
        "chart",
        f"chartSpace.{label}._add_externalData",
        xml,
        "CT_ChartSpace",
        "_add_externalData",
        "call",
    )

# ----------------------------------------------------------------------------- shared.py
for label, xml in (
    ("none", "<c:autoTitleDeleted NS/>"),
    ("true", '<c:autoTitleDeleted NS val="true"/>'),
    ("foo", '<c:autoTitleDeleted NS val="foo"/>'),
    ("zero", '<c:autoTitleDeleted NS val="0"/>'),
):
    case("shared", f"bool_explicit.{label}.val", xml, "CT_Boolean_Explicit", "val")
    for v in (True, False, 0, 1, "0", "", None, "x", 2.5, [], 0.0):
        case(
            "shared",
            f"bool_explicit.{label}.val=",
            xml,
            "CT_Boolean_Explicit",
            "val",
            "set",
            v,
        )

LAY = {
    "bare": "<c:layout NS/>",
    "manual": '<c:layout NS><c:manualLayout><c:xMode val="edge"/><c:x val="0.3"/></c:manualLayout></c:layout>',
    "manual-factor": '<c:layout NS><c:manualLayout><c:x val="0.3"/></c:manualLayout></c:layout>',
    "manual-default-mode": '<c:layout NS><c:manualLayout><c:xMode/><c:x val="0.3"/></c:manualLayout></c:layout>',
    "manual-later": '<c:layout NS><c:manualLayout><c:xMode/><c:y val="0.3"/><c:w val="1"/></c:manualLayout></c:layout>',
    "ext": "<c:layout NS><c:extLst/></c:layout>",
}
OFFS = (
    0.25,
    0,
    -0.0,
    0.0,
    1,
    True,
    False,
    "0.5",
    None,
    2,
    "x",
    float("nan"),
    INF,
    10**400,
    [],
)
for label, xml in LAY.items():
    case("shared", f"layout.{label}.horz_offset", xml, "CT_Layout", "horz_offset")
    for v in OFFS:
        case(
            "shared",
            f"layout.{label}.horz_offset=",
            xml,
            "CT_Layout",
            "horz_offset",
            "set",
            v,
        )
ML = {
    "empty": "<c:manualLayout NS/>",
    "edge": '<c:manualLayout NS><c:xMode val="edge"/><c:x val="0.3"/></c:manualLayout>',
    "nomode": '<c:manualLayout NS><c:x val="0.3"/></c:manualLayout>',
    "defmode": '<c:manualLayout NS><c:xMode/><c:x val="0.3"/></c:manualLayout>',
    "nox": "<c:manualLayout NS><c:xMode/></c:manualLayout>",
    "later": '<c:manualLayout NS><c:layoutTarget/><c:y val="1"/><c:w val="2"/></c:manualLayout>',
    "xnoval": "<c:manualLayout NS><c:xMode/><c:x/></c:manualLayout>",
}
for label, xml in ML.items():
    case(
        "shared",
        f"manualLayout.{label}.horz_offset",
        xml,
        "CT_ManualLayout",
        "horz_offset",
    )
    for v in OFFS:
        case(
            "shared",
            f"manualLayout.{label}.horz_offset=",
            xml,
            "CT_ManualLayout",
            "horz_offset",
            "set",
            v,
        )

TITLES = {
    "bare": "<c:title NS/>",
    "strref": "<c:title NS><c:tx><c:strRef><c:f>x</c:f></c:strRef></c:tx></c:title>",
    "rich": "<c:title NS><c:tx><c:rich><a:bodyPr/></c:rich></c:tx></c:title>",
    "later": '<c:title NS><c:overlay val="0"/></c:title>',
    "both": "<c:title NS><c:tx><c:strRef/><c:rich/></c:tx></c:title>",
}
for label, xml in TITLES.items():
    case("shared", f"title.{label}.tx_rich", xml, "CT_Title", "tx_rich")
    case(
        "shared",
        f"title.{label}.get_or_add_tx_rich",
        xml,
        "CT_Title",
        "get_or_add_tx_rich",
        "call",
    )
for label, xml in {"bare": "<c:tx NS/>", "rich": "<c:tx NS><c:rich/></c:tx>"}.items():
    case("shared", f"tx.{label}._new_rich", xml, "CT_Tx", "_new_rich", "call")
static("shared", "CT_Title.new_title", "CT_Title", "new_title")

# ----------------------------------------------------------------------------- axis.py
SC = {
    "std": '<c:scaling NS><c:orientation val="minMax"/><c:max val="5"/></c:scaling>',
    "empty": "<c:scaling NS/>",
    "min-only": '<c:scaling NS><c:min val="1.5"/></c:scaling>',
    "log": '<c:scaling NS><c:logBase val="10"/><c:max val="3"/><c:min val="1"/></c:scaling>',
    "ext": "<c:scaling NS><c:extLst/></c:scaling>",
    "novals": "<c:scaling NS><c:max/><c:min/></c:scaling>",
    "bad": '<c:scaling NS><c:max val="x"/><c:min val="1e999"/></c:scaling>',
}
VALS = (
    7,
    2.5,
    None,
    "3",
    True,
    False,
    0,
    -0.0,
    float("nan"),
    INF,
    10**400,
    10**30,
    [],
    1e-9,
)
for label, xml in SC.items():
    for m in ("maximum", "minimum"):
        case("axis", f"scaling.{label}.{m}", xml, "CT_Scaling", m)
        for v in VALS:
            case("axis", f"scaling.{label}.{m}=", xml, "CT_Scaling", m, "set", v)
for label, xml in {
    "both": '<c:scaling NS><c:max val="9"/><c:min val="1"/></c:scaling>'
}.items():
    pass
AX = {
    "val": '<c:valAx NS><c:scaling/><c:delete val="0"/></c:valAx>',
    "val-later": '<c:valAx NS><c:scaling/><c:crossAx val="1"/><c:crosses val="autoZero"/></c:valAx>',
    "val-txpr": '<c:valAx NS><c:scaling/><c:txPr><a:bodyPr/><a:p><a:pPr><a:defRPr sz="1000"/></a:pPr></a:p></c:txPr></c:valAx>',
    "cat-maxmin": '<c:catAx NS><c:scaling><c:orientation val="maxMin"/></c:scaling></c:catAx>',
    "cat-empty-orient": "<c:catAx NS><c:scaling><c:orientation/></c:scaling></c:catAx>",
    "date-bogus": '<c:dateAx NS><c:scaling><c:orientation val="bogus"/></c:scaling></c:dateAx>',
    "val-noscaling": "<c:valAx NS/>",
}
for label, xml in AX.items():
    case("axis", f"axis.{label}.orientation", xml, "BaseAxisElement", "orientation")
    for v in ("maxMin", "minMax", "bogus", None, 3, "", True, [], 1.5):
        case(
            "axis",
            f"axis.{label}.orientation=",
            xml,
            "BaseAxisElement",
            "orientation",
            "set",
            v,
        )
    case("axis", f"axis.{label}.defRPr", xml, "BaseAxisElement", "defRPr")
    case(
        "axis", f"axis.{label}._new_title", xml, "BaseAxisElement", "_new_title", "call"
    )
    case("axis", f"axis.{label}._new_txPr", xml, "BaseAxisElement", "_new_txPr", "call")

# ----------------------------------------------------------------------------- legend.py, marker.py
LG = {
    "std": '<c:legend NS><c:legendPos val="r"/></c:legend>',
    "bare": "<c:legend NS/>",
    "layout": '<c:legend NS><c:layout><c:manualLayout><c:xMode/><c:x val="0.2"/></c:manualLayout></c:layout></c:legend>',
    "layout-empty": "<c:legend NS><c:layout/></c:legend>",
    "later": '<c:legend NS><c:overlay val="0"/><c:txPr/></c:legend>',
}
for label, xml in LG.items():
    case("legend", f"legend.{label}.horz_offset", xml, "CT_Legend", "horz_offset")
    for v in OFFS:
        case(
            "legend",
            f"legend.{label}.horz_offset=",
            xml,
            "CT_Legend",
            "horz_offset",
            "set",
            v,
        )
    case("legend", f"legend.{label}.defRPr", xml, "CT_Legend", "defRPr")
    case("legend", f"legend.{label}._new_txPr", xml, "CT_Legend", "_new_txPr", "call")
MK = {
    "std": '<c:marker NS><c:symbol val="circle"/><c:size val="7"/></c:marker>',
    "defaults": "<c:marker NS><c:symbol/><c:size/></c:marker>",
    "bare": "<c:marker NS/>",
    "unknown": '<c:marker NS><c:symbol val="blob"/><c:size val="x"/></c:marker>',
    "big": '<c:marker NS><c:symbol val="none"/><c:size val="999999999999999999999999"/></c:marker>',
    "zero": '<c:marker NS><c:symbol val="dash"/><c:size val="-3"/></c:marker>',
}
for label, xml in MK.items():
    for m in ("size_val", "symbol_val"):
        case("marker", f"marker.{label}.{m}", xml, "CT_Marker", m)

# ----------------------------------------------------------------------------- datalabel.py
DL = {
    "idx3-strref": '<c:dLbl NS><c:idx val="3"/><c:tx><c:strRef/></c:tx></c:dLbl>',
    "idx3-rich": '<c:dLbl NS><c:idx val="3"/><c:tx><c:rich/></c:tx></c:dLbl>',
    "idx3-bare": '<c:dLbl NS><c:idx val="3"/></c:dLbl>',
    "idx3-later": '<c:dLbl NS><c:idx val="3"/><c:spPr/><c:txPr/><c:showVal val="1"/></c:dLbl>',
    "noidx": "<c:dLbl NS/>",
    "idx-noval": "<c:dLbl NS><c:idx/></c:dLbl>",
    "idx-neg": '<c:dLbl NS><c:idx val="-1"/></c:dLbl>',
    "idx-big": '<c:dLbl NS><c:idx val="99999999999999999999"/></c:dLbl>',
}
for label, xml in DL.items():
    for m in ("idx_val",):
        case("datalabel", f"dLbl.{label}.{m}", xml, "CT_DLbl", m)
    for m in ("get_or_add_rich", "get_or_add_tx_rich", "remove_tx_rich", "_new_txPr"):
        case("datalabel", f"dLbl.{label}.{m}", xml, "CT_DLbl", m, "call")
static("datalabel", "CT_DLbl.new_dLbl", "CT_DLbl", "new_dLbl")
static("datalabel", "CT_DLbls.new_dLbls", "CT_DLbls", "new_dLbls")
DLS = {
    "unsorted": '<c:dLbls NS><c:dLbl><c:idx val="4"/></c:dLbl><c:dLbl><c:idx val="1"/></c:dLbl><c:showVal val="1"/></c:dLbls>',
    "sorted": '<c:dLbls NS><c:dLbl><c:idx val="1"/></c:dLbl><c:dLbl><c:idx val="4"/></c:dLbl><c:showVal val="1"/></c:dLbls>',
    "empty": "<c:dLbls NS/>",
    "dup": '<c:dLbls NS><c:dLbl><c:idx val="2"/></c:dLbl><c:dLbl><c:idx val="2"/><c:showVal/></c:dLbl></c:dLbls>',
    "noidx": "<c:dLbls NS><c:dLbl/></c:dLbls>",
    "later": '<c:dLbls NS><c:txPr/><c:showVal val="1"/></c:dLbls>',
    "txpr": '<c:dLbls NS><c:txPr><a:bodyPr/><a:p><a:pPr><a:defRPr b="1"/></a:pPr></a:p></c:txPr></c:dLbls>',
}
IDXS = (
    0,
    1,
    2,
    3,
    4,
    5,
    2.0,
    2.7,
    3.5,
    True,
    False,
    "1",
    None,
    -1,
    10**30,
    4294967295,
    4294967296,
    [],
    float("nan"),
    INF,
)
for label, xml in DLS.items():
    case("datalabel", f"dLbls.{label}.defRPr", xml, "CT_DLbls", "defRPr")
    for m in (
        "get_dLbl_for_point",
        "get_or_add_dLbl_for_point",
        "_insert_dLbl_in_sequence",
    ):
        for v in IDXS:
            case("datalabel", f"dLbls.{label}.{m}", xml, "CT_DLbls", m, "call", v)
    for m in (
        "_new_dLbl",
        "_new_showCatName",
        "_new_showLegendKey",
        "_new_showPercent",
        "_new_showSerName",
        "_new_showVal",
        "_new_txPr",
    ):
        case("datalabel", f"dLbls.{label}.{m}", xml, "CT_DLbls", m, "call")

# ----------------------------------------------------------------------------- series.py
NUM = (
    '<c:val NS><c:numRef><c:numCache><c:ptCount val="3"/><c:pt idx="0"><c:v>4</c:v></c:pt>'
    '<c:pt idx="2"><c:v>6</c:v></c:pt></c:numCache></c:numRef></c:val>'
)
for label, xml in (
    ("std", NUM),
    ("empty", "<c:val NS/>"),
    (
        "nocount",
        '<c:val NS><c:numRef><c:numCache><c:pt idx="0"><c:v>1</c:v></c:pt></c:numCache></c:numRef></c:val>',
    ),
):
    case(
        "series",
        f"numDataSource.{label}.ptCount_val",
        xml,
        "CT_NumDataSource",
        "ptCount_val",
    )
    for v in (
        0,
        1,
        2,
        3,
        1.9,
        True,
        False,
        "1",
        None,
        10**30,
        -1,
        [],
        float("nan"),
        INF,
        2.0,
    ):
        case(
            "series",
            f"numDataSource.{label}.pt_v",
            xml,
            "CT_NumDataSource",
            "pt_v",
            "call",
            v,
        )
STRV = '<c:val NS><c:strRef><c:strCache><c:ptCount val="2"/><c:pt idx="0"><c:v>abc</c:v></c:pt><c:pt idx="1"><c:v/></c:pt></c:strCache></c:strRef></c:val>'
for v in (0, 1, 2):
    case(
        "series",
        "numDataSource.strRef.pt_v",
        STRV,
        "CT_NumDataSource",
        "pt_v",
        "call",
        v,
    )
case(
    "series",
    "numDataSource.strRef.ptCount_val",
    STRV,
    "CT_NumDataSource",
    "ptCount_val",
)
for txt in (
    "3.0",
    " 3 ",
    "0x3",
    "-1",
    "99999999999999999999999",
    "",
    "+3",
    "3_0",
    "٣",
    "x",
):
    case(
        "series",
        f"numDataSource.ptCount={txt!r}",
        f'<c:val NS><c:numRef><c:numCache><c:ptCount val="{txt}"/></c:numCache></c:numRef></c:val>',
        "CT_NumDataSource",
        "ptCount_val",
    )
for txt in (
    "abc",
    " 1.5 ",
    "1_0",
    "nan",
    "",
    "1e400",
    "١",
    "-0",
    "1e5",
    "0x10",
    "+.5",
    "inf",
    " ",
    "1.",
    ".5e",
    "١٢",
):
    case(
        "series",
        f"pt.value={txt!r}",
        f'<c:pt NS idx="0"><c:v>{txt}</c:v></c:pt>',
        "CT_StrVal_NumVal_Composite",
        "value",
    )
for label, xml in (
    ("nov", '<c:pt NS idx="0"/>'),
    ("emptyv", '<c:pt NS idx="0"><c:v/></c:pt>'),
    ("entity", '<c:pt NS idx="0"><c:v>1&#x32;</c:v></c:pt>'),
    ("child", '<c:pt NS idx="0"><c:v>1<!-- x -->2</c:v></c:pt>'),
):
    case("series", f"pt.value.{label}", xml, "CT_StrVal_NumVal_Composite", "value")
case(
    "series",
    "axDataSource.lvls.multi",
    "<c:cat NS>" + ML_CAT.split("<c:cat>")[1].split("</c:cat>")[0] + "</c:cat>",
    "CT_AxDataSource",
    "lvls",
)
case(
    "series",
    "axDataSource.lvls.none",
    "<c:cat NS><c:strRef/></c:cat>",
    "CT_AxDataSource",
    "lvls",
)
case(
    "series",
    "axDataSource.lvls.nested",
    "<c:cat NS><c:multiLvlStrRef><c:multiLvlStrCache><c:lvl/><c:lvl><c:lvl/></c:lvl></c:multiLvlStrCache></c:multiLvlStrRef></c:cat>",
    "CT_AxDataSource",
    "lvls",
)
static("series", "CT_DPt.new_dPt", "CT_DPt", "new_dPt")
SERS = {
    "cat": '<c:ser NS><c:idx val="0"/><c:order val="0"/><c:cat><c:strRef><c:strCache><c:ptCount val="3"/></c:strCache></c:strRef></c:cat><c:val><c:numRef><c:numCache><c:ptCount val="3"/></c:numCache></c:numRef></c:val></c:ser>',
    "xy": '<c:ser NS><c:idx val="0"/><c:order val="0"/><c:xVal><c:numRef><c:numCache><c:ptCount val="4"/></c:numCache></c:numRef></c:xVal><c:yVal><c:numRef><c:numCache><c:ptCount val="5"/></c:numCache></c:numRef></c:yVal><c:bubbleSize><c:numRef><c:numCache><c:ptCount val="6"/></c:numCache></c:numRef></c:bubbleSize></c:ser>',
    "bare": "<c:ser NS/>",
    "badcount": '<c:ser NS><c:cat><c:strRef><c:strCache><c:ptCount val="x"/></c:strCache></c:strRef></c:cat></c:ser>',
    "nocountval": "<c:ser NS><c:xVal><c:numRef><c:numCache><c:ptCount/></c:numCache></c:numRef></c:xVal></c:ser>",
    "hugecount": '<c:ser NS><c:yVal><c:numRef><c:numCache><c:ptCount val="99999999999999999999999"/></c:numCache></c:numRef></c:yVal></c:ser>',
    "nested-first": '<c:ser NS><c:cat><c:strRef><c:strCache><c:ptCount val="1"/><c:ptCount val="2"/></c:strCache></c:strRef></c:cat></c:ser>',
}
for label, xml in SERS.items():
    for m in (
        "cat_ptCount_val",
        "xVal_ptCount_val",
        "yVal_ptCount_val",
        "bubbleSize_ptCount_val",
    ):
        case("series", f"ser.{label}.{m}", xml, "CT_SeriesComposite", m)
    for m in ("_new_dLbls", "_new_dPt"):
        case("series", f"ser.{label}.{m}", xml, "CT_SeriesComposite", m, "call")
DPT = {
    "empty": '<c:ser NS><c:idx val="0"/><c:order val="0"/></c:ser>',
    "has2": '<c:ser NS><c:idx val="0"/><c:order val="0"/><c:dPt><c:idx val="2"/></c:dPt></c:ser>',
    "later": '<c:ser NS><c:idx val="0"/><c:order val="0"/><c:dPt><c:idx val="5"/></c:dPt><c:cat/><c:val/></c:ser>',
    "dptnoidx": '<c:ser NS><c:idx val="0"/><c:dPt/></c:ser>',
}
for label, xml in DPT.items():
    for v in (
        0,
        2,
        3,
        2.0,
        2.7,
        True,
        False,
        "2",
        None,
        -1,
        10**30,
        4294967295,
        4294967296,
        [],
        float("nan"),
        INF,
        1.5,
    ):
        case(
            "series",
            f"ser.{label}.get_or_add_dPt_for_point",
            xml,
            "CT_SeriesComposite",
            "get_or_add_dPt_for_point",
            "call",
            v,
        )
DLB = {
    "nodlbls": '<c:ser NS><c:idx val="0"/><c:order val="0"/></c:ser>',
    "dlbls": '<c:ser NS><c:idx val="0"/><c:dLbls><c:dLbl><c:idx val="1"/></c:dLbl><c:showVal val="1"/></c:dLbls></c:ser>',
    "dlbls-later": '<c:ser NS><c:idx val="0"/><c:dLbls><c:showVal val="1"/></c:dLbls><c:cat/></c:ser>',
}
for label, xml in DLB.items():
    for m in ("get_dLbl", "get_or_add_dLbl"):
        for v in (0, 1, 2, 5, 3.5, True, "1", None, -1, 10**30, []):
            case("series", f"ser.{label}.{m}", xml, "CT_SeriesComposite", m, "call", v)

# ----------------------------------------------------------------------------- real chart parts
for pp in CHART_FILES:
    with zipfile.ZipFile(pp) as z:
        for name in sorted(
            n
            for n in z.namelist()
            if n.startswith("ppt/charts/chart") and n.endswith(".xml")
        ):
            cs = parse_xml(z.read(name))
            tag = f"{pp.stem}/{name.rsplit('/', 1)[1]}"
            rcase("chart", f"real.{tag}.chartSpace", cs, "CT_ChartSpace", "date_1904")
            for m in (
                "catAx_lst",
                "dateAx_lst",
                "valAx_lst",
                "plotArea",
                "xlsx_part_rId",
            ):
                rcase("chart", f"real.{tag}.chartSpace", cs, "CT_ChartSpace", m)
            by_path = {}
            for el in cs.iter():
                if not isinstance(el.tag, str):
                    continue
                p = tuple(path_of(cs, el))
                n = type(el).__name__
                if n == "CT_PlotArea":
                    for m in ("sers", "xCharts", "last_ser", "next_idx", "next_order"):
                        rcase("chart", f"real.{tag}.plotArea", cs, n, m, path=p)
                    rcase(
                        "chart",
                        f"real.{tag}.plotArea",
                        cs,
                        n,
                        "iter_sers",
                        "call",
                        path=p,
                    )
                if n in (
                    "CT_BarChart",
                    "CT_LineChart",
                    "CT_AreaChart",
                    "CT_PieChart",
                    "CT_ScatterChart",
                    "CT_BubbleChart",
                    "CT_DoughnutChart",
                    "CT_RadarChart",
                    "CT_Area3DChart",
                ):
                    for m in ("cat", "cat_pt_count", "cat_pts", "grouping_val", "sers"):
                        rcase("plot", f"real.{tag}.xChart", cs, n, m, path=p)
                if n == "CT_SeriesComposite":
                    for m in (
                        "cat_ptCount_val",
                        "xVal_ptCount_val",
                        "yVal_ptCount_val",
                        "bubbleSize_ptCount_val",
                    ):
                        rcase("series", f"real.{tag}.ser", cs, n, m, path=p)
                    for v in (0, 1, 2):
                        rcase(
                            "series",
                            f"real.{tag}.ser",
                            cs,
                            n,
                            "get_dLbl",
                            "call",
                            v,
                            path=p,
                        )
                        rcase(
                            "series",
                            f"real.{tag}.ser",
                            cs,
                            n,
                            "get_or_add_dPt_for_point",
                            "call",
                            v,
                            path=p,
                        )
                        rcase(
                            "series",
                            f"real.{tag}.ser",
                            cs,
                            n,
                            "get_or_add_dLbl",
                            "call",
                            v,
                            path=p,
                        )
                if n == "CT_NumDataSource":
                    rcase("series", f"real.{tag}.numsrc", cs, n, "ptCount_val", path=p)
                    for v in (0, 1, 2, 3):
                        rcase(
                            "series",
                            f"real.{tag}.numsrc",
                            cs,
                            n,
                            "pt_v",
                            "call",
                            v,
                            path=p,
                        )
                if n == "CT_AxDataSource":
                    rcase("series", f"real.{tag}.catsrc", cs, n, "lvls", path=p)
                if (
                    n == "CT_StrVal_NumVal_Composite"
                    and el.getparent()
                    .getparent()
                    .getparent()
                    .getparent()
                    .tag.endswith("val")
                ):
                    rcase("series", f"real.{tag}.pt", cs, n, "value", path=p)
                if n in ("CT_CatAx", "CT_ValAx", "CT_DateAx"):
                    rcase("axis", f"real.{tag}.axis", cs, n, "orientation", path=p)
                    rcase("axis", f"real.{tag}.axis", cs, n, "defRPr", path=p)
                if n == "CT_Scaling":
                    for m in ("maximum", "minimum"):
                        rcase("axis", f"real.{tag}.scaling", cs, n, m, path=p)
                if n == "CT_Legend":
                    rcase("legend", f"real.{tag}.legend", cs, n, "horz_offset", path=p)
                    rcase("legend", f"real.{tag}.legend", cs, n, "defRPr", path=p)
                if n == "CT_Marker":
                    for m in ("size_val", "symbol_val"):
                        rcase("marker", f"real.{tag}.marker", cs, n, m, path=p)
                if n == "CT_DLbl":
                    rcase("datalabel", f"real.{tag}.dLbl", cs, n, "idx_val", path=p)
                    rcase(
                        "datalabel",
                        f"real.{tag}.dLbl",
                        cs,
                        n,
                        "get_or_add_tx_rich",
                        "call",
                        path=p,
                    )
                    rcase(
                        "datalabel",
                        f"real.{tag}.dLbl",
                        cs,
                        n,
                        "remove_tx_rich",
                        "call",
                        path=p,
                    )
                if n == "CT_DLbls":
                    rcase("datalabel", f"real.{tag}.dLbls", cs, n, "defRPr", path=p)
                    for v in (0, 1, 2):
                        rcase(
                            "datalabel",
                            f"real.{tag}.dLbls",
                            cs,
                            n,
                            "get_or_add_dLbl_for_point",
                            "call",
                            v,
                            path=p,
                        )
                if n == "CT_Layout":
                    rcase("shared", f"real.{tag}.layout", cs, n, "horz_offset", path=p)
                if n == "CT_Title":
                    rcase("shared", f"real.{tag}.title", cs, n, "tx_rich", path=p)
                    rcase(
                        "shared",
                        f"real.{tag}.title",
                        cs,
                        n,
                        "get_or_add_tx_rich",
                        "call",
                        path=p,
                    )
                if n == "CT_Chart":
                    rcase("chart", f"real.{tag}.chart", cs, n, "has_legend", path=p)
                    rcase(
                        "chart",
                        f"real.{tag}.chart",
                        cs,
                        n,
                        "get_or_add_title",
                        "call",
                        path=p,
                    )
            rcase(
                "chart",
                f"real.{tag}.chartSpace",
                cs,
                "CT_ChartSpace",
                "get_or_add_title",
                "call",
            )


def render() -> dict[str, str]:
    me = hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()
    out = {}
    for f in FILES:
        used = sorted({k for c in CASES[f] for k in (c["doc"], c["xml_after"]) if k})
        body = {
            "header": {
                "python_pptx": pptx.__version__,
                "script_sha256": me,
                "min_cases": len(CASES[f]),
                "upstream": f"pptx/oxml/chart/{f}.py",
            },
            "docs": {k: DOCS[k] for k in used},
            "cases": CASES[f],
        }
        out[f] = (
            json.dumps(body, separators=(",", ":"), ensure_ascii=False, sort_keys=True)
            + "\n"
        )
    return out


def main() -> int:
    files = render()
    if "--check" in sys.argv:
        bad = [
            f
            for f, t in files.items()
            if not (OUT / f"{f}.json").exists()
            or (OUT / f"{f}.json").read_text("utf-8") != t
        ]
        if bad:
            print("stale goldens:", ", ".join(bad), file=sys.stderr)
            return 1
        print(f"goldens current: {sum(len(c) for c in CASES.values())} cases")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    for f, t in files.items():
        (OUT / f"{f}.json").write_text(t, "utf-8")
    print({f: len(CASES[f]) for f in FILES})
    return 0


sys.exit(main())
