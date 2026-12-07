"""Oracle goldens for the chart XML writers and the series rewriter (T26b).

Runs under any interpreter with python-pptx 1.0.2 and writes crates/rusty-pptx-core/tests/fixtures/chart_writer/:

    xml/<type>__<shape>.xml    `chart_data.xml_bytes(chart_type)` (`.err` holds "<Type>: <message>" when it raises)
    trace/<type>.json          per shape, the ordered reads and operators a tracing proxy sees the writer apply to the data
    input/<kind>__<shape>.json the plain data to rebuild each shape in Rust (every attribute the writers read, as text)
    rewrite/<case>.json        `replace_series_data` on a chart tree: before, chart type, input, after (or the failure and the tree it left)

Trace tokens: `<kind>.<attribute>` for a read; `iter:<origin>`, `len:<origin>`, `getitem:chart_data[0]`;
`fmt:<origin>:<spec>` when a value is formatted with `format`/`str.format`; `str:<origin>` for `str()` and `%s`.
`--check` re-derives everything and compares it with the files on disk.
"""

from __future__ import annotations

import datetime
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
OUT = REPO / "crates/rusty-pptx-core/tests/fixtures/chart_writer"

import pptx
from lxml import etree
from pptx.chart.data import BubbleChartData, CategoryChartData, XyChartData
from pptx.chart.xmlwriter import ChartXmlWriter, SeriesXmlRewriterFactory
from pptx.enum.chart import XL_CHART_TYPE
from pptx.oxml import parse_xml

if pptx.__version__ != "1.0.2":
    sys.exit(f"python-pptx 1.0.2 required, found {pptx.__version__}")

NOTES = "A&B <x> \"q\" ]]> 'z'"
D = datetime.date


# ---- the data shapes ---------------------------------------------------------------------------


def cat_chart(shape: str):
    cd = CategoryChartData()
    cats = ["a", "b", "c"]
    series: list[tuple] = [("Series 1", (1, 2.5, 3))]
    if shape == "three":
        cats = ["East", "West", "Middle"]
        series = [
            ("Series 1", (19.2, 21.4, 16.7)),
            ("Series 2", (22.3, 28.6, 15.2)),
            ("Series 3", (20.4, 26.3, 14.2)),
        ]
    elif shape == "empty_cats":
        cats = []
        series = [("S", ())]
    elif shape == "dates":
        cats = [D(2016, 12, 27), D(2016, 12, 28), D(2016, 12, 29)]
        series = [("S1", (1, 2, 3)), ("S2", (4, 5, 6))]
    elif shape == "numeric_cats":
        cats = [1, 2.5, 3]
        series = [("S", (1, 2, 3))]
    elif shape == "numfmt":
        cd = CategoryChartData(number_format="#,##0.0")
        cats = [D(2020, 1, 1), D(2020, 2, 1)]
        series = [("S1", (1, 2)), ("S2", (3, 4))]
    elif shape == "escape":
        cats = [NOTES, "x&y", "<z>"]
        series = [(NOTES, (1, 2, 3)), ("]]>", (4, 5, 6))]
    elif shape == "unicode":
        cats = ["Zażółć", "日本語", "😀"]
        series = [("gęślą jaźń", (1, 2, 3))]
    elif shape == "gaps":
        series = [("S", (1, None, 3)), ("T", (None, None, None))]
    elif shape == "floats":
        series = [("F", (1e16, -0.0, float("nan")))]
    elif shape == "zero_series":
        series = []
    elif shape == "fmt_amp":
        cd = CategoryChartData(number_format="0&0")
    if shape in ("levels2", "levels3", "ragged"):
        cats = []
        series = [("S1", (1, 2, 3, 4)), ("S2", (5, 6, 7, 8))]
    if shape == "numfmt":
        pass
    if shape not in ("levels2", "levels3", "ragged"):
        cd.categories = cats
    else:
        top = cd.add_category("North" if shape != "levels3" else "World")
        if shape == "levels2":
            left = top.add_sub_category("Q1")
            left.add_sub_category("Jan")
            left.add_sub_category("Feb")
            right = top.add_sub_category("Q2")
            right.add_sub_category("Mar")
            right.add_sub_category("Apr")
        elif shape == "levels3":
            n = top.add_sub_category("North")
            n.add_sub_category("Q1").add_sub_category("Jan")
            n.add_sub_category("Q2").add_sub_category("Feb")
            s = top.add_sub_category("South")
            s.add_sub_category("Q1").add_sub_category("Mar")
            s.add_sub_category("Q2").add_sub_category("Apr")
        else:
            top.add_sub_category("Q1").add_sub_category("Jan")
            top.add_sub_category("Q2")
    if shape == "numfmt":
        cd.categories.number_format = r"mm\/dd\/yy"
    for i, (name, values) in enumerate(series):
        nf = "0.00%" if shape == "numfmt" and i == 1 else None
        s = cd.add_series(name, values, nf)
        if shape == "numfmt" and i == 0:
            s.add_data_point(9.5, "0.0")
    return cd


