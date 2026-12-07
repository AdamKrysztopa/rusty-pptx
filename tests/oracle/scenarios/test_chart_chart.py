"""`pptx.chart.chart`: `Chart` (style, type, font, plots, series) and `_Plots`.

Probes of python-pptx 1.0.2 (CPython 3.13, 2026-11-22) behind the scenarios:
  `chart_style` removes the old `c:style` and only then validates, so a rejected value leaves
  none (`chart.py:62-66`); `True` is in range and is written as `val="True"`, which the getter
  then cannot read; `font` creates `c:txPr` on its first read and nothing else here creates XML;
  `_Plots` indexes the real tuple of xCharts and a slice builds every plot first
  (`chart.py:270-277`).
"""

# Every closure defined in a loop below is called inside its own iteration.
# ruff: noqa: B023

import builtins
import inspect
import re
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

from tests.oracle.chart_kit import (
    chart,
    embedded_workbooks,
    kids,
    parse_c,
    reopen,
    strip,
    tree,
    xml,
)
from tests.oracle.harness import scenario


class MyInt(int):
    """An int subclass: the integral check accepts it and `str` writes it."""


class BadStr(int):
    def __str__(self):
        raise RuntimeError("str boom")


class Shout(int):
    def __str__(self):
        return "loud"


class Indexed:
    def __init__(self, n):
        self.n = n

    def __index__(self):
        return self.n


class Recorder:
    """A stand-in element that logs every attribute read, call and assignment."""

    def __init__(self, log, path="el", answers=None):
        object.__setattr__(self, "log", log)
        object.__setattr__(self, "path", path)
        object.__setattr__(self, "answers", answers or {})

    def __repr__(self):
        return f"<Recorder {self.path}>"

    def __getattr__(self, name):
        path = f"{self.path}.{name}"
        self.log.append(f"get {path}")
        if path in self.answers:
            return self.answers[path]
        return Recorder(self.log, path, self.answers)

    def __setattr__(self, name, value):
        self.log.append(f"set {self.path}.{name} {type(value).__name__}")

    def __call__(self, *args, **kwargs):
        self.log.append(f"call {self.path} {len(args)} {sorted(kwargs)}")
        path = f"{self.path}()"
        if path in self.answers:
            return self.answers[path]
        return Recorder(self.log, path, self.answers)


STYLE_VALUES = [
    5,
    48,
    1,
    0,
    3,
    49,
    4,
    10**30,
    5,
    -(10**30),
    10**5000,
    2.0,
    "x",
    "5",
    6,
    Decimal(5),
    Indexed(5),
    None,
    None,
    MyInt(7),
    BadStr(8),
    Shout(9),
    9,
    False,
    True,
]


def label_of(value):
    if isinstance(value, int) and not isinstance(value, bool):
        text = int.__repr__(value) if abs(value) < 10**40 else "huge"
        return f"{type(value).__name__}:{text}"
    if isinstance(value, Indexed):
        return f"Indexed:{value.n}"
    return f"{type(value).__name__}:{value}"


def key_label(key):
    return "Indexed" if isinstance(key, Indexed) else f"{key!r:.30}"


def names(value):
    if isinstance(value, list):
        return [type(item).__name__ for item in value]
    return type(value).__name__


def space(m, inner):
    return parse_c(m, f"<c:chartSpace {{ns}}>{inner}</c:chartSpace>")


@scenario
def scn_chart_font_and_style(m, out):
    embedded_workbooks(m)
    Chart = m.imp("chart.chart").Chart
    prs, c = chart(m, "LINE_MARKERS")
    cs = c._chartSpace
    m.record("mro", [k.__name__ for k in type(c).__mro__])
    m.record("style absent", c.chart_style)
    m.record("kids", kids(cs))
    for i, value in enumerate(STYLE_VALUES):
        tag = f"style {i} {label_of(value)}"
        m.attempt(tag + " set", setattr, c, "chart_style", value)
        m.record(tag + " xml", [xml(el) for el in cs.xpath("c:style")])
        m.record(tag + " kids", kids(cs))
        m.attempt(tag + " get", getattr, c, "chart_style")
    m.attempt("style del", delattr, c, "chart_style")
    strip(cs, "style")
    for text in ('val="7"', 'val="x"', "", 'val="-3"', 'val="99999999999999999999"'):
        odd = Chart(space(m, f"<c:style {text}/>"), None)
        m.attempt(f"style read {text}", getattr, odd, "chart_style")

    c.chart_style = 26
    m.record("strip txPr", strip(cs, "txPr"))
    m.record("kids before font", kids(cs))
    font = c.font
    m.record("font type", type(font).__name__)
    m.record("kids after font", kids(cs))
    m.record("txPr", [xml(el) for el in cs.xpath("c:txPr")])
    m.record("font size", font.size)
    m.record("font identity", font is c.font)
    m.record("kids after second font", kids(cs))
    font.size = m.imp("util").Pt(12)
    font.bold = True
    m.record("txPr edited", [xml(el) for el in cs.xpath("c:txPr")])
    m.attempt("font assign", setattr, c, "font", 1)
    m.record("font kept", c.font is font)

    m.record("plots identity", c.plots is c.plots)
    m.record("series identity", c.series is c.series)
    m.record("plots type", type(c.plots).__name__)
    m.record("series type", type(c.series).__name__)
    m.attempt("plots assign", setattr, c, "plots", 1)
    m.attempt("series assign", setattr, c, "series", 1)
    m.relate("chart vs same", c, Chart(cs, c.part))
    m.relate("chart vs other element", c, Chart(space(m, ""), c.part))
    m.attempt("hash", hash, c)
    m.record("part chart", c.part.chart is c.part.chart)
    prs2 = reopen(m, prs, out, "font_style")
    c2 = prs2.slides[0].shapes[0].chart
    m.record("reopen style", c2.chart_style)
    m.record("reopen size", c2.font.size)
    m.record("reopen kids", kids(c2._chartSpace))

    _prs3, c3 = chart(m, "COLUMN_CLUSTERED")
    m.record("existing size", c3.font.size)
    m.record("existing txPr", [xml(el) for el in c3._chartSpace.xpath("c:txPr")])

    for label, inner in (
        ("no txPr", ""),
        ("txPr without p", "<c:txPr><a:bodyPr/></c:txPr>"),
        ("txPr bare p", "<c:txPr><a:bodyPr/><a:p/></c:txPr>"),
        (
            "two p",
            (
                "<c:txPr><a:bodyPr/><a:p><a:pPr><a:defRPr sz='900'/></a:pPr></a:p>"
                "<a:p/></c:txPr>"
            ),
        ),
    ):
        el = space(m, inner)
        proxy = Chart(el, None)
        m.attempt(f"{label} font", lambda: type(proxy.font).__name__)
        m.record(f"{label} xml", xml(el))
        m.attempt(f"{label} font again", lambda: proxy.font.size)

    for label, inner in (
        ("empty space", ""),
        ("chart without plotArea", "<c:chart/>"),
        ("empty plotArea", "<c:chart><c:plotArea/></c:chart>"),
    ):
        el = space(m, inner)
        proxy = Chart(el, None)
        m.attempt(f"{label} style", getattr, proxy, "chart_style")
        m.attempt(f"{label} plots", lambda: len(proxy.plots))
        m.attempt(f"{label} series", lambda: len(proxy.series))
        m.attempt(f"{label} chart_type", getattr, proxy, "chart_type")
        m.record(f"{label} xml", xml(el))
    return c.chart_style


MEMBERS = ("chart_style", "chart_type", "font", "plots", "series")


@scenario
def scn_chart_foreign_elements(m, out):
    """The members over an element that is not one of the library's: the upstream statements, in
    order, on whatever object was given."""
    Chart = m.imp("chart.chart").Chart
    for stand_in in (None, object(), 3):
        for name in MEMBERS:
            m.attempt(
                f"{type(stand_in).__name__} {name}",
                lambda: type(getattr(Chart(stand_in, None), name)).__name__,
            )
        for value in (None, 5):
            m.attempt(
                f"{type(stand_in).__name__} style={value}",
                setattr,
                Chart(stand_in, None),
                "chart_style",
                value,
            )
    for name in MEMBERS:
        log = []
        proxy = Chart(Recorder(log), None)
        m.attempt(f"rec {name}", lambda: type(getattr(proxy, name)).__name__)
        m.record(f"rec {name} log", log)
    for value in (None, 5, "x"):
        log = []
        proxy = Chart(Recorder(log), None)
        m.attempt(f"rec style={value}", setattr, proxy, "chart_style", value)
        m.record(f"rec style={value} log", log)
    log = []
    none_style = Chart(Recorder(log, answers={"el.style": None}), None)
    m.record("rec style none", none_style.chart_style)

    class Swapped(Chart):
        @property
        def _chartSpace(self):
            m.record("_chartSpace read", True)
            return space(m, "<c:style val='11'/><c:chart><c:plotArea/></c:chart>")

        @_chartSpace.setter
        def _chartSpace(self, value):
            m.record("_chartSpace set", type(value).__name__)

    swapped = Swapped(None, None)
    m.record("swapped style", swapped.chart_style)
    m.record("swapped plots", len(swapped.plots))
    m.record("swapped series", len(swapped.series))
    m.record("swapped font", type(swapped.font).__name__)

    for label, args, kwargs in (
        ("none", (), {}),
        ("one", (None,), {}),
        ("three", (None, None, None), {}),
        ("kw", (), {"chartSpace": None, "chart_part": None}),
        ("bad kw", (None,), {"part": None}),
        ("twice", (None, None), {"chartSpace": None}),
    ):
        m.attempt(f"Chart {label}", lambda: type(Chart(*args, **kwargs)).__name__)
    return len(MEMBERS)


@scenario
def scn_chart_type_through_self(m, out):
    """`chart_type` is `PlotTypeInspector.chart_type(self.plots[0])`, and each class a member
    builds is the module's global at call time."""
    embedded_workbooks(m)
    mod = m.imp("chart.chart")
    Chart = mod.Chart
    _prs, c = chart(m, "COLUMN_CLUSTERED")
    m.record("chart_type", c.chart_type)
    m.attempt("chart_type assign", setattr, c, "chart_type", 1)

    def with_plots(plots):
        class Sub(Chart):
            @property
            def plots(self):
                return plots

        return Sub(c._chartSpace, c.part)

    for label, plots in (
        ("str", ["zz"]),
        ("empty", []),
        ("dict", {0: 1.5}),
        ("none", None),
        ("real", c.plots),
        ("string", "ab"),
    ):
        m.attempt(f"plots {label}", getattr, with_plots(plots), "chart_type")
    empty = Chart(space(m, "<c:chart><c:plotArea/></c:chart>"), None)
    m.attempt("no plot", getattr, empty, "chart_type")

    saved = {
        name: getattr(mod, name)
        for name in (
            "PlotTypeInspector",
            "_Plots",
            "PlotFactory",
            "SeriesCollection",
            "Font",
        )
    }
    try:

        class Inspector:
            @classmethod
            def chart_type(cls, plot):
                return ["inspected", type(plot).__name__]

        mod.PlotTypeInspector = Inspector
        m.record("patched inspector", c.chart_type)
        mod.PlotFactory = lambda x, ch: ["made", x.tag.split("}")[1], ch is not None]
        m.record("patched factory", c.plots[0])
        m.record("patched factory slice", c.plots[:])
        mod._Plots = lambda area, ch: ["plots", area.tag.split("}")[1]]
        m.record("patched _Plots", Chart(c._chartSpace, c.part).plots)
        mod.SeriesCollection = lambda area: ["series", area.tag.split("}")[1]]
        m.record("patched series", Chart(c._chartSpace, c.part).series)
        mod.Font = lambda rpr: ["font", rpr.tag.split("}")[1]]
        m.record("patched font", Chart(c._chartSpace, c.part).font)
    finally:
        for name, value in saved.items():
            setattr(mod, name, value)
    return c.chart_type


KEYS = [
    0,
    -1,
    1,
    -2,
    True,
    False,
    10**30,
    -(10**30),
    1.0,
    "a",
    None,
    Indexed(0),
    slice(0, 1),
    slice(None),
    slice(None, None, -1),
    slice(0, 0),
    slice(1, 5),
    slice(0, None, 0),
    slice("a", None),
    (0, 1),
]


