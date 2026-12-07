"""What the chart shell tests share: the class layout read from the ledger, and the way each
class is built from the elements of a chart deck on either library."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted((ROOT / "features/steps/test_files").glob("cht-*.pptx"))

MODULES = (
    "chart.chart",
    "chart.plot",
    "chart.series",
    "chart.point",
    "chart.marker",
    "chart.category",
    "dml.chtfmt",
    "chart.axis",
    "chart.legend",
    "chart.datalabel",
    "parts.chart",
)
KEPT = {"pptx.chart.category.Category"}


def layout_classes():
    rows = json.loads((ROOT / "contracts/public.json").read_text("utf-8"))["rows"]
    wanted = {f"pptx.{m}" for m in MODULES}
    names = []
    for row in rows:
        module, _, name = row["id"].rpartition(".")
        if module in wanted and row["kind"] == "class" and row["id"] not in KEPT:
            names.append((module.removeprefix("pptx."), name))
    return sorted(names)


CLASSES = layout_classes()
IDS = [f"{m}.{n}" for m, n in CLASSES]


def resolve(lib, module, name):
    return getattr(importlib.import_module(f"{lib.__name__}.{module}"), name)


def mro_names(cls):
    """The names of the MRO as they are, so a repeated name is a difference."""
    return [c.__name__ for c in cls.__mro__]


# `ElementProxy` and `PartElementProxy` keep `_element` and `_part` in native fields behind data
# descriptors, so they are not in `vars(obj)` (the DIV-097/DIV-099 class; shared proxy storage).
NATIVE_PROXY_FIELDS = ("_element", "_part")


def is_proxy(cls):
    return any(c.__name__ == "ElementProxy" for c in cls.__mro__)


def expected_state(oracle_state, cls):
    """What `sorted(vars(obj))` is on the candidate: the oracle's, less the native proxy fields."""
    chart_proxy_classes = {
        ("rusty_pptx.chart.marker", "Marker"),
        ("rusty_pptx.chart.chart", "ChartTitle"),
        ("rusty_pptx.chart.axis", "AxisTitle"),
        ("rusty_pptx.chart.axis", "MajorGridlines"),
        ("rusty_pptx.dml.chtfmt", "ChartFormat"),
        ("rusty_pptx.chart.chart", "Chart"),
    }
    if not is_proxy(cls) or (cls.__module__, cls.__name__) in chart_proxy_classes:
        return oracle_state
    return [n for n in oracle_state if n not in NATIVE_PROXY_FIELDS]


def state_names(obj):
    return sorted(vars(obj))


def elements(lib):
    parse_xml = importlib.import_module(f"{lib.__name__}.oxml").parse_xml
    nsdecls = importlib.import_module(f"{lib.__name__}.oxml.ns").nsdecls
    ns = nsdecls("c", "a", "r")

    def make(tag):
        return parse_xml(f"<c:{tag} {ns}/>")

    return make


def chart_context(lib):
    prs = lib.Presentation(str(ROOT / "features/steps/test_files/cht-charts.pptx"))
    frame = next(
        shape
        for slide in prs.slides
        for shape in slide.shapes
        if type(shape).__name__ == "GraphicFrame" and shape.has_chart
    )
    return prs, frame.chart_part


CHART_ARGS = {
    ("chart.chart", "Chart"): ("chartSpace", "part"),
    ("chart.chart", "ChartTitle"): ("title",),
    ("chart.chart", "_Plots"): ("plotArea", "chart"),
    ("chart.series", "SeriesCollection"): ("plotArea",),
    ("chart.point", "Point"): ("ser", 0),
    ("chart.category", "Categories"): ("barChart",),
    ("chart.category", "CategoryLevel"): ("lvl",),
    ("chart.axis", "AxisTitle"): ("title",),
    ("chart.axis", "MajorGridlines"): ("catAx",),
    ("chart.axis", "TickLabels"): ("catAx",),
    ("chart.legend", "Legend"): ("legend",),
    ("chart.datalabel", "DataLabels"): ("dLbls",),
    ("chart.datalabel", "DataLabel"): ("ser", 0),
    ("parts.chart", "ChartWorkbook"): ("chartSpace", "part"),
}
BY_MODULE_PREFIX = {
    "chart.plot": ("barChart", "chart"),
    "chart.series": ("ser",),
    "chart.point": ("ser",),
    "chart.axis": ("catAx",),
    "chart.marker": ("marker",),
    "dml.chtfmt": ("ser",),
}
NO_ARGS = {("chart.plot", "PlotTypeInspector"), ("chart.series", "_MarkerMixin")}
SKIPPED = {("parts.chart", "ChartPart")}


def build(lib, module, name, make, part, tail=None):
    cls = resolve(lib, module, name)
    spec = CHART_ARGS.get((module, name), BY_MODULE_PREFIX.get(module, ()))
    if (module, name) in NO_ARGS:
        spec = ()
    chart = None
    if "chart" in spec:
        chart = resolve(lib, "chart.chart", "Chart")(part._element, part)
    values = {
        "chartSpace": part._element,
        "part": part,
        "chart": chart,
    }
    args = [
        values[a] if a in values else make(a) if isinstance(a, str) else a for a in spec
    ]
    abstract = getattr(cls, "__abstractmethods__", ())
    if abstract or tail is not None:
        cls = type(name, (cls, *([tail] if tail else [])), dict.fromkeys(abstract))
    return cls(*args)