def xy_chart(shape: str, bubble: bool):
    cd = BubbleChartData() if bubble else XyChartData()
    if shape == "numfmt":
        cd = (BubbleChartData if bubble else XyChartData)(number_format="0.000")
    names = [("Series 1", [(1, 2, 3), (2, 4, 5)])]
    if shape == "three":
        names = [
            ("A", [(1, 2, 3), (2, 4, 5)]),
            ("B", [(3, 1, 4), (4, 1.5, 9)]),
            ("C", [(5, 9, 2), (6, 5, 3)]),
        ]
    elif shape == "escape":
        names = [(NOTES, [(1, 2, 3)])]
    elif shape == "unicode":
        names = [("日本語", [(1, 2, 3)])]
    elif shape == "gaps":
        names = [("S", [(1, None, 3), (None, 2, None)])]
    elif shape == "floats":
        names = [("F", [(1e16, -0.0, float("inf"))])]
    elif shape == "zero_series":
        names = []
    for i, (name, pts) in enumerate(names):
        nf = "0.0%" if shape == "numfmt" and i == 0 else None
        s = cd.add_series(name, nf)
        for x, y, size in pts:
            if bubble:
                s.add_data_point(x, y, size)
            else:
                s.add_data_point(x, y)
    return cd


CAT_SHAPES = [
    "one",
    "three",
    "empty_cats",
    "dates",
    "numeric_cats",
    "levels2",
    "levels3",
    "numfmt",
    "escape",
    "unicode",
    "gaps",
    "floats",
    "zero_series",
    "fmt_amp",
    "ragged",
]
XY_SHAPES = [
    "one",
    "three",
    "numfmt",
    "escape",
    "unicode",
    "gaps",
    "floats",
    "zero_series",
]


def kind_of(chart_type) -> str:
    n = chart_type.name
    if n.startswith("BUBBLE"):
        return "bubble"
    return "xy" if n.startswith("XY_") else "category"


def build(kind: str, shape: str):
    if kind == "category":
        return cat_chart(shape)
    return xy_chart(shape, kind == "bubble")


def supported_types():
    out = []
    probe = CategoryChartData()
    for m in XL_CHART_TYPE:
        try:
            ChartXmlWriter(m, probe)
        except NotImplementedError:
            continue
        out.append(m)
    return out


def writer_name(m) -> str:
    return type(ChartXmlWriter(m, CategoryChartData())).__name__


# ---- plain input -------------------------------------------------------------------------------


def outcome(fn):
    try:
        return {"v": fn()}
    except BaseException as e:  # noqa: BLE001 - recording the oracle's own exception
        return {"e": f"{type(e).__name__}: {e}"}


def txt(v):
    return None if v is None else format(v, "")


def snap_categories(cats) -> dict:
    d = {
        "are_dates": outcome(lambda: bool(cats.are_dates)),
        "are_numeric": outcome(lambda: bool(cats.are_numeric)),
        "depth": outcome(lambda: cats.depth),
        "leaf_count": outcome(lambda: cats.leaf_count),
        "number_format": outcome(lambda: cats.number_format),
    }
    d["items"] = [
        {
            "label": str(c.label),
            "nsv": {
                "false": outcome(lambda c=c: c.numeric_str_val(False)),
                "true": outcome(lambda c=c: c.numeric_str_val(True)),
            },
        }
        for c in cats
    ]
    d["levels"] = [
        [[idx, "%s" % name] for idx, name in level]  # noqa: UP031
        for level in cats.levels
    ]
    return d