@scenario
def scn_plots_indexing(m, out):
    embedded_workbooks(m)
    mod = m.imp("chart.chart")
    Chart, Plots = mod.Chart, mod._Plots
    _prs, c = chart(m, "BAR_CLUSTERED")
    two = Chart(
        space(
            m,
            "<c:chart><c:plotArea><c:layout/><c:barChart/><c:valAx/><c:lineChart/>"
            "</c:plotArea></c:chart>",
        ),
        None,
    )
    mixed = Chart(
        space(
            m,
            "<c:chart><c:plotArea><c:barChart/><c:surfaceChart/></c:plotArea></c:chart>",
        ),
        None,
    )
    none = Chart(space(m, "<c:chart><c:plotArea/></c:chart>"), None)
    for label, proxy in (("real", c), ("two", two), ("mixed", mixed), ("none", none)):
        plots = proxy.plots
        m.attempt(f"{label} len", len, plots)
        for key in KEYS:
            m.attempt(f"{label} [{key_label(key)}]", lambda: names(plots[key]))
        m.attempt(f"{label} iter", lambda: [type(p).__name__ for p in plots])
        m.attempt(
            f"{label} reversed", lambda: [type(p).__name__ for p in reversed(plots)]
        )
        m.attempt(f"{label} bool", bool, plots)
    plots = c.plots
    first = plots[0]
    m.record("new each read", plots[0] is plots[0])
    m.relate("plot vs plot", plots[0], plots[0])
    m.record("same plot hash", hash(first) == hash(first))
    m.record("chart held", first.chart is c)
    m.record("slice chart held", plots[:1][0].chart is c)
    m.record("contains", first in plots)
    m.attempt("index", plots.index, first)
    m.record("count", plots.count(first))
    m.relate("plots vs plots", plots, Plots(c._chartSpace.chart.plotArea, c))
    m.record("mro", [k.__name__ for k in Plots.__mro__])
    m.record("sorted attributes", sorted(vars(plots)))

    for stand_in in (None, object()):
        proxy = Plots(stand_in, None)
        m.attempt(f"{type(stand_in).__name__} [0]", lambda: proxy[0])
        m.attempt(f"{type(stand_in).__name__} [:]", lambda: proxy[:])
        m.attempt(f"{type(stand_in).__name__} len", len, proxy)

    class Area:
        def __init__(self, x):
            self.x = x

        @property
        def xCharts(self):
            m.record("xCharts read", True)
            return self.x

    bar = parse_c(m, "<c:barChart {ns}/>")
    for label, value in (
        ("list", [bar]),
        ("str", "ab"),
        ("dict", {0: bar}),
        ("int", 4),
    ):
        proxy = Plots(Area(value), "the chart")
        m.attempt(
            f"area {label} [0]", lambda: [type(proxy[0]).__name__, proxy[0].chart]
        )
        m.attempt(f"area {label} [:]", lambda: names(proxy[:]))
        m.attempt(f"area {label} len", len, proxy)

    for label, args, kwargs in (
        ("none", (), {}),
        ("one", (None,), {}),
        ("three", (None, None, None), {}),
        ("kw", (), {"plotArea": None, "chart": None}),
        ("bad kw", (None,), {"area": None}),
    ):
        m.attempt(f"_Plots {label}", lambda: type(Plots(*args, **kwargs)).__name__)
    return len(c.plots)


def shown(value):
    """A read's outcome as the names it shows: an element's tag, a proxy's type."""
    if value is None or isinstance(value, (bool, int, str, list)):
        return value
    tag = getattr(value, "tag", None)
    if isinstance(tag, str):
        return tag.split("}")[-1]
    return type(value).__name__


def watched(cls, names, answers, log):
    """A subclass of `cls` whose reads of `names` are logged and answered from `answers`, a
    different object on each read."""
    counts = {}

    class Watched(cls):
        def __getattribute__(self, name):
            if name in names:
                log.append(name)
                if name in answers:
                    counts[name] = counts.get(name, 0) + 1
                    given = answers[name]
                    return given[(counts[name] - 1) % len(given)]
            return super().__getattribute__(name)

    return Watched


@scenario
def scn_chart_self_reads(m, out):
    """Every attribute a `Chart` or `_Plots` member reads through `self`, in order, with an
    answer that changes from one read to the next."""
    mod = m.imp("chart.chart")
    names = {"_chartSpace", "plots", "_plotArea", "_chart", "_element", "part"}

    def spaces():
        return [
            space(
                m,
                f"<c:style val='{n}'/><c:chart><c:plotArea><c:{tag}/></c:plotArea></c:chart>",
            )
            for n, tag in ((3, "pieChart"), (4, "areaChart"), (5, "doughnutChart"))
        ]

    for member in ("chart_style", "font", "plots", "series"):
        log, answers = [], spaces()
        cls = watched(mod.Chart, names, {"_chartSpace": answers}, log)
        proxy = cls(answers[0], "part")
        log.clear()
        m.attempt(f"{member}", lambda: shown(getattr(proxy, member)))
        m.record(f"{member} reads", log)
        m.record(f"{member} xml", [xml(el) for el in answers])
    for value in (9, None, 0):
        log, answers = [], spaces()
        cls = watched(mod.Chart, names, {"_chartSpace": answers}, log)
        proxy = cls(answers[0], "part")
        log.clear()
        m.attempt(f"style={value}", setattr, proxy, "chart_style", value)
        m.record(f"style={value} reads", log)
        m.record(f"style={value} xml", [xml(el) for el in answers])
    log, answers = [], spaces()
    cls = watched(mod.Chart, names, {"_chartSpace": answers}, log)
    proxy = cls(answers[0], "part")
    log.clear()
    m.attempt("chart_type", lambda: proxy.chart_type)
    m.attempt("chart_type again", lambda: proxy.chart_type)
    m.record("chart_type reads", log)

    areas = [el.xpath(".//c:plotArea")[0] for el in spaces()]
    for label, key in (("one", 0), ("slice", slice(None)), ("past", 1)):
        log = []
        cls = watched(
            mod._Plots, names, {"_plotArea": areas, "_chart": ["a", "b", "c"]}, log
        )
        plots = cls(areas[0], "c")
        log.clear()
        m.attempt(
            f"plots {label}",
            lambda: [
                [type(p).__name__, p.chart]
                for p in (plots[key] if isinstance(key, slice) else [plots[key]])
            ],
        )
        m.attempt(f"plots {label} len", len, plots)
        m.record(f"plots {label} reads", log)
    return 1


@scenario
def scn_chart_other_elements(m, out):
    """`Chart` and `_Plots` over elements of other classes, those that have the member they read
    included."""
    mod = m.imp("chart.chart")
    texts = {
        "valAx": "<c:valAx {ns}/>",
        "chart": "<c:chart {ns}><c:plotArea><c:barChart/></c:plotArea></c:chart>",
        "plotArea": "<c:plotArea {ns}><c:barChart/></c:plotArea>",
        "dLbls": "<c:dLbls {ns}/>",
        "ser": "<c:ser {ns}/>",
        "barChart": "<c:barChart {ns}/>",
        "tc": "<a:tc {ns}/>",
        "unknown": "<c:nothing {ns}/>",
    }
    for label, text in texts.items():
        for name in MEMBERS:
            el = parse_c(m, text)
            m.attempt(
                f"Chart {label} {name}",
                lambda: shown(getattr(mod.Chart(el, None), name)),
            )
            m.record(f"Chart {label} {name} xml", tree(el))
        for value in (None, 7, 0):
            el = parse_c(m, text)
            m.attempt(
                f"Chart {label} style={value}",
                setattr,
                mod.Chart(el, None),
                "chart_style",
                value,
            )
            m.record(f"Chart {label} style={value} xml", tree(el))
        el = parse_c(m, text)
        plots = mod._Plots(el, None)
        m.attempt(f"_Plots {label} len", len, plots)
        m.attempt(f"_Plots {label} [0]", lambda: type(plots[0]).__name__)
        m.attempt(f"_Plots {label} [:]", lambda: names(plots[:]))
    return len(texts)


@scenario
def scn_chart_constructor_looked_up_first(m, out):
    """The class a member builds is looked up where upstream's statement looks it up: before the
    argument for `series`, after the element for `plots` and `font`."""
    mod = m.imp("chart.chart")
    for member, name in (
        ("series", "SeriesCollection"),
        ("plots", "_Plots"),
        ("font", "Font"),
    ):
        saved = getattr(mod, name)
        try:
            setattr(mod, name, lambda *args: "original")

            held = space(m, "<c:chart><c:plotArea/></c:chart>")

            def read(self, name=name, element=held):
                setattr(mod, name, lambda *args: "replacement")
                return element

            cls = type(
                "Watched",
                (mod.Chart,),
                {"_chartSpace": property(read, lambda self, value: None)},
            )
            m.attempt(member, getattr, cls(None, None), member)
        finally:
            setattr(mod, name, saved)
    return 1


FLAGS = (True, False, 1, 0, "x", "", None, [], [0], 0.0, Decimal(0), b"")
ACCESS = (
    "category_axis",
    "chart_title",
    "has_legend",
    "has_title",
    "legend",
    "value_axis",
)
TITLE_ACCESS = ("format", "has_text_frame", "text_frame")
AXIS = "<c:{0}Ax><c:axId val='{1}'/></c:{0}Ax>"


class Boom:
    def __bool__(self):
        raise RuntimeError("bool boom")


def chart_xml(c):
    """`c:chart` without the plot area, which no title or legend member changes."""
    element = c._chartSpace.xpath("c:chart")[0]
    return re.sub(
        r"<c:plotArea>.*</c:plotArea>", "[plotArea]", xml(element), flags=re.DOTALL
    )


def axis_id(value):
    return [str(v) for v in value._element.xpath("c:axId/@val")]


def axis(value):
    return [type(value).__name__, len(axis_id(value))]


def shown_access(value):
    if value is None or isinstance(value, bool):
        return value
    return type(value).__name__


def axes_space(m, axes):
    body = "".join(AXIS.format(*pair) for pair in axes)
    return space(m, f"<c:chart><c:plotArea>{body}</c:plotArea></c:chart>")


def date_chart(m):
    data = m.imp("chart.data").CategoryChartData()
    data.categories = [date(2020, 1, 1), date(2020, 1, 2)]
    data.add_series("s", (1, 2))
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    kind = m.imp("enum.chart").XL_CHART_TYPE.LINE
    return slide.shapes.add_chart(kind, 0, 0, 9, 9, data).chart


@scenario
def scn_titles(m, out):
    """The chart's title, legend and axes, and the members of `ChartTitle`."""
    embedded_workbooks(m)
    mod = m.imp("chart.chart")
    prs, c = chart(m, "COLUMN_CLUSTERED")
    m.record("has_title fresh", c.has_title)
    m.record("has_legend fresh", c.has_legend)
    m.record("legend fresh", c.legend)
    m.record("fresh", chart_xml(c))
    for flag in FLAGS:
        m.attempt(f"has_title={flag!r}", setattr, c, "has_title", flag)
        m.record(f"has_title={flag!r} then", [c.has_title, chart_xml(c)])
    c.has_title = True
    c.has_title = 1
    m.record("title kept on True", chart_xml(c))
    m.attempt("has_title=Boom", setattr, c, "has_title", Boom())
    m.record("has_title=Boom then", chart_xml(c))
    c.has_title = False
    m.attempt("has_title=Boom absent", setattr, c, "has_title", Boom())
    m.record("has_title=Boom absent then", chart_xml(c))
    m.attempt("has_title del", delattr, c, "has_title")

    title = c.chart_title
    m.record("created on read", [c.has_title, chart_xml(c)])
    m.record("title type", type(title).__name__)
    m.record("title mro", [k.__name__ for k in type(title).__mro__])
    m.record("title fresh proxy", title is c.chart_title)
    m.relate("title vs again", title, c.chart_title)
    m.relate("title vs other chart's", title, chart(m, "PIE", series=1)[1].chart_title)
    m.attempt("title hash", hash, title)
    m.attempt("chart_title set", setattr, c, "chart_title", title)
    m.record("_title is _element", title._title is title._element)

    shape = title.format
    m.record(
        "format",
        [type(shape).__name__, shape is title.format, "format" in vars(title)],
    )
    m.record("format element", shape._element is title._title)
    m.record("format creates nothing", chart_xml(c))
    m.attempt("format set", setattr, title, "format", shape)
    m.attempt("format del", delattr, title, "format")
    m.record("format kept", title.format is shape)

    m.record("has_text_frame fresh", title.has_text_frame)
    frame = title.text_frame
    m.record("text_frame", [type(frame).__name__, frame is title.text_frame])
    m.record("text_frame parent", frame._parent is title)
    m.attempt("text_frame part", getattr, frame, "part")
    m.record("text_frame creates", [title.has_text_frame, chart_xml(c)])
    frame.text = "Revenue"
    m.record("text_frame text", [title.text_frame.text, chart_xml(c)])
    title.has_text_frame = "x"
    m.record("text kept on True", chart_xml(c))
    for flag in FLAGS:
        m.attempt(f"has_text_frame={flag!r}", setattr, title, "has_text_frame", flag)
        m.record(f"has_text_frame={flag!r} then", [title.has_text_frame, chart_xml(c)])
    title.has_text_frame = True
    m.attempt("has_text_frame=Boom", setattr, title, "has_text_frame", Boom())
    m.record("has_text_frame=Boom then", chart_xml(c))
    title.has_text_frame = False
    m.attempt("has_text_frame=Boom absent", setattr, title, "has_text_frame", Boom())
    m.record("has_text_frame=Boom absent then", chart_xml(c))
    for name in ("has_text_frame", "text_frame"):
        m.attempt(f"{name} del", delattr, title, name)
    m.attempt("text_frame set", setattr, title, "text_frame", None)

    for label, inner in (
        ("empty", ""),
        ("tx only", "<c:tx/><c:overlay val='1'/>"),
        ("strRef", "<c:tx><c:strRef><c:f>A1</c:f></c:strRef></c:tx><c:layout/>"),
        (
            "strRef and rich",
            "<c:tx><c:strRef><c:f>A1</c:f></c:strRef><c:rich><a:p/></c:rich></c:tx>",
        ),
        ("two tx", "<c:tx/><c:tx><c:rich><a:p/></c:rich></c:tx>"),
        ("rich outside tx", "<c:rich/><c:layout/>"),
    ):
        for step in ("has", "on", "off", "frame"):
            el = parse_c(m, f"<c:title {{ns}}>{inner}</c:title>")
            bare = mod.ChartTitle(el)
            if step == "has":
                m.attempt(f"{label} has", getattr, bare, "has_text_frame")
            elif step == "frame":
                m.attempt(f"{label} frame", lambda: type(bare.text_frame).__name__)
            else:
                m.attempt(
                    f"{label} {step}", setattr, bare, "has_text_frame", step == "on"
                )
            m.record(f"{label} {step} xml", xml(el))

    c.has_title = False
    for flag in FLAGS:
        m.attempt(f"has_legend={flag!r}", setattr, c, "has_legend", flag)
        m.record(
            f"has_legend={flag!r} then",
            [c.has_legend, type(c.legend).__name__, chart_xml(c)],
        )
    c.has_legend = True
    first = c.legend
    m.record("legend fresh proxy", first is c.legend)
    m.record("legend element", first._element is c.legend._element)
    m.relate("legend vs again", first, c.legend)
    first.include_in_layout = False
    c.has_legend = 1
    m.record("legend kept on True", chart_xml(c))
    m.attempt("has_legend=Boom", setattr, c, "has_legend", Boom())
    m.record("has_legend=Boom then", chart_xml(c))
    m.attempt("has_legend del", delattr, c, "has_legend")
    m.attempt("legend set", setattr, c, "legend", None)

    category, value = c.category_axis, c.value_axis
    m.record("bar axes", [axis(category), axis(value)])
    m.record("axis fresh proxy", [category is c.category_axis, value is c.value_axis])
    m.record(
        "axis element",
        [
            category._element is c.category_axis._element,
            value._element is c.value_axis._element,
        ],
    )
    m.record("axes create nothing", [chart_xml(c), kids(c._chartSpace)])
    m.attempt("category_axis set", setattr, c, "category_axis", category)
    m.attempt("value_axis set", setattr, c, "value_axis", value)

    c.has_title = True
    c.chart_title.text_frame.text = "Saved"
    c.has_legend = True
    again = reopen(m, prs, out, "titles").slides[0].shapes[0].chart
    m.record(
        "reopened",
        [
            again.has_title,
            again.chart_title.has_text_frame,
            again.chart_title.text_frame.text,
            again.has_legend,
            axis(again.category_axis),
            axis(again.value_axis),
            chart_xml(again),
        ],
    )

    for kind in ("PIE", "DOUGHNUT"):
        _prs, none = chart(m, kind, series=1)
        m.record(f"{kind} legend", none.has_legend)
        m.attempt(f"{kind} category_axis", getattr, none, "category_axis")
        m.attempt(f"{kind} value_axis", getattr, none, "value_axis")
    for kind in ("XY_SCATTER", "BUBBLE", "BAR_CLUSTERED", "RADAR", "AREA"):
        _prs, other = chart(m, kind)
        first_val = [
            str(v)
            for el in other._chartSpace.valAx_lst[:1]
            for v in el.xpath("c:axId/@val")
        ]
        m.record(
            f"{kind} axes",
            [
                type(other.category_axis).__name__,
                type(other.value_axis).__name__,
                other.category_axis._element is other.value_axis._element,
                len(other._chartSpace.valAx_lst),
                axis_id(other.category_axis) == first_val,
                other.value_axis._element is other._chartSpace.valAx_lst[-1],
            ],
        )
    dated = date_chart(m)
    m.record(
        "date axes",
        [type(dated.category_axis).__name__, type(dated.value_axis).__name__],
    )

    for label, axes in (
        ("none", ()),
        ("val", (("val", 1),)),
        ("two val", (("val", 1), ("val", 2))),
        ("three val", (("val", 1), ("val", 2), ("val", 3))),
        ("date before cat", (("date", 1), ("cat", 2))),
        ("val before date", (("val", 1), ("date", 2), ("date", 3))),
        ("two cat", (("cat", 1), ("cat", 2), ("val", 3))),
        ("ser only", (("ser", 1),)),
    ):
        el = axes_space(m, axes)
        proxy = mod.Chart(el, None)
        for name in ("category_axis", "value_axis"):
            m.attempt(
                f"{label} {name}",
                lambda: [
                    type(getattr(proxy, name)).__name__,
                    axis_id(getattr(proxy, name)),
                ],
            )
        m.record(f"{label} xml", xml(el))

    for label, inner in (
        ("empty space", ""),
        ("chart without plotArea", "<c:chart/>"),
        ("axes outside plotArea", "<c:chart><c:valAx/><c:plotArea/></c:chart>"),
    ):
        for name in ACCESS:
            el = space(m, inner)
            proxy = mod.Chart(el, None)
            m.attempt(f"{label} {name}", lambda: shown_access(getattr(proxy, name)))
            m.record(f"{label} {name} xml", xml(el))
        for name in ("has_title", "has_legend"):
            for flag in (True, False):
                el = space(m, inner)
                m.attempt(
                    f"{label} {name}={flag}", setattr, mod.Chart(el, None), name, flag
                )
                m.record(f"{label} {name}={flag} xml", xml(el))

    for label, text in (
        ("chart", "<c:chart {ns}><c:plotArea><c:valAx/></c:plotArea></c:chart>"),
        ("plotArea", "<c:plotArea {ns}><c:valAx/></c:plotArea>"),
        ("legend", "<c:legend {ns}/>"),
        ("title", "<c:title {ns}/>"),
        ("tx", "<c:tx {ns}/>"),
        ("unknown", "<c:nothing {ns}/>"),
    ):
        for name in ACCESS:
            el = parse_c(m, text)
            proxy = mod.Chart(el, None)
            m.attempt(f"on {label} {name}", lambda: shown_access(getattr(proxy, name)))
            m.record(f"on {label} {name} xml", tree(el))
        for name in ("has_title", "has_legend"):
            for flag in (True, False):
                el = parse_c(m, text)
                m.attempt(
                    f"on {label} {name}={flag}",
                    setattr,
                    mod.Chart(el, None),
                    name,
                    flag,
                )
                m.record(f"on {label} {name}={flag} xml", tree(el))
        for name in TITLE_ACCESS:
            el = parse_c(m, text)
            proxy = mod.ChartTitle(el)
            m.attempt(
                f"title on {label} {name}",
                lambda: shown_access(getattr(proxy, name)),
            )
            m.record(f"title on {label} {name} xml", tree(el))
        for flag in (True, False):
            el = parse_c(m, text)
            m.attempt(
                f"title on {label} tf={flag}",
                setattr,
                mod.ChartTitle(el),
                "has_text_frame",
                flag,
            )
            m.record(f"title on {label} tf={flag} xml", tree(el))
    return c.has_title


class Listed(list):
    """A list that logs what is asked of it."""

    def __init__(self, log, name, items=()):
        super().__init__(items)
        self.log, self.name = log, name

    def __bool__(self):
        self.log.append(f"bool {self.name}")
        return list.__len__(self) > 0

    def __len__(self):
        self.log.append(f"len {self.name}")
        return list.__len__(self)

    def __getitem__(self, index):
        self.log.append(f"item {self.name} {index!r}")
        return super().__getitem__(index)


class Flag:
    def __init__(self, log, answer):
        self.log, self.answer = log, answer

    def __bool__(self):
        self.log.append(f"bool flag {self.answer}")
        return self.answer


BUILT = (
    "CategoryAxis",
    "ChartFormat",
    "ChartTitle",
    "DateAxis",
    "Legend",
    "TextFrame",
    "ValueAxis",
)


def logging_classes(log):
    """Stand-ins for the classes the members build, each logging what it was given."""

    def stand_in(name):
        def make(*args):
            given = [a if isinstance(a, str) else type(a).__name__ for a in args]
            log.append(f"build {name} {given}")
            return name

        return make

    return {name: stand_in(name) for name in BUILT}


@contextmanager
def replaced(mod, names):
    saved = {name: getattr(mod, name) for name in names}
    try:
        for name, value in names.items():
            setattr(mod, name, value)
        yield saved
    finally:
        for name, value in saved.items():
            setattr(mod, name, value)


@scenario
def scn_titles_foreign_elements(m, out):
    """The members over stored objects that are not the library's elements: upstream's
    statements, in order, on whatever object was given."""
    mod = m.imp("chart.chart")
    chart_cls, title_cls = mod.Chart, mod.ChartTitle
    for stand_in in (None, object(), 3):
        kind = type(stand_in).__name__
        for name in ACCESS:
            m.attempt(
                f"{kind} {name}",
                lambda: shown_access(getattr(chart_cls(stand_in, None), name)),
            )
        for name in TITLE_ACCESS:
            m.attempt(
                f"{kind} title {name}",
                lambda: shown_access(getattr(title_cls(stand_in), name)),
            )
        for flag in (True, False):
            for name in ("has_title", "has_legend"):
                m.attempt(
                    f"{kind} {name}={flag}",
                    setattr,
                    chart_cls(stand_in, None),
                    name,
                    flag,
                )
            m.attempt(
                f"{kind} has_text_frame={flag}",
                setattr,
                title_cls(stand_in),
                "has_text_frame",
                flag,
            )

    log = []

    def recorder(answers=None, path="el"):
        return Recorder(log, path, answers)

    def titled(element):
        # `ChartTitle.__init__` names its own class, which is replaced below.
        with replaced(mod, {"ChartTitle": title_cls}):
            return title_cls(element)

    with replaced(mod, logging_classes(log)):
        for name in ACCESS:
            log.clear()
            m.attempt(
                f"recorder {name}",
                lambda: shown_access(getattr(chart_cls(recorder(), None), name)),
            )
            m.record(f"recorder {name} log", list(log))
        for name in TITLE_ACCESS:
            log.clear()
            m.attempt(
                f"recorder title {name}",
                lambda: shown_access(getattr(titled(recorder()), name)),
            )
            m.record(f"recorder title {name} log", list(log))
        for answer in (True, False):
            for name in ("has_title", "has_legend"):
                log.clear()
                m.attempt(
                    f"recorder {name}={answer}",
                    setattr,
                    chart_cls(recorder(), None),
                    name,
                    Flag(log, answer),
                )
                m.record(f"recorder {name}={answer} log", list(log))
            log.clear()
            m.attempt(
                f"recorder has_text_frame={answer}",
                setattr,
                titled(recorder()),
                "has_text_frame",
                Flag(log, answer),
            )
            m.record(f"recorder has_text_frame={answer} log", list(log))
        for name in ("has_title", "has_legend"):
            log.clear()
            m.attempt(
                f"recorder {name}=Boom",
                setattr,
                chart_cls(recorder(), None),
                name,
                Boom(),
            )
            m.record(f"recorder {name}=Boom log", list(log))
        # Which of the element read and the truth test fails first.
        for name in ("has_title", "has_legend"):
            m.attempt(
                f"no element, Boom {name}",
                setattr,
                chart_cls(object(), None),
                name,
                Boom(),
            )
        m.attempt(
            "no element, Boom has_text_frame",
            setattr,
            titled(object()),
            "has_text_frame",
            Boom(),
        )
        for label, answers in (
            ("chart None", {"el.chart": None}),
            ("absent", {"el.chart.title": None, "el.chart.legend": None}),
            ("no rich", {"el.tx_rich": None}),
        ):
            for name in ("has_title", "has_legend", "legend"):
                log.clear()
                m.attempt(
                    f"{label} {name}",
                    lambda: shown_access(
                        getattr(chart_cls(recorder(answers), None), name)
                    ),
                )
                m.record(f"{label} {name} log", list(log))
            log.clear()
            m.attempt(
                f"{label} has_text_frame",
                getattr,
                titled(recorder(answers)),
                "has_text_frame",
            )
            m.record(f"{label} has_text_frame log", list(log))

        for cats, dates, vals in (
            ((), (), ()),
            (("c0", "c1"), ("d0",), ("v0",)),
            ((), ("d0", "d1"), ("v0",)),
            ((), (), ("v0",)),
            ((), (), ("v0", "v1")),
            ((), (), ("v0", "v1", "v2")),
        ):
            for name in ("category_axis", "value_axis"):
                log.clear()
                answers = {
                    "el.catAx_lst": Listed(log, "cat", cats),
                    "el.dateAx_lst": Listed(log, "date", dates),
                    "el.valAx_lst": Listed(log, "val", vals),
                }
                label = f"lists {len(cats)}{len(dates)}{len(vals)} {name}"
                m.attempt(label, getattr, chart_cls(recorder(answers), None), name)
                m.record(label + " log", list(log))

        # `chart_title` asks `_element`, every other member `_chartSpace`.
        for name in ACCESS:
            log.clear()
            proxy = chart_cls(recorder(path="space"), None)
            proxy._element = recorder(path="other")
            m.attempt(f"split {name}", lambda: shown_access(getattr(proxy, name)))
            m.record(f"split {name} log", list(log))
    return 1