def snap_series(cd, s, kind: str) -> dict:
    def get(fn):
        r = outcome(fn)
        return r["e"] and {"e": r["e"]} if "e" in r else r["v"]

    d = {
        "index": get(lambda: s.index),
        "name": get(lambda: s.name),
        "name_ref": get(lambda: s.name_ref),
        "number_format": get(lambda: s.number_format),
        "len": get(lambda: len(s)),
    }
    if kind == "category":
        d["categories_ref"] = get(lambda: s.categories_ref)
        d["values_ref"] = get(lambda: s.values_ref)
        d["values"] = get(lambda: [txt(v) for v in s.values])
    else:
        d["x_values_ref"] = get(lambda: s.x_values_ref)
        d["y_values_ref"] = get(lambda: s.y_values_ref)
        d["x_values"] = get(lambda: [txt(v) for v in s.x_values])
        d["y_values"] = get(lambda: [txt(v) for v in s.y_values])
    if kind == "bubble":
        d["bubble_sizes_ref"] = get(lambda: s.bubble_sizes_ref)
        d["bubble_sizes"] = get(lambda: [txt(v) for v in s.bubble_sizes])
    return d


def snap_data(cd, kind: str) -> dict:
    out = {"kind": kind, "series": [snap_series(cd, s, kind) for s in cd]}
    if kind == "category":
        out["categories"] = snap_categories(cd.categories)
    return out


# ---- tracing proxy -----------------------------------------------------------------------------


class TStr(str):
    def __new__(cls, s, origin, log):
        o = super().__new__(cls, s)
        o._o, o._l = origin, log
        return o

    def __format__(self, spec):
        self._l.append(f"fmt:{self._o}:{spec}")
        return str.__str__(self).__format__(spec)

    def __str__(self):
        self._l.append(f"str:{self._o}")
        return str.__str__(self)


class TInt(int):
    def __new__(cls, v, origin, log):
        o = super().__new__(cls, v)
        o._o, o._l = origin, log
        return o

    def __format__(self, spec):
        self._l.append(f"fmt:{self._o}:{spec}")
        return int(self).__format__(spec)


class TFloat(float):
    def __new__(cls, v, origin, log):
        o = super().__new__(cls, v)
        o._o, o._l = origin, log
        return o

    def __format__(self, spec):
        self._l.append(f"fmt:{self._o}:{spec}")
        return float(self).__format__(spec)


def tv(v, origin, log):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, int):
        return TInt(v, origin, log)
    if isinstance(v, float):
        return TFloat(v, origin, log)
    if isinstance(v, str):
        return TStr(v, origin, log)
    return v


class TList(list):
    def __init__(self, items, origin, log, item_origin, item_wrap):
        super().__init__(items)
        self._o, self._l, self._io, self._w = origin, log, item_origin, item_wrap

    def __len__(self):
        self._l.append(f"len:{self._o}")
        return list.__len__(self)

    def __iter__(self):
        self._l.append(f"iter:{self._o}")
        return iter([self._w(v, self._io, self._l) for v in list.__iter__(self)])


def level_item(level, origin, log):
    pairs = [(idx, TStr(name, "level.name", log)) for idx, name in level]
    return TList(pairs, "level", log, "pair", lambda v, o, lg: v)


STR_ATTRS = {
    "series.name",
    "series.name_ref",
    "series.number_format",
    "series.categories_ref",
    "series.values_ref",
    "series.x_values_ref",
    "series.y_values_ref",
    "series.bubble_sizes_ref",
    "categories.number_format",
}
LIST_ATTRS = {
    "series.values",
    "series.x_values",
    "series.y_values",
    "series.bubble_sizes",
}


class Proxy:
    def __init__(self, obj, kind, log):
        object.__setattr__(self, "_obj", obj)
        object.__setattr__(self, "_kind", kind)
        object.__setattr__(self, "_log", log)

    def __getattr__(self, name):
        kind, log, obj = self._kind, self._log, self._obj
        token = f"{kind}.{name}"
        log.append(token)
        if token == "category.numeric_str_val":
            fn = getattr(obj, name)
            return lambda *a: TStr(fn(*a), token, log)
        v = getattr(obj, name)
        if token in ("chart_data.categories", "series.categories"):
            return (
                Proxy(v, "categories", log) if kind != "series" else CatsProxy(v, log)
            )
        if token == "series.index" or token == "categories.leaf_count":
            return TInt(v, token, log)
        if token in STR_ATTRS:
            return TStr(v, token, log)
        if token in LIST_ATTRS:
            return TList(v, token, log, "value", tv)
        if token == "categories.levels":
            return TList(list(v), token, log, "level", level_item)
        if token == "category.label":
            return tv(v, token, log)
        return v

    def __len__(self):
        self._log.append(f"len:{self._kind}")
        return len(self._obj)