@scenario
def scn_titles_self_reads(m, out):
    """Every attribute a member reads through `self`, in order, with an answer that changes
    from one read to the next."""
    mod = m.imp("chart.chart")
    names = {"_chartSpace", "_element", "_title", "part"}
    shapes = (
        ((("date", 1),), (("date", 2),), (("val", 3),)),
        ((("date", 1),), (("val", 2),), (("val", 3), ("val", 4))),
        ((("val", 1),), (("val", 2),), (("cat", 3),)),
        ((("cat", 1),), (("val", 2),), (("val", 3),)),
    )
    for n, shape in enumerate(shapes):
        for name in ACCESS:
            log = []
            answers = [axes_space(m, axes) for axes in shape]
            elements = [axes_space(m, axes) for axes in ((("cat", 9),), (), ())]
            cls = watched(
                mod.Chart, names, {"_chartSpace": answers, "_element": elements}, log
            )
            proxy = cls(answers[0], "part")
            log.clear()
            m.attempt(f"{n} {name}", lambda: shown_access(getattr(proxy, name)))
            m.record(f"{n} {name} reads", log)
            m.record(f"{n} {name} xml", [xml(el) for el in answers + elements])
        for name in ("has_title", "has_legend"):
            for flag in (True, False):
                log = []
                answers = [axes_space(m, axes) for axes in shape]
                cls = watched(mod.Chart, names, {"_chartSpace": answers}, log)
                proxy = cls(answers[0], "part")
                log.clear()
                m.attempt(f"{n} {name}={flag}", setattr, proxy, name, flag)
                m.record(f"{n} {name}={flag} reads", log)
                m.record(f"{n} {name}={flag} xml", [xml(el) for el in answers])

    def titles():
        return [
            parse_c(m, f"<c:title {{ns}}>{inner}</c:title>")
            for inner in ("", "<c:tx><c:rich/></c:tx>", "<c:layout/>")
        ]

    for name in TITLE_ACCESS:
        log, answers = [], titles()
        cls = watched(mod.ChartTitle, names, {"_title": answers}, log)
        proxy = cls(answers[0])
        log.clear()
        m.attempt(f"title {name}", lambda: shown_access(getattr(proxy, name)))
        m.attempt(f"title {name} again", lambda: shown_access(getattr(proxy, name)))
        m.record(f"title {name} reads", log)
        m.record(f"title {name} xml", [xml(el) for el in answers])
    for flag in (True, False):
        log, answers = [], titles()
        cls = watched(mod.ChartTitle, names, {"_title": answers}, log)
        proxy = cls(answers[0])
        log.clear()
        m.attempt(f"title tf={flag}", setattr, proxy, "has_text_frame", flag)
        m.attempt(f"title tf={flag} again", setattr, proxy, "has_text_frame", flag)
        m.record(f"title tf={flag} reads", log)
        m.record(f"title tf={flag} xml", [xml(el) for el in answers])
    return 1


@scenario
def scn_titles_replaced_element_methods(m, out):
    """An element method assigned on the element object is the one a member calls, on the
    element the member holds and on a child that element hands back. What an element's own
    native method calls on itself is the element layer's, not a member's."""
    mod = m.imp("chart.chart")
    log = []

    def spy(element, name):
        original = getattr(element, name)

        def call(*args, **kwargs):
            log.append(f"{name} {len(args)} {sorted(kwargs)}")
            return original(*args, **kwargs)

        setattr(element, name, call)

    def fresh(inner=""):
        el = space(m, f"<c:chart>{inner}<c:plotArea/></c:chart>")
        return el, el.xpath("c:chart")[0]

    for target in ("space", "chart"):
        el, inner = fresh()
        spy(el if target == "space" else inner, "get_or_add_title")
        log.clear()
        m.attempt(
            f"chart_title {target}",
            lambda: type(mod.Chart(el, None).chart_title).__name__,
        )
        m.record(f"chart_title {target} log", list(log))
        m.record(f"chart_title {target} xml", xml(el))
    for name in ("get_or_add_title", "_remove_title", "get_or_add_autoTitleDeleted"):
        for flag in (True, False):
            el, inner = fresh("<c:title/>")
            spy(inner, name)
            log.clear()
            proxy = mod.Chart(el, None)
            m.attempt(f"has_title={flag} {name}", setattr, proxy, "has_title", flag)
            m.record(f"has_title={flag} {name} log", list(log))
            m.record(f"has_title={flag} {name} xml", xml(el))

    el, inner = fresh("<c:autoTitleDeleted val='0'/>")
    kept = inner.xpath("c:autoTitleDeleted")[0]
    kept.note = "held"
    m.attempt("held child", setattr, mod.Chart(el, None), "has_title", False)
    m.record("held child xml", xml(el))

    class Answered:
        def __setattr__(self, name, value):
            log.append(f"set {name} {value!r}")

    el, inner = fresh()
    inner.get_or_add_autoTitleDeleted = Answered
    log.clear()
    m.attempt("own child", setattr, mod.Chart(el, None), "has_title", False)
    m.record("own child log", list(log))

    el, inner = fresh()

    class Replacing:
        def __bool__(self):
            spy(inner, "_remove_title")
            return False

    log.clear()
    proxy = mod.Chart(el, None)
    m.attempt("replaced by __bool__", setattr, proxy, "has_title", Replacing())
    m.record("replaced by __bool__ log", list(log))

    for name in ("_remove_tx", "get_or_add_tx_rich"):
        for step in ("on", "off", "frame"):
            el = parse_c(m, "<c:title {ns}><c:tx/></c:title>")
            spy(el, name)
            proxy = mod.ChartTitle(el)
            log.clear()
            if step == "frame":
                m.attempt(f"{name} frame", lambda: type(proxy.text_frame).__name__)
            else:
                m.attempt(
                    f"{name} {step}", setattr, proxy, "has_text_frame", step == "on"
                )
            m.record(f"{name} {step} log", list(log))
            m.record(f"{name} {step} xml", xml(el))
    for name in ("_remove_strRef", "get_or_add_rich"):
        for step in ("on", "frame"):
            el = parse_c(m, "<c:title {ns}><c:tx><c:strRef/></c:tx></c:title>")
            child = el.xpath("c:tx")[0]
            spy(child, name)
            proxy = mod.ChartTitle(el)
            log.clear()
            if step == "frame":
                m.attempt(f"tx {name} frame", lambda: type(proxy.text_frame).__name__)
            else:
                m.attempt(f"tx {name} on", setattr, proxy, "has_text_frame", True)
            m.record(f"tx {name} {step} log", list(log))
            m.record(f"tx {name} {step} xml", xml(el))
    el = parse_c(m, "<c:title {ns}><c:tx/></c:title>")
    child = el.xpath("c:tx")[0]
    child.get_or_add_rich = lambda: "own rich"
    seen = []
    with replaced(mod, {"TextFrame": lambda rich, parent: seen.append(rich)}):
        m.attempt("own rich", lambda: mod.ChartTitle(el).text_frame)
    m.record("own rich passed", seen)
    return 1


@scenario
def scn_titles_callee_looked_up_in_order(m, out):
    """The class a member builds is looked up where upstream's statement looks it up: before
    the argument when both are one expression, after it when a statement separates them."""
    mod = m.imp("chart.chart")
    chart_cls, title_cls = mod.Chart, mod.ChartTitle

    def classes(when):
        return {name: (lambda *args, name=name: f"{when} {name}") for name in BUILT}

    def swap():
        for name, value in classes("late").items():
            setattr(mod, name, value)

    class Swapping(list):
        def __init__(self, items, on):
            super().__init__(items)
            self.on = on

        def __bool__(self):
            if self.on == "bool":
                swap()
            return True

        def __len__(self):
            if self.on == "len":
                swap()
            return list.__len__(self)

        def __getitem__(self, index):
            if self.on == "item":
                swap()
            return list.__getitem__(self, index)

    for member, attr in (("category_axis", "catAx_lst"), ("value_axis", "valAx_lst")):
        for on in ("bool", "len", "item"):
            with replaced(mod, classes("early")):
                held = Recorder([], answers={f"el.{attr}": Swapping(["x"], on)})
                m.attempt(f"{member} {on}", getattr, chart_cls(held, None), member)

    body = "<c:chart><c:plotArea><c:catAx/><c:valAx/></c:plotArea><c:legend/></c:chart>"
    for cls, member, attr, element in (
        (chart_cls, "category_axis", "_chartSpace", space(m, body)),
        (chart_cls, "value_axis", "_chartSpace", space(m, body)),
        (chart_cls, "chart_title", "_element", space(m, body)),
        (chart_cls, "legend", "_chartSpace", space(m, body)),
        (title_cls, "format", "_title", parse_c(m, "<c:title {ns}/>")),
        (title_cls, "text_frame", "_title", parse_c(m, "<c:title {ns}/>")),
    ):

        def read(self, element=element):
            swap()
            return element

        watching = type(
            "Watched", (cls,), {attr: property(read, lambda self, value: None)}
        )
        proxy = watching(*((element, None) if cls is chart_cls else (element,)))
        with replaced(mod, classes("early")):
            m.attempt(f"{member} self", getattr, proxy, member)
    return 1


@scenario
def scn_titles_super_class_looked_up_at_call_time(m, out):
    """`__init__` names its own class in `super()`: whatever the module holds under that name
    when it runs."""
    mod = m.imp("chart.chart")
    proxy_base = m.imp("shared").ElementProxy

    def built(cls, args, attribute):
        try:
            return getattr(cls(*args), attribute)
        except RecursionError:
            return "recursed"

    for name, args, attribute in (
        ("Chart", ("space", "part"), "_chartSpace"),
        ("ChartTitle", ("title",), "_title"),
        ("_Plots", ("area", "chart"), "_plotArea"),
    ):
        cls = getattr(mod, name)
        derived = type("Derived", (cls,), {})
        for label, value in (
            ("None", None),
            ("an int", 3),
            ("object", object),
            ("ElementProxy", proxy_base),
            ("a subclass", derived),
            ("itself", cls),
        ):
            with replaced(mod, {name: value}):
                m.attempt(f"{name} under {label}", built, cls, args, attribute)
                m.attempt(
                    f"{name} subclass under {label}", built, derived, args, attribute
                )
        m.attempt(f"{name} restored", built, cls, args, attribute)
    return 1


@contextmanager
def during_lookup(mod, name, action):
    """Runs `action` once, inside the next lookup of the module global `name`."""
    namespace = vars(mod)
    original = namespace.pop(name)
    armed = [False]

    class Key(str):
        __hash__ = str.__hash__

        def __eq__(self, other):
            same = str.__eq__(self, other)
            if same is True and armed[0]:
                armed[0] = False
                action()
            return same

    key = Key(name)
    namespace[key] = original
    armed[0] = True
    try:
        yield armed
    finally:
        armed[0] = False
        del namespace[key]
        namespace[name] = original


@scenario
def scn_titles_lookup_moves_element(m, out):
    """Python code run between a member's element read and the use of that element moves it into
    another document, or detaches it: the member follows the element."""
    mod = m.imp("chart.chart")
    body = (
        "<c:chart><c:title><c:tx><c:strRef/></c:tx></c:title><c:plotArea>{axes}"
        "</c:plotArea><c:legend/></c:chart>"
    )

    def fresh(*tags):
        axes = "".join(AXIS.format(tag, n) for n, tag in enumerate(tags))
        return space(m, body.format(axes=axes))

    def parent_is(element, destination):
        parent = element.getparent()
        return None if parent is None else parent is destination

    for label, member, name, tags, path in (
        ("category", "category_axis", "CategoryAxis", ("cat", "val"), "c:catAx"),
        ("date", "category_axis", "DateAxis", ("date", "val"), "c:dateAx"),
        ("xy", "category_axis", "ValueAxis", ("val", "val"), "c:valAx[1]"),
        ("value", "value_axis", "ValueAxis", ("cat", "val"), "c:valAx"),
        ("second value", "value_axis", "ValueAxis", ("val", "val"), "c:valAx[2]"),
        ("legend", "legend", "Legend", ("cat",), "../c:legend"),
        ("title", "chart_title", "ChartTitle", ("cat",), "../c:title"),
    ):
        for move in ("moved", "detached"):
            cs = fresh(*tags)
            plot_area = cs.xpath("c:chart/c:plotArea")[0]
            element = plot_area.xpath(path)[0]
            destination = parse_c(m, "<c:plotArea {ns}/>")

            def action(element=element, destination=destination, move=move):
                if move == "moved":
                    destination.append(element)
                else:
                    element.getparent().remove(element)

            tag = f"{label} {move}"
            with during_lookup(mod, name, action) as armed:
                m.attempt(
                    tag, lambda: type(getattr(mod.Chart(cs, None), member)).__name__
                )
                m.record(tag + " ran", not armed[0])
            result = []
            with during_lookup(mod, name, lambda: None):
                m.attempt(
                    tag + " again",
                    lambda: result.append(getattr(mod.Chart(cs, None), member)),
                )
            m.record(tag + " xml", [xml(cs), xml(destination)])
        cs = fresh(*tags)
        plot_area = cs.xpath("c:chart/c:plotArea")[0]
        element = plot_area.xpath(path)[0]
        destination = parse_c(m, "<c:plotArea {ns}/>")
        held = []
        with during_lookup(mod, name, lambda e=element, d=destination: d.append(e)):
            m.attempt(
                label + " held",
                lambda: held.append(getattr(mod.Chart(cs, None), member)),
            )
        if member != "chart_title":
            m.attempt(
                label + " follows",
                lambda: [
                    held[0]._element.tag,
                    held[0]._element is element,
                    parent_is(held[0]._element, destination),
                    xml(held[0]._element),
                ],
            )

    for member, name in (("text_frame", "TextFrame"), ("format", "ChartFormat")):
        for move in ("title", "tx"):
            el = parse_c(m, "<c:title {ns}><c:tx><c:rich/></c:tx></c:title>")
            moved = el if move == "title" else el.xpath("c:tx")[0]
            destination = parse_c(m, "<c:chart {ns}/>")
            made = []
            with during_lookup(mod, name, lambda e=moved, d=destination: d.append(e)):
                m.attempt(
                    f"{member} {move}",
                    lambda: made.append(getattr(mod.ChartTitle(el), member)),
                )
            m.attempt(
                f"{member} {move} follows",
                lambda: [
                    type(made[0]).__name__,
                    made[0]._element.tag,
                    xml(made[0]._element),
                ],
            )
            m.record(f"{member} {move} xml", [xml(el), xml(destination)])

    for name in ("has_title", "has_legend", "has_text_frame"):
        for flag in (True, False):
            cs = fresh("cat")
            if name == "has_text_frame":
                owner = cs.xpath("c:chart/c:title")[0]
                proxy = mod.ChartTitle(owner)
            else:
                owner = cs.xpath("c:chart")[0]
                proxy = mod.Chart(cs, None)
            destination = parse_c(m, "<c:chartSpace {ns}/>")

            class Moving:
                def __bool__(self, e=owner, d=destination, flag=flag):
                    d.append(e)
                    return flag

            m.attempt(f"{name}={flag} moving", setattr, proxy, name, Moving())
            m.record(f"{name}={flag} moving xml", [xml(cs), xml(destination)])

    for step in ("_remove_strRef", "get_or_add_rich"):
        el = parse_c(m, "<c:title {ns}><c:tx><c:strRef/></c:tx></c:title>")
        child = el.xpath("c:tx")[0]
        destination = parse_c(m, "<c:chart {ns}/>")
        original = getattr(child, step)

        def moving(original=original, e=child, d=destination):
            d.append(e)
            return original()

        setattr(child, step, moving)
        made = []
        m.attempt(
            f"tx moved by {step}",
            lambda: made.append(mod.ChartTitle(el).text_frame),
        )
        m.attempt(f"tx moved by {step} follows", lambda: xml(made[0]._element))
        m.record(f"tx moved by {step} xml", [xml(el), xml(destination)])
    return 1


# ----------------------------------------------------------------------- replace_data

READS = ("name_ref", "name", "categories", "values_ref", "number_format", "values")
XY_READS = (
    "name_ref",
    "name",
    "x_values_ref",
    "number_format",
    "x_values",
    "y_values_ref",
    "y_values",
)
BUBBLE_READS = (*XY_READS, "bubble_sizes_ref", "bubble_sizes")


def category_data(m, n, values=(7, 8, 9), categories=("x", "y", "z"), prefix="N"):
    data = m.imp("chart.data").CategoryChartData()
    data.categories = list(categories)
    for i in range(n):
        data.add_series(f"{prefix}{i}", values)
    return data


def point_data(m, bubble, n, points=2):
    module = m.imp("chart.data")
    data = module.BubbleChartData() if bubble else module.XyChartData()
    for i in range(n):
        series = data.add_series(f"P{i}")
        for j in range(points):
            point = (j + i, 3 * j, j + 1) if bubble else (j + i, 3 * j)
            series.add_data_point(*point)
    return data


def texts(element, path):
    return [str(value) for value in element.xpath(path)]


def series_state(c):
    """Every series of the chart in document order: plot, idx, order, name, values, children."""
    return [
        [
            ser.getparent().tag.split("}")[1],
            texts(ser, "c:idx/@val") + texts(ser, "c:order/@val"),
            texts(ser, "c:tx//c:v/text()"),
            texts(ser, "c:val//c:v/text()|c:yVal//c:v/text()"),
            [child.tag.split("}")[1] for child in ser if isinstance(child.tag, str)],
        ]
        for ser in c._chartSpace.xpath("c:chart/c:plotArea/*/c:ser")
    ]


def plots_state(c):
    return kids(c._chartSpace.xpath("c:chart/c:plotArea")[0])


def relations(c):
    out = []
    for rel in c.part.rels.values():
        target = None if rel.is_external else str(rel.target_part.partname)
        out.append([rel.rId, rel.reltype.split("/")[-1], rel.is_external, str(target)])
    return sorted(out)


def external_id(c):
    return texts(c._chartSpace, "c:externalData/@r:id")


def workbook_part(c):
    for rel in c.part.rels.values():
        if not rel.is_external and rel.reltype.split("/")[-1] == "package":
            return rel.target_part
    return None


def after(m, label, c):
    m.record(label + " series", series_state(c))
    m.record(label + " plots", plots_state(c))
    m.record(label + " xml", xml(c._chartSpace))
    m.record(label + " rels", [external_id(c), relations(c)])


def replace(m, label, c, data):
    m.attempt(label, c.replace_data, data)
    after(m, label, c)


class Proxy:
    """`target` with every read logged; the read named `fail` raises instead of answering."""

    def __init__(self, target, log=None, tag="s", fail=None, hooks=None):
        self.__dict__.update(
            target=target, log=log, tag=tag, fail=fail, hooks=hooks or {}
        )

    def _seen(self, name):
        if self.log is not None:
            self.log.append(f"{self.tag}.{name}")
        hook = self.hooks.pop(name, None)
        if hook is not None:
            hook()
        if self.fail == name:
            raise RuntimeError(f"boom {self.tag}.{name}")

    def __getattr__(self, name):
        self._seen(name)
        return getattr(self.target, name)

    def __len__(self):
        self._seen("__len__")
        return len(self.target)


class Data:
    """Chart data made of the given series objects and workbook bytes."""

    def __init__(
        self, series, log=None, fail=None, size=None, blob=b"BLOB", hooks=None
    ):
        self.series, self.log, self.fail = series, log, fail
        self.size, self.blob, self.hooks = size, blob, hooks or {}

    def _seen(self, name):
        if self.log is not None:
            self.log.append(f"data.{name}")
        hook = self.hooks.pop(name, None)
        if hook is not None:
            hook()
        if self.fail == name:
            raise RuntimeError(f"boom data.{name}")

    def __len__(self):
        self._seen("__len__")
        return len(self.series) if self.size is None else self.size

    def __iter__(self):
        self._seen("__iter__")
        for index, item in enumerate(self.series):
            self._seen(f"next {index}")
            yield item

    @property
    def xlsx_blob(self):
        self._seen("xlsx_blob")
        return self.blob


def proxied(source, log=None, bad=None, fail=None, hooks=None):
    """The series of `source`, each behind a `Proxy`; series `bad` fails at the read `fail`."""
    return [
        Proxy(
            series,
            log,
            f"s{i}",
            fail if i == bad else None,
            (hooks or {}).get(i),
        )
        for i, series in enumerate(source)
    ]


@scenario
def scn_replace_data_add_remove_reorder_series(m, out):
    """The same count, more series, fewer, none, and series again, for category, XY and bubble
    charts and a chart with two plots."""
    embedded_workbooks(m, 30)
    prs, c = chart(m, "COLUMN_CLUSTERED")
    after(m, "before", c)
    m.record("returns", c.replace_data(category_data(m, 2)))
    after(m, "same", c)
    replace(m, "more", c, category_data(m, 4))
    clones = c._chartSpace.xpath("c:chart/c:plotArea/*/c:ser")
    m.record("clone", xml(clones[3]))
    replace(m, "fewer", c, category_data(m, 1))
    replace(m, "keyword", c, category_data(m, 2, categories=("only",), values=(1,)))
    m.attempt("by keyword", lambda: c.replace_data(chart_data=category_data(m, 2)))
    m.attempt("no argument", c.replace_data)
    m.attempt("two arguments", c.replace_data, 1, 2)
    replace(m, "zero", c, category_data(m, 0))
    m.attempt("type after zero", getattr, c, "chart_type")
    replace(m, "back from zero", c, category_data(m, 1))
    prs2 = reopen(m, prs, out, "replace_category")
    after(m, "reopened", prs2.slides[0].shapes[0].chart)

    for kind, bubble in (("XY_SCATTER", False), ("BUBBLE", True)):
        prs, c = chart(m, kind)
        for count in (2, 3, 1):
            replace(m, f"{kind} {count}", c, point_data(m, bubble, count))
        replace(m, f"{kind} no points", c, point_data(m, bubble, 2, points=0))
        prs2 = reopen(m, prs, out, f"replace_{kind.lower()}")
        c2 = prs2.slides[0].shapes[0].chart
        replace(m, f"{kind} reopened", c2, point_data(m, bubble, 2, points=3))

    prs = m.root.Presentation(m.fixture("cht-replace-data.pptx"))
    charts = [
        shape.chart
        for slide in prs.slides
        for shape in slide.shapes
        if getattr(shape, "has_chart", False) and shape.has_chart
    ]
    m.record("fixture charts", len(charts))
    for index, c in enumerate(charts):
        after(m, f"fixture {index}", c)
        bubble = "bubbleChart" in plots_state(c)
        if bubble or "scatterChart" in plots_state(c):
            replace(m, f"fixture {index} more", c, point_data(m, bubble, 4))
            replace(m, f"fixture {index} one", c, point_data(m, bubble, 1))
        else:
            replace(m, f"fixture {index} one", c, category_data(m, 1))
            replace(m, f"fixture {index} more", c, category_data(m, 4))
    prs2 = reopen(m, prs, out, "replace_fixture")
    m.record("fixture reopened slides", len(prs2.slides))

    for label, plots in (
        ("two plots", (("barChart", (1, 0)), ("lineChart", (3, 2)))),
        ("empty middle", (("barChart", (0,)), ("areaChart", ()), ("lineChart", (1,)))),
        ("gaps", (("barChart", (7, 3)), ("lineChart", (12,)))),
    ):
        for count in (0, 1, 2, 3, 5):
            prs, c = chart(m, "COLUMN_CLUSTERED", series=1)
            plant(m, c, plots)
            replace(m, f"{label} to {count}", c, category_data(m, count))

    prs, c = chart(m, "LINE")
    data = m.imp("chart.data").CategoryChartData()
    data.categories = [date(2019, 12, 31), date(2020, 3, 1)]
    data.add_series("d", (1, None))
    replace(m, "dates", c, data)
    for text in ("<c:date1904 val='1' {ns}/>", "<c:date1904 val='0' {ns}/>"):
        element = parse_c(m, text)
        strip(c._chartSpace, "date1904")
        c._chartSpace.insert(0, element)
        replace(m, f"dates {text[19]}", c, data)
    data = m.imp("chart.data").CategoryChartData()
    main = data.add_category("main")
    main.add_sub_category("a & b")
    main.add_sub_category("<c>")
    data.add_category("other").add_sub_category("d")
    data.add_series("multi", (1, 2, 3))
    replace(m, "levels", c, data)
    replace(m, "escapes", c, category_data(m, 2, categories=('a"&<>',), prefix="<&>"))
    prs2 = reopen(m, prs, out, "replace_levels")
    after(m, "levels reopened", prs2.slides[0].shapes[0].chart)
    return 1


def plant(m, c, plots):
    """The plot area of `c` holding `plots`, each a tag and the `c:order` of every series."""
    area = c._chartSpace.xpath("c:chart/c:plotArea")[0]
    for old in area.xpath("*[c:ser]"):
        area.remove(old)
    number = 0
    for at, (tag, orders) in enumerate(plots):
        body = ""
        for order in orders:
            body += (
                f"<c:ser><c:idx val='{number}'/><c:order val='{order}'/>"
                f"<c:spPr><a:ln w='{number}'/></c:spPr></c:ser>"
            )
            number += 1
        head = "<c:barDir val='col'/>" if tag == "barChart" else ""
        area.insert(at, parse_c(m, f"<c:{tag} {{ns}}>{head}{body}</c:{tag}>"))