class CatsProxy(Proxy):
    def __init__(self, obj, log):
        super().__init__(obj, "categories", log)

    def __iter__(self):
        self._log.append("iter:series.categories")
        return iter([Proxy(c, "category", self._log) for c in self._obj])


class SeriesList(Proxy):
    """The chart data: `iter`, `[0]` and the `categories` attribute."""

    def __init__(self, cd, log):
        super().__init__(cd, "chart_data", log)

    def __iter__(self):
        self._log.append("iter:chart_data")
        return iter([Proxy(s, "series", self._log) for s in self._obj])

    def __getitem__(self, i):
        self._log.append(f"getitem:chart_data[{i}]")
        return Proxy(self._obj[i], "series", self._log)

    def __len__(self):
        self._log.append("len:chart_data")
        return len(self._obj)


def traced_xml(chart_type, cd):
    log: list[str] = []
    w = ChartXmlWriter(chart_type, SeriesList(cd, log))
    log.clear()
    try:
        xml = w.xml
        return xml, log, None
    except BaseException as e:  # noqa: BLE001
        return None, log, f"{type(e).__name__}: {e}"


# ---- rewrite cases -----------------------------------------------------------------------------


class Boom(Exception):
    pass


def with_failure(cd, token, nth):
    state = {"n": 0}

    class P(Proxy):
        def __getattr__(self, name):
            t = f"{self._kind}.{name}"
            if t == token:
                state["n"] += 1
                if state["n"] == nth:
                    raise Boom("boom")
            v = getattr(self._obj, name)
            if t == "series.categories":
                return P(v, "categories", self._log)
            return v

        def __iter__(self):
            return iter(self._obj)

        def __len__(self):
            return len(self._obj)

    class Seq(P):
        def __iter__(self):
            return iter([P(s, "series", self._log) for s in self._obj])

    return Seq(cd, "chart_data", [])


def rewrite_cases():
    cases = {}

    def before_of(chart_type, kind, shape):
        return build(kind, shape).xml_bytes(chart_type).decode("utf-8")

    def run(name, chart_type, kind, before, new_shape, fail=None):
        cs = parse_xml(before.encode("utf-8"))
        new = build(kind, new_shape)
        data = new if fail is None else with_failure(new, fail[0], fail[1])
        entry = {
            "chart_type": int(chart_type),
            "before": before,
            "input": snap_data(new, kind),
        }
        try:
            SeriesXmlRewriterFactory(chart_type, data).replace_series_data(cs)
            entry["after"] = etree.tostring(cs).decode("utf-8")
        except Boom:
            entry["error_at"] = {"attr": fail[0], "nth": fail[1]}
            entry["after"] = etree.tostring(cs).decode("utf-8")
        cases[name] = entry

    X = XL_CHART_TYPE
    run(
        "cat_3_to_1",
        X.COLUMN_CLUSTERED,
        "category",
        before_of(X.COLUMN_CLUSTERED, "category", "three"),
        "one",
    )
    run(
        "cat_3_to_3",
        X.COLUMN_CLUSTERED,
        "category",
        before_of(X.COLUMN_CLUSTERED, "category", "three"),
        "three",
    )
    run("cat_1_to_3", X.LINE, "category", before_of(X.LINE, "category", "one"), "three")
    run(
        "cat_3_to_0",
        X.PIE,
        "category",
        before_of(X.PIE, "category", "one"),
        "zero_series",
    )
    run(
        "cat_dates_epoch_1900",
        X.LINE,
        "category",
        before_of(X.LINE, "category", "one"),
        "dates",
    )
    run(
        "cat_dates_epoch_1904",
        X.LINE,
        "category",
        before_of(X.LINE, "category", "one").replace(
            '<c:date1904 val="0"/>', '<c:date1904 val="1"/>'
        ),
        "dates",
    )
    run(
        "cat_levels",
        X.COLUMN_CLUSTERED,
        "category",
        before_of(X.COLUMN_CLUSTERED, "category", "one"),
        "levels2",
    )
    run("xy_3_to_1", X.XY_SCATTER, "xy", before_of(X.XY_SCATTER, "xy", "three"), "one")
    run(
        "xy_1_to_3",
        X.XY_SCATTER_SMOOTH,
        "xy",
        before_of(X.XY_SCATTER_SMOOTH, "xy", "one"),
        "three",
    )
    run(
        "bubble_1_to_3",
        X.BUBBLE,
        "bubble",
        before_of(X.BUBBLE, "bubble", "one"),
        "three",
    )
    run(
        "bubble_3_to_1",
        X.BUBBLE_THREE_D_EFFECT,
        "bubble",
        before_of(X.BUBBLE_THREE_D_EFFECT, "bubble", "three"),
        "one",
    )

    two_plot = before_of(X.COLUMN_CLUSTERED, "category", "three")
    bar = two_plot[
        two_plot.index("<c:barChart>") : two_plot.index("</c:barChart>")
        + len("</c:barChart>")
    ]
    line = before_of(X.LINE, "category", "one")
    line_chart = line[
        line.index("<c:lineChart>") : line.index("</c:lineChart>")
        + len("</c:lineChart>")
    ]
    multi = two_plot.replace(bar, bar + "\n      " + line_chart)
    run(
        "multi_plot_trim_empties_xchart", X.COLUMN_CLUSTERED, "category", multi, "three"
    )
    run("multi_plot_trim_to_one", X.COLUMN_CLUSTERED, "category", multi, "one")
    run("multi_plot_grow", X.COLUMN_CLUSTERED, "category", multi, "levels2")

    fails = {
        "category": [
            ("series.name_ref", 1),
            ("series.name_ref", 2),
            ("categories.are_numeric", 1),
            ("categories.are_numeric", 2),
            ("series.values", 1),
            ("series.values", 2),
        ],
        "xy": [
            ("series.name_ref", 2),
            ("series.x_values", 1),
            ("series.y_values", 1),
            ("series.y_values", 2),
        ],
        "bubble": [
            ("series.name_ref", 2),
            ("series.x_values", 2),
            ("series.y_values", 1),
            ("series.bubble_sizes", 1),
            ("series.bubble_sizes", 2),
        ],
    }
    base = {"category": X.COLUMN_CLUSTERED, "xy": X.XY_SCATTER, "bubble": X.BUBBLE}
    for kind, items in fails.items():
        for attr, nth in items:
            run(
                f"fail_{kind}_{attr.replace('.', '_')}_{nth}",
                base[kind],
                kind,
                before_of(base[kind], kind, "three"),
                "three",
                (attr, nth),
            )
    return cases