@scenario
def scn_replace_data_retained_formatting(m, out):
    """Formatting, data labels and markers survive a rewrite, and a new series is a copy of the
    last one."""
    embedded_workbooks(m, 30)
    rgb = m.imp("dml.color").RGBColor
    prs, c = chart(m, "LINE_MARKERS", series=3)
    first, last = c.series[0], c.series[2]
    first.format.fill.solid()
    first.format.fill.fore_color.rgb = rgb(1, 2, 3)
    first.smooth = True
    last.data_labels.show_value = True
    last.marker.size = 9
    point = last.points[1]
    point.format.line.width = 25400
    after(m, "formatted", c)
    replace(m, "same", c, category_data(m, 3))
    replace(m, "two more", c, category_data(m, 5))
    state = c._chartSpace.xpath("c:chart/c:plotArea/*/c:ser")
    m.record("clones", [xml(ser) for ser in state[2:]])
    replace(m, "one less", c, category_data(m, 4))
    replace(m, "to one", c, category_data(m, 1))
    prs2 = reopen(m, prs, out, "replace_formatting")
    c2 = prs2.slides[0].shapes[0].chart
    after(m, "reopened", c2)
    m.record(
        "reopened fill",
        str(c2.series[0].format.fill.fore_color.rgb),
    )

    for label, body in (
        (
            "unusual children",
            (
                "<c:ser><c:idx val='5'/><c:order val='2'/><c:tx/><c:val/><c:cat/>"
                "<c:smooth val='0'/><c:extLst><c:ext uri='u'/></c:extLst></c:ser>"
            ),
        ),
        (
            "tails and comments",
            (
                "<c:ser><c:idx val='0'/>keep<c:order val='0'/><!--c--><c:tx/>tail"
                "<c:cat/></c:ser>after"
            ),
        ),
        (
            "other prefix",
            (
                "<c:ser><c:idx val='0'/><c:order val='0'/><c:spPr>"
                "<a:solidFill><a:srgbClr val='AABBCC'/></a:solidFill></c:spPr>"
                "<x:note xmlns:x='urn:x' r:id='rId1' x:a='1'/></c:ser>"
            ),
        ),
        (
            "two tx",
            (
                "<c:ser><c:idx val='0'/><c:order val='0'/><c:tx/><c:tx/><c:cat/>"
                "<c:cat/><c:val/><c:val/></c:ser>"
            ),
        ),
    ):
        prs, c = chart(m, "COLUMN_CLUSTERED", series=1)
        area = c._chartSpace.xpath("c:chart/c:plotArea")[0]
        for old in area.xpath("*[c:ser]"):
            area.remove(old)
        body = "<c:barDir val='col'/>" + body
        area.insert(0, parse_c(m, f"<c:barChart {{ns}}>{body}</c:barChart>"))
        replace(m, label, c, category_data(m, 3))
        reopen(m, prs, out, "replace_" + label.replace(" ", "_"))
    return 1


@scenario
def scn_replace_data_external_or_absent_workbook(m, out):
    """No `c:externalData`, a relationship that is missing or external, and an element without
    `r:id`: the series are rewritten before the workbook is looked for."""
    embedded_workbooks(m, 30)
    package = m.imp("opc.constants").RELATIONSHIP_TYPE.PACKAGE
    r_id = m.imp("oxml.ns").qn("r:id")

    def absent(c):
        strip(c._chartSpace, "externalData")

    def dangling(c):
        c._chartSpace.xpath("c:externalData")[0].set(r_id, "rId99")

    def external(c):
        rid = c.part.relate_to("http://x/y.xlsx", package, is_external=True)
        c._chartSpace.xpath("c:externalData")[0].set(r_id, rid)

    def no_id(c):
        del c._chartSpace.xpath("c:externalData")[0].attrib[r_id]

    def empty_id(c):
        c._chartSpace.xpath("c:externalData")[0].set(r_id, "")

    for name, change in (
        ("absent", absent),
        ("dangling", dangling),
        ("external", external),
        ("no id", no_id),
        ("empty id", empty_id),
    ):
        prs, c = chart(m, "COLUMN_CLUSTERED")
        replace(m, name + " before", c, category_data(m, 2, prefix="B"))
        change(c)
        replace(m, name, c, category_data(m, 3))
        replace(m, name + " again", c, category_data(m, 1, prefix="A"))
        if name == "absent":
            prs2 = reopen(m, prs, out, "replace_absent")
            after(m, "absent reopened", prs2.slides[0].shapes[0].chart)
    return 1


@scenario
def scn_replace_data_via_retained_xlsx_part(m, out):
    """An existing workbook part keeps its partname and relationship and takes the new bytes."""
    embedded_workbooks(m, 30)
    prs, c = chart(m, "BAR_CLUSTERED")
    part = workbook_part(c)
    m.record("part before", [type(part).__name__, str(part.partname)])
    m.attempt_workbook("blob before", lambda: part.blob)
    old = part.blob
    c.replace_data(category_data(m, 3))
    after(m, "replaced", c)
    m.record("same part", workbook_part(c) is part)
    m.record("changed", part.blob != old)
    m.attempt_workbook("blob after", lambda: part.blob)
    c.replace_data(Data(proxied(category_data(m, 1)), blob=b"RAW"))
    m.record("raw", [workbook_part(c) is part, part.blob])
    # Other types are DIV-074's: upstream keeps any object as a part's blob.
    for label, blob in (
        ("empty", b""),
        ("bytearray", bytearray(b"BA")),
        ("memoryview", memoryview(b"MV")),
    ):
        c.replace_data(category_data(m, 2))
        m.attempt(label, c.replace_data, Data(proxied(category_data(m, 2)), blob=blob))
        m.attempt(f"{label} part blob", lambda: bytes(part.blob))
        c.replace_data(category_data(m, 2))
    prs2 = reopen(m, prs, out, "replace_retained")
    c2 = prs2.slides[0].shapes[0].chart
    part2 = workbook_part(c2)
    m.record("reopened part", [type(part2).__name__, str(part2.partname)])
    c2.replace_data(category_data(m, 4))
    after(m, "reopened replaced", c2)
    m.attempt_workbook("blob reopened", lambda: part2.blob)
    reopen(m, prs2, out, "replace_retained_again")
    return 1


@scenario
def scn_replace_data_failure_state(m, out):
    """What a failure leaves behind: the XML as far as it got, the workbook as it was."""
    embedded_workbooks(m, 4)
    kinds = (
        ("COLUMN_CLUSTERED", READS, lambda: category_data(m, 3)),
        ("XY_SCATTER", XY_READS, lambda: point_data(m, False, 3)),
        ("BUBBLE", BUBBLE_READS, lambda: point_data(m, True, 3)),
    )
    for kind, reads, build in kinds:
        extra = ("categories_ref", "__len__") if kind == "COLUMN_CLUSTERED" else ()
        for read in (*reads, *extra):
            prs, c = chart(m, kind)
            c.replace_data(build())
            before = workbook_part(c).blob
            data = Data(proxied(build(), bad=1, fail=read))
            replace(m, f"{kind} {read}", c, data)
            m.record(f"{kind} {read} workbook", workbook_part(c).blob == before)
        for fail in ("__len__", "__iter__", "next 0", "next 2", "xlsx_blob"):
            prs, c = chart(m, kind)
            c.replace_data(build())
            before = workbook_part(c).blob
            replace(m, f"{kind} {fail}", c, Data(proxied(build()), fail=fail))
            m.record(f"{kind} {fail} workbook", workbook_part(c).blob == before)

    for fail in ("are_numeric", "depth", "leaf_count", "number_format", "levels"):
        prs, c = chart(m, "COLUMN_CLUSTERED")
        c.replace_data(category_data(m, 2))
        source = category_data(m, 2)
        if fail == "levels":
            source = m.imp("chart.data").CategoryChartData()
            source.add_category("g").add_sub_category("h")
            source.add_series("a", (1,))
            source.add_series("b", (2,))
        elif fail == "number_format":
            source = category_data(m, 2, categories=(1, 2, 3))
        series = []
        for i, item in enumerate(source):
            if i:
                item = Holding(item, categories=Proxy(item.categories, fail=fail))
            series.append(item)
        replace(m, f"categories {fail}", c, Data(series))

    class Short:
        def __len__(self):
            return 3

        def __iter__(self):
            return iter(proxied(category_data(m, 1)))

    for label, build in (
        ("None", lambda: None),
        ("an int", lambda: 3),
        ("a list of ints", lambda: [1, 2]),
        ("an empty list", list),
        ("a generator", lambda: (x for x in [])),
        ("short", Short),
        ("xy on bars", lambda: point_data(m, False, 2)),
        ("long claim", lambda: Data(proxied(category_data(m, 1)), size=3)),
        ("short claim", lambda: Data(proxied(category_data(m, 3)), size=1)),
        ("negative claim", lambda: Data([], size=-1)),
        ("series None", lambda: Data([None, None])),
        ("bad text", lambda: category_data(m, 2, prefix="\x01")),
        (
            "bad xml",
            lambda: Data([Holding(s, values_ref="a<b") for s in category_data(m, 2)]),
        ),
        (
            "bad number",
            lambda: Data(
                [
                    Holding(s, number_format="</c:formatCode>")
                    for s in category_data(m, 2)
                ]
            ),
        ),
    ):
        prs, c = chart(m, "COLUMN_CLUSTERED")
        c.replace_data(category_data(m, 2, prefix="B"))
        before = workbook_part(c).blob
        replace(m, label, c, build())
        m.record(f"{label} workbook", workbook_part(c).blob == before)

    for label, plots in (
        ("no plot", ""),
        ("plot without series", "<c:barChart/>"),
        (
            "series without idx",
            "<c:barChart><c:ser><c:order val='0'/></c:ser></c:barChart>",
        ),
        (
            "series without order",
            "<c:barChart><c:ser><c:idx val='0'/></c:ser></c:barChart>",
        ),
        (
            "idx at the limit",
            (
                "<c:barChart><c:ser><c:idx val='4294967295'/><c:order val='0'/></c:ser>"
                "</c:barChart>"
            ),
        ),
        (
            "order at the limit",
            (
                "<c:barChart><c:ser><c:idx val='0'/><c:order val='4294967295'/></c:ser>"
                "</c:barChart>"
            ),
        ),
        (
            "idx not a number",
            (
                "<c:barChart><c:ser><c:idx val='0'/><c:order val='0'/></c:ser>"
                "<c:ser><c:idx val='x'/><c:order val='1'/></c:ser></c:barChart>"
            ),
        ),
        (
            "another series without idx",
            (
                "<c:barChart><c:ser><c:order val='0'/></c:ser>"
                "<c:ser><c:idx val='1'/><c:order val='1'/></c:ser></c:barChart>"
            ),
        ),
        ("plot the library does not class", "<c:bar3DChart><c:ser/></c:bar3DChart>"),
    ):
        for count in (0, 1, 3):
            el = space(m, f"<c:chart><c:plotArea>{plots}</c:plotArea></c:chart>")
            rewriter = m.imp("chart.xmlwriter")._CategorySeriesXmlRewriter(
                category_data(m, count)
            )
            m.attempt(f"{label} {count}", rewriter.replace_series_data, el)
            m.record(f"{label} {count} xml", xml(el))
    for label, inner in (
        ("no chart", ""),
        ("no plotArea", "<c:chart/>"),
        ("bad date1904", "<c:date1904 val='maybe'/><c:chart><c:plotArea/></c:chart>"),
    ):
        el = space(m, inner)
        rewriter = m.imp("chart.xmlwriter")._CategorySeriesXmlRewriter(
            category_data(m, 1)
        )
        m.attempt(label, rewriter.replace_series_data, el)
        m.record(label + " xml", xml(el))
    prs, c = chart(m, "COLUMN_CLUSTERED")
    m.attempt(
        "saved half",
        c.replace_data,
        Data(proxied(category_data(m, 3), bad=2, fail="values")),
    )
    prs2 = reopen(m, prs, out, "replace_half")
    after(m, "half reopened", prs2.slides[0].shapes[0].chart)
    return 1


class Holding:
    """`target` with some attributes answered by the values given here."""

    def __init__(self, target, **values):
        self._target = target
        self.__dict__.update(values)

    def __getattr__(self, name):
        return getattr(self._target, name)

    def __len__(self):
        return len(self._target)


@scenario
def scn_replace_data_read_order(m, out):
    """Every read `replace_data` makes of the chart and of the data, in order."""
    embedded_workbooks(m, 6)
    mod = m.imp("chart.chart")
    for kind, build in (
        ("COLUMN_CLUSTERED", lambda: category_data(m, 3)),
        ("XY_SCATTER", lambda: point_data(m, False, 3)),
        ("BUBBLE", lambda: point_data(m, True, 3)),
    ):
        _prs, c = chart(m, kind)
        log = []

        class Watched(mod.Chart):
            @property
            def chart_type(self):
                log.append("chart_type")
                return super().chart_type

            @property
            def _chartSpace(self):
                log.append("_chartSpace")
                return self.held

            @_chartSpace.setter
            def _chartSpace(self, value):
                self.held = value

            @property
            def _workbook(self):
                log.append("_workbook")
                return super()._workbook

            @property
            def part(self):
                log.append("part")
                return super().part

        watched = Watched(c._chartSpace, c.part)
        log.clear()
        m.attempt(kind, watched.replace_data, Data(proxied(build(), log), log))
        m.record(kind + " log", list(log))
        after(m, kind, c)

    _prs, c = chart(m, "COLUMN_CLUSTERED")
    log = []
    source = category_data(m, 2, categories=(1.5, 2))
    series = []
    for i, item in enumerate(source):
        categories = Logged(item.categories, log, f"c{i}")
        series.append(Proxy(Holding(item, categories=categories), log, f"s{i}"))
    m.attempt("numeric", c.replace_data, Data(series, log))
    m.record("numeric log", list(log))
    after(m, "numeric", c)
    return 1


class Logged:
    """Categories with every read logged, and each category's `numeric_str_val` argument."""

    def __init__(self, target, log, tag):
        self._target, self._log, self._tag = target, log, tag

    def __getattr__(self, name):
        self._log.append(f"{self._tag}.{name}")
        return getattr(self._target, name)

    def __iter__(self):
        self._log.append(f"{self._tag}.__iter__")
        for category in self._target:
            yield Category(category, self._log)


class Category:
    def __init__(self, target, log):
        self._target, self._log = target, log

    def numeric_str_val(self, date_1904):
        self._log.append(f"numeric_str_val {date_1904!r}")
        return self._target.numeric_str_val(date_1904)

    @property
    def label(self):
        self._log.append("label")
        return self._target.label


@scenario
def scn_replace_data_reentrant(m, out):
    """The data re-enters the chart, moves what is being rewritten, or replaces the data again."""
    embedded_workbooks(m, 30)
    seen = []

    def reading(c):
        seen.append([len(c.series), len(c.plots), str(c.series[0].name)])

    def removing(c):
        ser = c._chartSpace.xpath("c:chart/c:plotArea/*/c:ser")[1]
        seen.append(ser)
        ser.getparent().remove(ser)

    def moving(c):
        ser = c._chartSpace.xpath("c:chart/c:plotArea/*/c:ser")[1]
        seen.append(ser)
        other = chart(m, "PIE", series=1)[1]
        other._chartSpace.xpath("c:chart/c:plotArea/*[c:ser]")[0].append(ser)

    def again(c):
        c.replace_data(category_data(m, 1, prefix="R"))

    def grow(c):
        c.replace_data(category_data(m, 5, prefix="G"))

    for name, action in (
        ("reading", reading),
        ("removing", removing),
        ("moving", moving),
        ("again", again),
        ("grow", grow),
    ):
        for at in ("name", "values", "xlsx_blob", "__len__", "next 1"):
            prs, c = chart(m, "COLUMN_CLUSTERED", series=3)
            seen.clear()
            hooks = {at: lambda c=c: action(c)}
            if at in ("name", "values"):
                data = Data(proxied(category_data(m, 3), hooks={1: hooks}))
            else:
                data = Data(proxied(category_data(m, 3)), hooks=hooks)
            tag = f"{name} at {at}"
            replace(m, tag, c, data)
            for item in seen:
                if isinstance(item, list):
                    m.record(tag + " saw", item)
                else:
                    parent = item.getparent()
                    m.record(
                        tag + " detached",
                        [None if parent is None else parent.tag, xml(item)],
                    )
    reopen(m, prs, out, "replace_reentrant")
    return 1


@scenario
def scn_rewriter_factory(m, out):
    """`SeriesXmlRewriterFactory` and the members of the rewriter classes."""
    xw = m.imp("chart.xmlwriter")
    types = m.imp("enum.chart").XL_CHART_TYPE
    factory = xw.SeriesXmlRewriterFactory

    class Like:
        def __init__(self, member, same):
            self.member, self.same = member, same

        def __hash__(self):
            return hash(self.member)

        def __eq__(self, other):
            seen.append(int(other))
            return self.same and other == self.member

    seen = []
    for member in types:
        m.record(f"type {member.name}", type(factory(member, None)).__name__)
    for label, key in (
        ("a value", int(types.BUBBLE)),
        ("an xy value", int(types.XY_SCATTER)),
        ("None", None),
        ("a str", "x"),
        ("huge", 10**30),
        ("float", float(types.BUBBLE)),
        ("like", Like(types.XY_SCATTER_SMOOTH, True)),
        ("unlike", Like(types.XY_SCATTER_SMOOTH, False)),
        ("a list", []),
        ("a dict", {}),
    ):
        seen.clear()
        m.attempt(label, lambda k=key: type(factory(k, None)).__name__)
        m.record(label + " compared", list(seen))
    m.attempt("no arguments", factory)
    m.attempt("one argument", factory, 1)
    m.attempt("keywords", lambda: type(factory(chart_data=1, chart_type=2)).__name__)

    marker = object()
    for name in (
        "_BaseSeriesXmlRewriter",
        "_CategorySeriesXmlRewriter",
        "_XySeriesXmlRewriter",
        "_BubbleSeriesXmlRewriter",
    ):
        cls = getattr(xw, name)
        made = cls(marker)
        m.record(name + " mro", [k.__name__ for k in cls.__mro__])
        m.record(name + " own", sorted(k for k in vars(cls) if not k.startswith("__")))
        m.record(name + " dict", [sorted(made.__dict__), made._chart_data is marker])
        m.relate(name + " vs another", made, cls(marker))
        m.record(name + " hashable", hash(made) == hash(made))
        m.attempt(name + " none", cls)
        m.attempt(name + " two", cls, 1, 2)
        m.attempt(name + " keyword", lambda c=cls: c(chart_data=1)._chart_data)
        m.attempt(name + " signature", lambda c=cls: str(sig(c.__init__)))
        for member in (
            "replace_series_data",
            "_adjust_ser_count",
            "_add_cloned_sers",
            "_trim_ser_count_by",
            "_rewrite_ser_data",
        ):
            m.attempt(
                f"{name} {member} signature",
                lambda c=cls, n=member: str(sig(getattr(c, n))),
            )
            m.attempt(f"{name} {member} no args", getattr(made, member))

    base = xw._BaseSeriesXmlRewriter(None)
    m.attempt("base rewrite", base._rewrite_ser_data, 1, 2, 3)
    el = rewriter_space(m)
    m.attempt("base none", base.replace_series_data, el)
    m.attempt("base on None", base.replace_series_data, None)
    m.attempt(
        "base rewrites",
        xw._BaseSeriesXmlRewriter(category_data(m, 2)).replace_series_data,
        el,
    )
    m.record("base xml", xml(el))
    m.attempt(
        "by keyword",
        lambda: xw._CategorySeriesXmlRewriter(category_data(m, 1)).replace_series_data(
            chartSpace=el
        ),
    )
    m.record("keyword xml", xml(el))

    for count in (-(10**30), -1, 0, 1, 2, True, 3, 7, 10**30, "x", 1.5, None):
        el = rewriter_space(m)
        area = el.xpath("c:chart/c:plotArea")[0]
        m.attempt(f"trim {count!r:.20}", base._trim_ser_count_by, area, count)
        m.record(f"trim {count!r:.20} xml", xml(el))
    for count in (-(10**30), -1, 0, 1, 3, True, "x", 1.5, None):
        el = rewriter_space(m)
        area = el.xpath("c:chart/c:plotArea")[0]
        m.attempt(f"add {count!r:.20}", base._add_cloned_sers, area, count)
        m.record(f"add {count!r:.20} xml", xml(el))
    for count in (-(10**30), -1, 0, 2, 3, 5, "x", 3.0, 3.5, 2.5, None, Decimal(4)):
        el = rewriter_space(m)
        area = el.xpath("c:chart/c:plotArea")[0]
        m.attempt(f"adjust {count!r:.20}", base._adjust_ser_count, area, count)
        m.record(f"adjust {count!r:.20} xml", xml(el))
    for member in ("_add_cloned_sers", "_trim_ser_count_by", "_adjust_ser_count"):
        for label, area in (("None", None), ("an int", 3)):
            m.attempt(f"{member} {label}", getattr(base, member), area, 1)
        el = space(m, "<c:chart><c:plotArea/></c:chart>")
        area = el.xpath("c:chart/c:plotArea")[0]
        m.attempt(f"{member} empty", getattr(base, member), area, 1)
        m.record(f"{member} empty xml", xml(el))

    sources = {
        "_CategorySeriesXmlRewriter": lambda: next(iter(category_data(m, 1))),
        "_XySeriesXmlRewriter": lambda: next(iter(point_data(m, False, 1))),
        "_BubbleSeriesXmlRewriter": lambda: next(iter(point_data(m, True, 1))),
    }
    full = (
        "<c:tx/><c:spPr/><c:cat/><c:val/><c:xVal/><c:yVal/><c:smooth/>"
        "<c:bubbleSize/><c:bubble3D/>"
    )
    for name, build in sources.items():
        rewriter = getattr(xw, name)(None)
        for date_1904 in (False, True, "yes", None):
            el = parse_c(m, f"<c:ser {{ns}}><c:idx val='0'/>{full}</c:ser>")
            m.attempt(
                f"{name} direct {date_1904!r}",
                rewriter._rewrite_ser_data,
                el,
                build(),
                date_1904,
            )
            m.record(f"{name} direct {date_1904!r} xml", xml(el))
        for label, ser in (
            ("None", None),
            ("an int", 3),
            ("a title", parse_c(m, "<c:title {ns}><c:tx/></c:title>")),
        ):
            m.attempt(
                f"{name} {label}", rewriter._rewrite_ser_data, ser, build(), False
            )
        el = parse_c(m, f"<c:ser {{ns}}>{full}</c:ser>")
        m.attempt(f"{name} no data", rewriter._rewrite_ser_data, el, None, False)
        m.record(f"{name} no data xml", xml(el))

    for fragment in ("tx", "cat"):
        el = parse_c(
            m,
            "<c:ser {ns}><c:idx val='0'/><c:order val='0'/><c:smooth/></c:ser>",
        )
        other = parse_c(
            m,
            f"<c:chart {{ns}}>head<c:{fragment}><c:v>moved</c:v></c:{fragment}>tail"
            "<c:legend/></c:chart>",
        )
        child = other[0]
        insert = getattr(el, f"_insert_{fragment}")
        m.attempt(f"insert {fragment} from another tree", lambda i=insert: i(child).tag)
        m.record(f"insert {fragment} xml", [xml(el), xml(other)])
        m.record(f"insert {fragment} parent", child.getparent() is el)
        m.attempt(f"insert {fragment} again", lambda i=insert: i(child).tag)
        m.record(f"insert {fragment} again xml", xml(el))

    asked = []

    class Asked:
        def __bool__(self):
            asked.append("bool")
            return True

        def __repr__(self):
            return "Asked"

    data = m.imp("chart.data").CategoryChartData()
    data.categories = [date(2020, 1, 1)]
    data.add_series("d", (1,))
    series = [
        Holding(item, categories=Logged(item.categories, asked, "c")) for item in data
    ]
    el = parse_c(m, "<c:ser {ns}/>")
    m.attempt(
        "date flag passed",
        xw._CategorySeriesXmlRewriter(None)._rewrite_ser_data,
        el,
        series[0],
        "flag",
    )
    m.record("date flag log", list(asked))
    asked.clear()
    flag = Asked()
    m.attempt(
        "date object",
        xw._CategorySeriesXmlRewriter(None)._rewrite_ser_data,
        el,
        series[0],
        flag,
    )
    m.record("date object log", list(asked))
    return 1


def sig(fn):
    return inspect.signature(fn)


def rewriter_space(m):
    body = (
        "<c:barChart><c:ser><c:idx val='1'/><c:order val='1'/></c:ser>"
        "<c:ser><c:idx val='0'/><c:order val='0'/><c:spPr/></c:ser></c:barChart>"
        "<c:lineChart><c:ser><c:idx val='4'/><c:order val='2'/></c:ser></c:lineChart>"
        "<c:catAx/>"
    )
    return space(m, f"<c:chart><c:plotArea>{body}</c:plotArea></c:chart>")


REWRITER_NAMES = (
    "_BaseSeriesXmlRewriter",
    "_BubbleSeriesXmlRewriter",
    "_CategorySeriesXmlRewriter",
    "_XySeriesXmlRewriter",
)