# ---- files -------------------------------------------------------------------------------------


def jdump(obj) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=True, sort_keys=True) + "\n"


def derive() -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    types = supported_types()
    inputs_done: set[tuple[str, str]] = set()
    for m in types:
        kind = kind_of(m)
        shapes = CAT_SHAPES if kind == "category" else XY_SHAPES
        traces = {}
        for shape in shapes:
            cd = build(kind, shape)
            if (kind, shape) not in inputs_done:
                inputs_done.add((kind, shape))
                files[f"input/{kind}__{shape}.json"] = jdump(
                    snap_data(cd, kind)
                ).encode()
            name = f"{m.name.lower()}__{shape}"
            try:
                data = cd.xml_bytes(m)
                files[f"xml/{name}.xml"] = data
                err = None
            except BaseException as e:  # noqa: BLE001
                err = f"{type(e).__name__}: {e}"
                files[f"xml/{name}.err"] = (err + "\n").encode()
            xml, log, terr = traced_xml(m, cd)
            if terr != err or (
                xml is not None and xml.encode("utf-8") != files.get(f"xml/{name}.xml")
            ):
                raise SystemExit(
                    f"{name}: the tracing proxy changed the outcome ({terr!r} vs {err!r})"
                )
            traces[shape] = {"tokens": log, "error": err}
        files[f"trace/{m.name.lower()}.json"] = jdump(
            {"writer": writer_name(m), "kind": kind, "shapes": traces}
        ).encode()
    for name, case in rewrite_cases().items():
        files[f"rewrite/{name}.json"] = jdump(case).encode()
    files["MANIFEST.json"] = jdump(
        {
            "python_pptx": pptx.__version__,
            "types": [m.name for m in types],
            "files": len(files),
        }
    ).encode()
    return files


def main(argv=None) -> int:
    check = "--check" in (argv if argv is not None else sys.argv[1:])
    files = derive()
    if check:
        bad = [
            n
            for n, data in files.items()
            if not (OUT / n).exists() or (OUT / n).read_bytes() != data
        ]
        on_disk = {
            p.relative_to(OUT).as_posix()
            for p in OUT.rglob("*")
            if p.is_file() and p != OUT / "templates.json"
        }
        extra = sorted(on_disk - set(files))
        for n in bad + extra:
            print(f"dump_chart_writer_goldens: {n} is stale", file=sys.stderr)
        return 1 if bad or extra else 0
    for n, data in files.items():
        p = OUT / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