@scenario
def scn_rewriter_foreign_elements(m, out):
    """The rewriters over objects that are not the library's elements: upstream's statements, in
    order, on whatever was given."""
    xw = m.imp("chart.xmlwriter")
    log = []

    def run(label, member, *args, answers=None, name="_CategorySeriesXmlRewriter"):
        log.clear()
        held = Recorder(log, answers=answers)
        rewriter = getattr(xw, name)(None)
        m.attempt(label, getattr(rewriter, member), held, *args)
        m.record(label + " log", list(log))

    for name, count in (
        ("_CategorySeriesXmlRewriter", 1),
        ("_XySeriesXmlRewriter", 1),
        ("_BubbleSeriesXmlRewriter", 1),
    ):
        source = (
            category_data(m, count)
            if name.startswith("_Category")
            else point_data(m, name.startswith("_Bubble"), count)
        )
        run(
            f"{name} series",
            "_rewrite_ser_data",
            next(iter(source)),
            False,
            name=name,
        )
        log.clear()
        series = [Recorder(log, "ser0"), Recorder(log, "ser1")]
        rewriter = getattr(xw, name)(source)
        space_ = Recorder(
            log,
            answers={"el.plotArea.sers": series, "el.plotArea.iter_xCharts()": []},
        )
        m.attempt(f"{name} whole", rewriter.replace_series_data, space_)
        m.record(f"{name} whole log", list(log))

    for count in (0, 1, 2, -1):
        run(f"add {count}", "_add_cloned_sers", count)
    for count in (0, 1, 2, 5, -1):
        series = [Recorder(log, f"ser{i}") for i in range(3)]
        x_charts = [
            Recorder(log, "empty", {"empty.sers": []}),
            Recorder(log, "full", {"full.sers": [1]}),
        ]
        run(
            f"trim {count}",
            "_trim_ser_count_by",
            count,
            answers={"el.sers": series, "el.iter_xCharts()": x_charts},
        )
    for count in (1, 3, 5):
        run(
            f"adjust {count}",
            "_adjust_ser_count",
            count,
            answers={
                "el.sers": [Recorder(log, f"ser{i}") for i in range(3)],
                "el.iter_xCharts()": [],
            },
        )

    class Compared:
        """A series count that logs what `_adjust_ser_count` asks of it."""

        def __init__(self, sign):
            self.sign = sign

        def __sub__(self, other):
            log.append(f"sub {other}")
            return Difference(self.sign)

    class Difference:
        def __init__(self, sign):
            self.sign = sign

        def __gt__(self, other):
            log.append(f"gt {other}")
            return self.sign > 0

        def __lt__(self, other):
            log.append(f"lt {other}")
            return self.sign < 0

        def __abs__(self):
            log.append("abs")
            return 1

        def __index__(self):
            log.append("index")
            return 1

    for sign in (1, 0, -1):
        run(
            f"compared {sign}",
            "_adjust_ser_count",
            Compared(sign),
            answers={"el.sers": [], "el.iter_xCharts()": []},
        )

    class Negated:
        def __neg__(self):
            log.append("neg")
            return -1

    run(
        "negated",
        "_trim_ser_count_by",
        Negated(),
        answers={"el.sers": (), "el.iter_xCharts()": []},
    )

    class Lengths:
        def __init__(self, answer):
            self.answer = answer

        def __len__(self):
            log.append("len")
            return self.answer

        def __eq__(self, other):
            log.append(f"eq {other}")
            return True

    run(
        "emptiness",
        "_trim_ser_count_by",
        1,
        answers={
            "el.sers": [],
            "el.iter_xCharts()": [Recorder(log, "x", {"x.sers": Lengths(0)})],
        },
    )
    return 1


@scenario
def scn_rewriter_module_names(m, out):
    """Each name the rewriters read from their module, read when upstream reads it."""
    embedded_workbooks(m, 12)
    mod = m.imp("chart.chart")
    xw = m.imp("chart.xmlwriter")
    types = m.imp("enum.chart").XL_CHART_TYPE
    log = []

    def stand_in(name):
        def call(*args):
            log.append(f"{name} {len(args)}")
            return name

        return call

    for name in REWRITER_NAMES[1:]:
        with replaced(xw, {name: stand_in(name)}):
            for key in (types.BUBBLE, types.XY_SCATTER, types.PIE):
                m.attempt(
                    f"{name} {key.name}",
                    lambda k=key: shown_access(xw.SeriesXmlRewriterFactory(k, 1)),
                )

    class Members:
        def __getattr__(self, name):
            log.append("member " + name)
            return getattr(types, name)

    with replaced(xw, {"XL_CHART_TYPE": Members()}):
        log.clear()
        m.attempt(
            "members",
            lambda: type(xw.SeriesXmlRewriterFactory(types.BUBBLE, 1)).__name__,
        )
        m.record("members log", list(log))

    for value in (None, 3, object, "base", "subclass"):
        base = xw._BaseSeriesXmlRewriter
        category = xw._CategorySeriesXmlRewriter
        derived = type("Derived", (category,), {})
        put = {"base": base, "subclass": derived}.get(value, value)
        label = value if isinstance(value, str) else getattr(value, "__name__", value)

        def built(cls):
            try:
                return cls(5)._chart_data
            except RecursionError:
                return "recursed"

        with replaced(xw, {"_BaseSeriesXmlRewriter": put}):
            for name, cls in (
                ("base", base),
                ("category", category),
                ("derived", derived),
            ):
                m.attempt(f"super {label} {name}", built, cls)

    def watching(name):
        original = vars(xw).get(name)
        if original is None:
            original = getattr(builtins, name)

        def call(*args):
            log.append(name)
            return original(*args)

        return call

    class Scoped:
        def __init__(self, names):
            self.names = names

        def __enter__(self):
            self.had = {n: vars(xw)[n] for n in self.names if n in vars(xw)}
            for name in self.names:
                setattr(xw, name, watching(name))

        def __exit__(self, *exc):
            for name in self.names:
                if name in self.had:
                    setattr(xw, name, self.had[name])
                else:
                    delattr(xw, name)

    parse = xw.parse_xml
    elsewhere = []

    def parked(text):
        holder = parse_c(m, "<c:chart {ns}/>")
        holder.append(parse(text))
        elsewhere.append(holder)
        return holder[0]

    prs, c = chart(m, "COLUMN_CLUSTERED")
    with replaced(xw, {"parse_xml": parked}):
        m.attempt("fragments held elsewhere", c.replace_data, category_data(m, 3))
    after(m, "held elsewhere", c)
    m.record("holders", [xml(holder) for holder in elsewhere])
    reopen(m, prs, out, "replace_parked")

    for name in ("abs", "deepcopy", "len", "parse_xml", "range", "zip"):
        for count in (1, 3):
            _prs, c = chart(m, "COLUMN_CLUSTERED")
            log.clear()
            with Scoped((name,)):
                m.attempt(f"{name} to {count}", c.replace_data, category_data(m, count))
            # `escape` and the series writers read other names through their own globals.
            m.record(f"{name} to {count} called", bool(log))
            after(m, f"{name} to {count}", c)

    _prs, c = chart(m, "COLUMN_CLUSTERED")
    with replaced(mod, {"SeriesXmlRewriterFactory": stand_in("factory")}):
        log.clear()
        m.attempt("factory answers a str", c.replace_data, category_data(m, 1))
        m.record("factory log", list(log))

    class Rewriter:
        def replace_series_data(self, space):
            log.append(f"replace {space.tag.split('}')[1]}")

    with replaced(mod, {"SeriesXmlRewriterFactory": lambda *a: Rewriter()}):
        log.clear()
        m.attempt("own rewriter", c.replace_data, Data([], blob=b"OWN"))
        m.record("own rewriter log", [list(log), workbook_part(c).blob])
    return 1


@scenario
def scn_rewriter_callee_looked_up_in_order(m, out):
    """Each method is looked up where upstream's statement looks it up: before its argument, and
    again for every series."""
    embedded_workbooks(m, 30)
    mod = m.imp("chart.chart")
    xw = m.imp("chart.xmlwriter")
    log = []

    def swap_factory():
        mod.SeriesXmlRewriterFactory = lambda *a: log.append("late factory")

    _prs, c = chart(m, "COLUMN_CLUSTERED")
    original = mod.SeriesXmlRewriterFactory

    class Swapping(mod.Chart):
        @property
        def chart_type(self):
            swap_factory()
            return super().chart_type

    try:
        m.attempt(
            "factory before type",
            Swapping(c._chartSpace, c.part).replace_data,
            category_data(m, 1),
        )
    finally:
        mod.SeriesXmlRewriterFactory = original
    after(m, "factory before type", c)

    held = []

    class Holds(xw._CategorySeriesXmlRewriter):
        def replace_series_data(self, space):
            log.append("early replace")

    class Late(mod.Chart):
        @property
        def _chartSpace(self):
            for rewriter in held:
                rewriter.replace_series_data = lambda space: log.append("late replace")
            return self.held

        @_chartSpace.setter
        def _chartSpace(self, value):
            self.held = value

    def make(chart_type, data):
        held.append(Holds(data))
        return held[-1]

    log.clear()
    with replaced(mod, {"SeriesXmlRewriterFactory": make}):
        m.attempt(
            "method before space",
            Late(c._chartSpace, c.part).replace_data,
            Data([], blob=b"1"),
        )
    m.record("method before space log", list(log))

    _prs, c = chart(m, "COLUMN_CLUSTERED")
    workbook = c._workbook
    log.clear()

    def swap_update():
        workbook.update_from_xlsx_blob = lambda blob: log.append("late update")

    class Same(mod.Chart):
        @property
        def _workbook(self):
            return workbook

    data = Data(
        proxied(category_data(m, 1)), blob=b"EARLY", hooks={"xlsx_blob": swap_update}
    )
    m.attempt("update before blob", Same(c._chartSpace, c.part).replace_data, data)
    m.record("update before blob log", [list(log), workbook_part(c).blob])
    del workbook.update_from_xlsx_blob

    names = (
        "_remove_tx",
        "_remove_cat",
        "_remove_val",
        "_insert_tx",
        "_insert_cat",
        "_insert_val",
    )

    def spy(element, name, tag):
        original = getattr(element, name)

        def call(*args):
            log.append(f"{tag} {name} {len(args)}")
            return original(*args)

        setattr(element, name, call)

    for read in ("name_ref", "name", "categories", "values_ref", "values"):
        _prs, c = chart(m, "COLUMN_CLUSTERED")
        sers = c._chartSpace.xpath("c:chart/c:plotArea/*/c:ser")
        log.clear()

        def spy_all(sers=sers):
            for ser in sers:
                for name in names:
                    spy(ser, name, "late")

        data = Data(proxied(category_data(m, 2), hooks={0: {read: spy_all}}))
        m.attempt(f"insert looked up before {read}", c.replace_data, data)
        m.record(f"insert looked up before {read} log", list(log))
        after(m, f"insert looked up before {read}", c)

    for name in names:
        _prs, c = chart(m, "COLUMN_CLUSTERED")
        sers = c._chartSpace.xpath("c:chart/c:plotArea/*/c:ser")
        log.clear()
        spy(sers[1], name, "own")
        m.attempt(f"own {name}", c.replace_data, category_data(m, 2))
        m.record(f"own {name} log", list(log))
        after(m, f"own {name}", c)

    for count in (1, 4):
        for target, name in (
            ("ser", "getparent"),
            ("ser", "addnext"),
            ("plot", "remove"),
            ("plot", "getparent"),
            ("area", "remove"),
        ):
            _prs, c = chart(m, "COLUMN_CLUSTERED")
            plant(m, c, (("barChart", (0, 1)), ("lineChart", (2,))))
            area = c._chartSpace.xpath("c:chart/c:plotArea")[0]
            element = {
                "ser": area.xpath("c:lineChart/c:ser")[0],
                "plot": area.xpath("c:lineChart")[0],
                "area": area,
            }[target]
            log.clear()
            spy(element, name, target)
            tag = f"{target} {name} to {count}"
            m.attempt(tag, c.replace_data, category_data(m, count))
            m.record(tag + " log", list(log))
            after(m, tag, c)

    class Own(xw._CategorySeriesXmlRewriter):
        def _adjust_ser_count(self, area, count):
            log.append(f"adjust {type(count).__name__} {count}")
            super()._adjust_ser_count(area, count)

        def _add_cloned_sers(self, area, count):
            log.append(f"add {count}")
            super()._add_cloned_sers(area, count)

        def _trim_ser_count_by(self, area, count):
            log.append(f"trim {count}")
            super()._trim_ser_count_by(area, count)

        def _rewrite_ser_data(self, ser, series_data, date_1904):
            log.append(f"rewrite {date_1904!r}")
            super()._rewrite_ser_data(ser, series_data, date_1904)

    for count in (0, 2, 4):
        _prs, c = chart(m, "COLUMN_CLUSTERED")
        log.clear()
        with replaced(mod, {"SeriesXmlRewriterFactory": lambda t, d: Own(d)}):
            m.attempt(f"subclass to {count}", c.replace_data, category_data(m, count))
        m.record(f"subclass to {count} log", list(log))
        after(m, f"subclass to {count}", c)

    class Swaps(xw._CategorySeriesXmlRewriter):
        def _rewrite_ser_data(self, ser, series_data, date_1904):
            log.append("first")
            self._rewrite_ser_data = lambda *a: log.append("second")

    log.clear()
    el = rewriter_space(m)
    m.attempt(
        "looked up per series", Swaps(category_data(m, 3)).replace_series_data, el
    )
    m.record("looked up per series log", list(log))

    el = rewriter_space(m)

    def replace_count():
        rewriter._adjust_ser_count = lambda *a: log.append("late adjust")

    rewriter = xw._CategorySeriesXmlRewriter(
        Data(proxied(category_data(m, 1)), hooks={"__len__": replace_count})
    )
    log.clear()
    m.attempt("adjust before len", rewriter.replace_series_data, el)
    m.record("adjust before len log", [list(log), xml(el)])

    for move in ("space", "area"):
        el = rewriter_space(m)
        destination = parse_c(m, "<c:chartSpace {ns}/>")
        moved = el.xpath("c:chart" if move == "space" else "c:chart/c:plotArea")[0]
        data = Data(
            proxied(category_data(m, 2)),
            hooks={"__len__": lambda: destination.append(moved)},
        )
        m.attempt(
            f"{move} moved at len",
            xw._CategorySeriesXmlRewriter(data).replace_series_data,
            el,
        )
        m.record(f"{move} moved xml", [xml(el), xml(destination)])

    el = rewriter_space(m)

    class Once:
        def __init__(self):
            self.asked = 0

        def __len__(self):
            return 3

        def __iter__(self):
            self.asked += 1
            return iter(proxied(category_data(m, 3)))

    once = Once()
    m.attempt(
        "iterated once", xw._CategorySeriesXmlRewriter(once).replace_series_data, el
    )
    m.record("iterated once count", once.asked)
    return 1
