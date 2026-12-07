"""`pptx.chart.plot`: the plot classes, `PlotFactory` and `PlotTypeInspector`.

Probes of python-pptx 1.0.2 (CPython 3.13, 2026-11-22) behind the scenarios:
  `gap_width` and `bubble_scale` add their element before the value is looked at, so a rejected
  value leaves it behind; `overlap` compares with 0 first (`plot.py:161`); an optional
  attribute equal to its default is removed without validation (`xmlchemy.py:221`), so
  `gap_width = 150.0` passes while `0.0` raises; `vary_by_categories` adds `c:varyColors`
  before `bool(value)` (`plot.py:110`); `PlotTypeInspector` dispatches on
  `plot.__class__.__name__` and builds the whole method table first (`plot.py:265-279`).
"""

# Every closure defined in a loop below is called inside its own iteration.
# ruff: noqa: B023

from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

from tests.oracle.chart_kit import (
    chart,
    embedded_workbooks,
    kids,
    parse_c,
    reopen,
    tree,
    xml,
)
from tests.oracle.harness import scenario

PLOT_CLASSES = {
    "areaChart": "AreaPlot",
    "area3DChart": "Area3DPlot",
    "barChart": "BarPlot",
    "bubbleChart": "BubblePlot",
    "doughnutChart": "DoughnutPlot",
    "lineChart": "LinePlot",
    "pieChart": "PiePlot",
    "radarChart": "RadarPlot",
    "scatterChart": "XyPlot",
}
OTHER_TAGS = (
    "bar3DChart",
    "line3DChart",
    "ofPieChart",
    "pie3DChart",
    "stockChart",
    "surfaceChart",
    "surface3DChart",
    "foo",
)
BODY = (
    '<c:varyColors val="1"/><c:ser><c:idx val="0"/><c:order val="0"/></c:ser>'
    '<c:ser><c:idx val="1"/><c:order val="1"/></c:ser><c:axId val="1"/><c:axId val="2"/>'
)


class MyInt(int):
    pass


class Equal:
    """Equal to everything, so an optional attribute treats it as its default."""

    def __eq__(self, other):
        return True

    __hash__ = None


class EqBoom:
    def __eq__(self, other):
        raise RuntimeError("eq boom")

    __hash__ = None


class BoolBoom:
    def __bool__(self):
        raise RuntimeError("bool boom")


class EqOdd:
    """`==` answers a value whose truth test raises."""

    def __eq__(self, other):
        return BoolBoom()

    __hash__ = None


class Watched(int):
    """Records each comparison and text conversion with the element XML at that moment."""

    log = []  # noqa: RUF012
    look = None

    def __eq__(self, other):
        Watched.log.append(["eq", int.__repr__(other), Watched.look()])
        return int.__eq__(self, other)

    __hash__ = int.__hash__

    def __lt__(self, other):
        Watched.log.append(["lt", Watched.look()])
        return int.__lt__(self, other)

    def __gt__(self, other):
        Watched.log.append(["gt", Watched.look()])
        return int.__gt__(self, other)

    def __str__(self):
        Watched.log.append(["str", Watched.look()])
        return int.__str__(self)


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
        self.log.append(
            f"set {self.path}.{name} {type(value).__name__} {value!r:.20}"
            if isinstance(value, (bool, int, str))
            else f"set {self.path}.{name} {type(value).__name__}"
        )

    def __call__(self, *args, **kwargs):
        self.log.append(f"call {self.path} {len(args)} {sorted(kwargs)}")
        path = f"{self.path}()"
        if path in self.answers:
            return self.answers[path]
        return Recorder(self.log, path, self.answers)


GAP_VALUES = [
    300,
    0,
    500,
    501,
    -1,
    10**30,
    10**5000,
    1.5,
    "x",
    None,
    7,
    150,
    150.0,
    0.0,
    Decimal(150),
    Decimal(7),
    Fraction(150, 1),
    False,
    Equal(),
    EqBoom(),
    EqOdd(),
    MyInt(9),
    True,
]
OVERLAP_VALUES = [
    50,
    100,
    -100,
    101,
    -101,
    10**30,
    10**5000,
    7,
    0,
    8,
    0.0,
    9,
    False,
    1.5,
    float("inf"),
    float("nan"),
    "x",
    None,
    Decimal(0),
    Equal(),
    EqBoom(),
    EqOdd(),
    MyInt(-9),
    True,
]
BUBBLE_VALUES = [
    50,
    0,
    300,
    301,
    -1,
    10**30,
    10**5000,
    "x",
    1.0,
    100,
    100.0,
    None,
    False,
    Equal(),
    EqBoom(),
    MyInt(9),
    True,
]
BOOL_VALUES = [True, True, False, False, 1, 0, None, [], "x", "", 2, BoolBoom(), True]


def label_of(value):
    if isinstance(value, int) and not isinstance(value, bool):
        text = int.__repr__(value) if abs(value) < 10**40 else "huge"
        return f"{type(value).__name__}:{text}"
    if isinstance(value, (Equal, EqBoom, EqOdd, BoolBoom)):
        return type(value).__name__
    return f"{type(value).__name__}:{value}"


def plot_over(m, tag, body=BODY, head=""):
    """The plot object over a hand-made xChart: `(plot, element)`."""
    el = parse_c(m, f"<c:{tag} {{ns}}>{head}{body}</c:{tag}>")
    cls = getattr(m.imp("chart.plot"), PLOT_CLASSES[tag])
    return cls(el, None), el


HEADS = {
    "barChart": '<c:barDir val="col"/><c:grouping val="clustered"/>',
    "lineChart": '<c:grouping val="standard"/>',
    "areaChart": '<c:grouping val="standard"/>',
}


def drive(m, label, make, attr, values):
    """Assign each value to one plot (cumulative), then to a fresh plot each."""
    plot, el = make()
    m.attempt(f"{label} absent", getattr, plot, attr)
    for i, value in enumerate(values):
        tag = f"{label} {i} {label_of(value)}"
        m.attempt(tag + " set", setattr, plot, attr, value)
        m.record(tag + " xml", xml(el))
        m.attempt(tag + " get", getattr, plot, attr)
    for i, value in enumerate(values):
        plot, el = make()
        tag = f"{label} fresh {i} {label_of(value)}"
        m.attempt(tag + " set", setattr, plot, attr, value)
        m.record(tag + " kids", kids(el))
        m.attempt(tag + " get", getattr, plot, attr)
    plot, el = make()
    m.attempt(f"{label} delete", delattr, plot, attr)


@scenario
def scn_absent_optional_elements(m, out):
    for tag in PLOT_CLASSES:
        head = HEADS.get(tag, "")
        plot, el = plot_over(m, tag, head=head)
        m.record(f"{tag} mro", [k.__name__ for k in type(plot).__mro__])
        for attr in ("vary_by_categories", "has_data_labels", "data_labels", "chart"):
            m.attempt(f"{tag} {attr}", lambda: names_of(getattr(plot, attr)))
        for value in (False, True):
            plot, el = plot_over(m, tag, head=head)
            m.attempt(f"{tag} hdl={value}", setattr, plot, "has_data_labels", value)
            m.record(f"{tag} hdl={value} xml", xml(el))
            m.attempt(f"{tag} hdl get {value}", getattr, plot, "has_data_labels")
            m.attempt(f"{tag} data_labels {value}", lambda: names_of(plot.data_labels))
            plot, el = plot_over(m, tag, body="", head=head)
            m.attempt(f"{tag} vary={value}", setattr, plot, "vary_by_categories", value)
            m.record(f"{tag} vary={value} xml", xml(el))
            m.attempt(f"{tag} vary get {value}", getattr, plot, "vary_by_categories")
        for attr in ("gap_width", "overlap", "bubble_scale"):
            if hasattr(type(plot), attr):
                m.attempt(f"{tag} {attr}", getattr, plot, attr)

    bar = lambda: plot_over(m, "barChart", head=HEADS["barChart"])
    bubble = lambda: plot_over(m, "bubbleChart")
    drive(m, "gap", bar, "gap_width", GAP_VALUES)
    drive(m, "overlap", bar, "overlap", OVERLAP_VALUES)
    drive(m, "bubble", bubble, "bubble_scale", BUBBLE_VALUES)
    drive(m, "vary", bar, "vary_by_categories", BOOL_VALUES)
    drive(m, "labels", bar, "has_data_labels", BOOL_VALUES)

    for attr, make in (
        ("gap_width", bar),
        ("overlap", bar),
        ("bubble_scale", bubble),
        ("vary_by_categories", bar),
        ("has_data_labels", bar),
    ):
        plot, el = make()
        value = Watched(0 if attr == "overlap" else 7)
        Watched.log = []
        Watched.look = lambda: kids(el)
        m.attempt(f"watched {attr}", setattr, plot, attr, value)
        m.record(f"watched {attr} log", Watched.log)
        plot, el = make()
        Watched.log = []
        Watched.look = lambda: kids(el)
        m.attempt(f"watched {attr} 600", setattr, plot, attr, Watched(600))
        m.record(f"watched {attr} 600 log", Watched.log)

    plot, el = plot_over(m, "lineChart", body="<c:ser/><c:marker/><c:axId/>")
    plot.has_data_labels = True
    m.record("line dLbls position", xml(el))
    m.record("data_labels new each", plot.data_labels is plot.data_labels)
    m.attempt("data_labels assign", setattr, plot, "data_labels", 1)
    m.attempt("chart assign", setattr, plot, "chart", 1)

    texts = (
        "",
        'val="true"',
        'val="false"',
        'val="1"',
        'val="0"',
        'val="yes"',
        'val="50%"',
        'val="-20%"',
        'val="x"',
        'val="1.5"',
        'val=" 42 "',
        'val="4_2"',
        'val="99999999999999999999"',
        'val="600"',
        'val=""',
    )
    for child, attr, tag in (
        ("varyColors", "vary_by_categories", "barChart"),
        ("gapWidth", "gap_width", "barChart"),
        ("overlap", "overlap", "barChart"),
        ("bubbleScale", "bubble_scale", "bubbleChart"),
    ):
        for text in texts:
            plot, el = plot_over(m, tag, body=f"<c:{child} {text}/>")
            m.attempt(f"read {child} {text}", getattr, plot, attr)
            m.record(f"read {child} {text} xml", xml(el))

    mod = m.imp("chart.plot")
    for cls_name, tag in (
        ("BarPlot", "lineChart"),
        ("BubblePlot", "barChart"),
        ("LinePlot", "scatterChart"),
        ("Area3DPlot", "area3DChart"),
    ):
        el = parse_c(m, f"<c:{tag} {{ns}}/>")
        plot = getattr(mod, cls_name)(el, None)
        for attr in ("gap_width", "overlap", "bubble_scale"):
            if not hasattr(type(plot), attr):
                continue
            m.attempt(f"{cls_name}/{tag} {attr}", getattr, plot, attr)
            for value in (7, 0, None, "x"):
                m.attempt(
                    f"{cls_name}/{tag} {attr}={value}", setattr, plot, attr, value
                )
        for attr in ("vary_by_categories", "has_data_labels", "data_labels"):
            m.attempt(f"{cls_name}/{tag} {attr}", lambda: names_of(getattr(plot, attr)))
        m.record(f"{cls_name}/{tag} xml", xml(el))
    return len(PLOT_CLASSES)


def names_of(value):
    if value is None or isinstance(value, (bool, int, str)):
        return value
    return type(value).__name__


@scenario
def scn_plot_properties_saved(m, out):
    embedded_workbooks(m)
    prs, c = chart(m, "COLUMN_CLUSTERED")
    plot = c.plots[0]
    m.record("before", [plot.gap_width, plot.overlap, plot.vary_by_categories])
    plot.gap_width = 70
    plot.overlap = -25
    plot.vary_by_categories = False
    plot.has_data_labels = True
    m.record("data labels", type(plot.data_labels).__name__)
    m.record("kids", kids(plot._element))
    m.record("categories", list(plot.categories))
    m.record("categories identity", plot.categories is plot.categories)
    m.record("series identity", plot.series is plot.series)
    m.record("series", [type(s).__name__ for s in plot.series])
    m.record("categories type", type(plot.categories).__name__)
    m.attempt("categories assign", setattr, plot, "categories", 1)
    m.attempt("series assign", setattr, plot, "series", 1)
    m.attempt("gap rejected", setattr, plot, "gap_width", 501)
    m.record("gap kept", plot.gap_width)
    again = reopen(m, prs, out, "plot_properties").slides[0].shapes[0].chart.plots[0]
    m.record(
        "reopened",
        [
            again.gap_width,
            again.overlap,
            again.vary_by_categories,
            again.has_data_labels,
        ],
    )
    prs2, b = chart(m, "BUBBLE")
    bubble = b.plots[0]
    bubble.bubble_scale = 175
    m.record("bubble", bubble.bubble_scale)
    again = reopen(m, prs2, out, "bubble_scale").slides[0].shapes[0].chart.plots[0]
    return again.bubble_scale


MEMBERS = (
    ("BarPlot", "gap_width", (7, None, "x")),
    ("BarPlot", "overlap", (7, 0, None)),
    ("BubblePlot", "bubble_scale", (7, None)),
    ("BarPlot", "vary_by_categories", (True, False, "x", None)),
    ("BarPlot", "has_data_labels", (True, False)),
    ("BarPlot", "data_labels", ()),
    ("BarPlot", "categories", ()),
    ("BarPlot", "series", ()),
    ("BarPlot", "chart", ()),
)


@scenario
def scn_plot_foreign_elements(m, out):
    mod = m.imp("chart.plot")
    for cls_name, attr, values in MEMBERS:
        cls = getattr(mod, cls_name)
        for stand_in in (None, object()):
            tag = f"{type(stand_in).__name__} {cls_name}.{attr}"
            m.attempt(tag, lambda: names_of(getattr(cls(stand_in, None), attr)))
            for value in values:
                m.attempt(f"{tag}={value}", setattr, cls(stand_in, None), attr, value)
        log = []
        plot = cls(Recorder(log), Recorder(log, "chart"))
        m.attempt(f"rec {attr}", lambda: names_of(getattr(plot, attr)))
        m.record(f"rec {attr} log", log)
        for value in values:
            log = []
            plot = cls(Recorder(log), None)
            m.attempt(f"rec {attr}={value}", setattr, plot, attr, value)
            m.record(f"rec {attr}={value} log", log)
        answers = {
            f"el.{name}": None
            for name in ("varyColors", "gapWidth", "overlap", "bubbleScale", "dLbls")
        }
        log = []
        plot = cls(Recorder(log, answers=answers), None)
        m.attempt(f"none {attr}", lambda: names_of(getattr(plot, attr)))
        for value in values:
            m.attempt(f"none {attr}={value}", setattr, plot, attr, value)
        m.record(f"none {attr} log", log)

    class Moved(mod.BarPlot):
        @property
        def _element(self):
            m.record("_element read", True)
            return parse_c(m, "<c:barChart {ns}><c:gapWidth val='33'/></c:barChart>")

        @_element.setter
        def _element(self, value):
            m.record("_element set", type(value).__name__)

        @property
        def _chart(self):
            return "mine"

        @_chart.setter
        def _chart(self, value):
            m.record("_chart set", value)

    moved = Moved(None, None)
    m.record("moved gap", moved.gap_width)
    m.record("moved chart", moved.chart)
    m.record("moved labels", moved.has_data_labels)
    m.record("moved categories", len(moved.categories))
    m.record("moved series", len(moved.series))
    m.attempt("moved overlap=5", setattr, moved, "overlap", 5)

    saved = {
        name: getattr(mod, name)
        for name in ("Categories", "SeriesCollection", "DataLabels")
    }
    try:
        mod.Categories = lambda el: ["categories", el]
        mod.SeriesCollection = lambda el: ["series", el]
        mod.DataLabels = lambda el: ["labels", el.tag.split("}")[1]]
        m.record("patched categories", mod.BarPlot("e", None).categories)
        m.record("patched series", mod.BarPlot("e", None).series)
        plot, _el = plot_over(m, "barChart", body="<c:dLbls/>")
        m.record("patched labels", plot.data_labels)
    finally:
        for name, value in saved.items():
            setattr(mod, name, value)

    for cls_name in ("_BasePlot", *PLOT_CLASSES.values()):
        cls = getattr(mod, cls_name)
        for label, args, kwargs in (
            ("none", (), {}),
            ("one", (None,), {}),
            ("three", (None, None, None), {}),
            ("kw", (), {"xChart": None, "chart": None}),
            ("bad kw", (None,), {"element": None}),
        ):
            m.attempt(
                f"{cls_name} {label}", lambda: type(cls(*args, **kwargs)).__name__
            )
    return len(MEMBERS)


@scenario
def scn_unknown_plot_kind(m, out):
    mod = m.imp("chart.plot")
    factory, inspector = mod.PlotFactory, mod.PlotTypeInspector
    for tag in PLOT_CLASSES:
        el = parse_c(m, f"<c:{tag} {{ns}}/>")
        plot = factory(el, "chart")
        m.record(
            f"factory {tag}", [type(plot).__name__, plot.chart, plot._element is el]
        )
    for tag in OTHER_TAGS:
        el = parse_c(m, f"<c:{tag} {{ns}}/>")
        m.attempt(f"factory {tag}", factory, el, None)
    m.attempt(
        "factory foreign ns",
        factory,
        m.imp("oxml").parse_xml('<x:barChart xmlns:x="urn:x"/>'),
        None,
    )
    for label, args, kwargs in (
        ("none", (None, None), {}),
        ("object", (object(), None), {}),
        ("one", (None,), {}),
        ("three", (1, 2, 3), {}),
        ("bad kw", (), {"element": None, "chart": None}),
    ):
        m.attempt(f"factory {label}", factory, *args, **kwargs)

    qn = m.imp("oxml.ns").qn

    class Tagged:
        def __init__(self, *tags):
            self.tags = list(tags)
            self.reads = 0

        @property
        def tag(self):
            self.reads += 1
            return self.tags[min(self.reads, len(self.tags)) - 1]

    class Loud(str):
        pass

    for label, tags in (
        ("bar", (qn("c:barChart"),)),
        ("loud", (Loud(qn("c:pieChart")),)),
        ("unknown twice", ("first", "second")),
        ("tuple", (("a", "b"),)),
        ("one tuple", (("a",),)),
        ("int", (5,)),
        ("unhashable", ([1],)),
        ("none", (None,)),
    ):
        el = Tagged(*tags)
        m.attempt(f"tagged {label}", lambda: type(factory(el, None)).__name__)
        m.record(f"tagged {label} reads", el.reads)

    saved = mod.BarPlot
    try:
        mod.BarPlot = lambda x, ch: ["patched", ch]
        el = parse_c(m, "<c:barChart {ns}/>")
        m.record("patched BarPlot", factory(el, 3))
    finally:
        mod.BarPlot = saved

    good = factory(parse_c(m, "<c:areaChart {ns}/>"), None)
    m.record("good", inspector.chart_type(good))
    m.record("instance call", inspector().chart_type(good))

    class MyBar(mod.BarPlot):
        pass

    class BarPlot:
        pass

    class Odd:
        @property
        def __class__(self):
            return SimpleNamespace(__name__=["unhashable"])

    class Renamed:
        @property
        def __class__(self):
            return SimpleNamespace(__name__=("a", "b"))

    class Nameless:
        @property
        def __class__(self):
            return object()

    for label, plot in (
        ("subclass", MyBar(None, None)),
        ("object", object()),
        ("none", None),
        ("named only", BarPlot()),
        ("unhashable name", Odd()),
        ("tuple name", Renamed()),
        ("nameless", Nameless()),
    ):
        m.attempt(f"inspect {label}", inspector.chart_type, plot)
    m.attempt("inspect no arg", inspector.chart_type)
    m.attempt("inspect two", inspector.chart_type, good, good)

    log = []

    class Meta(type(inspector)):
        def __getattribute__(cls, name):
            if name.startswith("_differentiate"):
                log.append(name)
            return super().__getattribute__(name)

    class Logged(inspector, metaclass=Meta):
        pass

    m.record("logged", Logged.chart_type(good))
    m.record("logged order", log)
    log.clear()
    m.attempt("logged miss", Logged.chart_type, object())
    m.record("logged miss order", log)

    class Override(inspector):
        @classmethod
        def _differentiate_area_chart_type(cls, plot):
            return ["override", cls.__name__, type(plot).__name__]

    m.record("override", Override.chart_type(good))

    class Broken(inspector):
        @property
        def nothing(self):
            return None

    Broken._differentiate_xy_chart_type = property(lambda self: 1)
    m.attempt("a property as a method", Broken.chart_type, good)

    class Missing(inspector):
        pass

    class Raiser:
        def __get__(self, obj, owner):
            raise RuntimeError("lookup boom")

    Missing._differentiate_xy_chart_type = Raiser()
    m.attempt("table built before lookup", Missing.chart_type, good)
    m.attempt("miss with raising entry", Missing.chart_type, object())
    m.record("mro", [k.__name__ for k in inspector.__mro__])
    return len(OTHER_TAGS)


def ser(marker=None, bubble3d=None, explosion=False, no_fill=False):
    inner = '<c:idx val="0"/><c:order val="0"/>'
    if no_fill:
        inner += "<c:spPr><a:ln><a:noFill/></a:ln></c:spPr>"
    if marker is not None:
        inner += f"<c:marker>{marker}</c:marker>"
    if bubble3d is not None:
        inner += f"<c:bubble3D {bubble3d}/>"
    if explosion:
        inner += '<c:explosion val="25"/>'
    return f"<c:ser>{inner}</c:ser>"


GROUPINGS = (
    "",
    "<c:grouping/>",
    '<c:grouping val="standard"/>',
    '<c:grouping val="clustered"/>',
    '<c:grouping val="stacked"/>',
    '<c:grouping val="percentStacked"/>',
    '<c:grouping val="zz"/>',
    '<c:grouping val=""/>',
)
MARKERS = (
    ser(),
    ser(marker=""),
    ser(marker="<c:symbol/>"),
    ser(marker='<c:symbol val="none"/>'),
    ser(marker='<c:symbol val="circle"/>'),
    ser(marker='<c:symbol val="circle"/>') + ser(marker='<c:symbol val="none"/>'),
    ser(marker='<c:symbol val="none"/>') + ser(marker='<c:symbol val="circle"/>'),
    "",
)


def matrix(m):
    for grouping in GROUPINGS:
        for tag in ("areaChart", "area3DChart"):
            yield tag, grouping + ser()
        for direction in (
            "",
            "<c:barDir/>",
            '<c:barDir val="bar"/>',
            '<c:barDir val="col"/>',
            '<c:barDir val="zz"/>',
            '<c:barDir val="100%"/>',
        ):
            yield "barChart", direction + grouping + ser()
        for markers in MARKERS:
            yield "lineChart", grouping + markers
    for flags in (
        None,
        "",
        'val="1"',
        'val="0"',
        'val="true"',
        'val="false"',
        'val="x"',
    ):
        yield "bubbleChart", ser(bubble3d=flags)
        yield "bubbleChart", ser(bubble3d=flags) + ser(bubble3d='val="1"')
        yield "bubbleChart", ser() + ser(bubble3d=flags)
    yield "bubbleChart", ""
    for tag in ("pieChart", "doughnutChart"):
        for body in ("", ser(), ser(explosion=True), ser() + ser(explosion=True)):
            yield tag, body
        yield tag, '<c:explosion val="3"/>' + ser()
    for style in (
        "",
        "<c:radarStyle/>",
        '<c:radarStyle val="standard"/>',
        '<c:radarStyle val="marker"/>',
        '<c:radarStyle val="filled"/>',
        '<c:radarStyle val="zz"/>',
        '<c:radarStyle val="filled"/><c:radarStyle val="marker"/>',
    ):
        for markers in MARKERS:
            yield "radarChart", style + markers
    for style in (
        "",
        "<c:scatterStyle/>",
        '<c:scatterStyle val="none"/>',
        '<c:scatterStyle val="line"/>',
        '<c:scatterStyle val="marker"/>',
        '<c:scatterStyle val="lineMarker"/>',
        '<c:scatterStyle val="smooth"/>',
        '<c:scatterStyle val="smoothMarker"/>',
    ):
        for markers in (*MARKERS, ser(no_fill=True), ser() + ser(no_fill=True)):
            yield "scatterChart", style + markers


@scenario
def scn_chart_type_matrix(m, out):
    mod = m.imp("chart.plot")
    inspector = mod.PlotTypeInspector
    count = 0
    for tag, body in matrix(m):
        el = parse_c(m, f"<c:{tag} {{ns}}>{body}</c:{tag}>")
        plot = mod.PlotFactory(el, None)
        m.attempt(f"{count} {tag} {body}", inspector.chart_type, plot)
        count += 1
    el = parse_c(m, "<c:barChart {ns}/>")
    m.record("reads add nothing", xml(el))
    return count


SUFFIXES = (
    "area",
    "area_3d",
    "bar",
    "bubble",
    "doughnut",
    "line",
    "pie",
    "radar",
    "xy",
)


@scenario
def scn_differentiate_each_element(m, out):
    """Each `_differentiate_*` called directly, over every kind of element and over stand-ins."""
    inspector = m.imp("chart.plot").PlotTypeInspector
    elements = {
        tag: f"<c:{tag} {{ns}}>{ser(marker='')}</c:{tag}>"
        for tag in (*PLOT_CLASSES, "bar3DChart", "surfaceChart", "ser", "plotArea")
    }
    elements["styled bar"] = "<c:barChart {ns}><c:grouping val='stacked'/></c:barChart>"
    elements["bar with dir"] = (
        "<c:barChart {ns}><c:barDir val='bar'/><c:radarStyle val='filled'/>"
        "<c:scatterStyle val='lineMarker'/></c:barChart>"
    )
    for suffix in SUFFIXES:
        method = getattr(inspector, f"_differentiate_{suffix}_chart_type")
        for label, text in elements.items():
            plot = SimpleNamespace(_element=parse_c(m, text))
            m.attempt(f"{suffix} {label}", method, plot)
        for stand_in in (None, object()):
            m.attempt(
                f"{suffix} {type(stand_in).__name__}",
                method,
                SimpleNamespace(_element=stand_in),
            )
        m.attempt(f"{suffix} no _element", method, object())
        m.attempt(f"{suffix} no arg", method)
        log = []
        plot = SimpleNamespace(_element=Recorder(log))
        m.attempt(f"{suffix} rec", method, plot)
        m.record(f"{suffix} rec log", log)

    class Grouping:
        def __init__(self, value, log):
            self.value = value
            self.log = log

        @property
        def grouping_val(self):
            self.log.append("grouping_val")
            return self.value

    class Dir:
        def __init__(self, dirs, grouping, log):
            self.dirs = list(dirs)
            self.grouping = grouping
            self.log = log

        @property
        def barDir(self):
            self.log.append("barDir")
            value = self.dirs.pop(0) if len(self.dirs) > 1 else self.dirs[0]
            return SimpleNamespace(val=value)

        @property
        def grouping_val(self):
            self.log.append("grouping_val")
            return self.grouping

    for value in (
        "standard",
        "stacked",
        "percentStacked",
        "clustered",
        5,
        None,
        [1],
        ("a",),
    ):
        for suffix in ("area", "area_3d", "line"):
            log = []
            el = Grouping(value, log)
            el.xpath = lambda expr: []
            method = getattr(inspector, f"_differentiate_{suffix}_chart_type")
            m.attempt(
                f"{suffix} grouping {value}", method, SimpleNamespace(_element=el)
            )
            m.record(f"{suffix} grouping {value} log", log)
        for dirs in (("bar",), ("col",), ("zz",), ("zz", "col"), (7, 8, 9), (("t",),)):
            log = []
            el = Dir(dirs, value, log)
            m.attempt(
                f"bar {dirs} {value}",
                inspector._differentiate_bar_chart_type,
                SimpleNamespace(_element=el),
            )
            m.record(f"bar {dirs} {value} log", log)

    class Reread:
        def __init__(self, log):
            self.log = log
            self.count = 0

        @property
        def _element(self):
            self.count += 1
            self.log.append(f"_element {self.count}")
            el = Grouping("stacked" if self.count > 1 else "standard", self.log)
            el.xpath = lambda expr: []
            return el

    log = []
    m.attempt("line rereads", inspector._differentiate_line_chart_type, Reread(log))
    m.record("line rereads log", log)

    class Mark:
        def __init__(self, value, log):
            self.value = value
            self.log = log

        def get(self, name):
            self.log.append(f"get {name}")
            return self.value

    class Answers:
        def __init__(self, table, log):
            self.table = table
            self.log = log

        def xpath(self, expr):
            self.log.append(expr)
            return self.table.get(expr, [])

        grouping_val = "standard"

    class Bubble:
        def __init__(self, val):
            self.val = val

    def run(suffix, label, table):
        log = []
        wrapped = {
            key: [Mark(v, log) if kind == "mark" else v for kind, v in value]
            if isinstance(value, list)
            else value
            for key, value in table.items()
        }
        method = getattr(inspector, f"_differentiate_{suffix}_chart_type")
        m.attempt(
            f"{suffix} {label}",
            method,
            SimpleNamespace(_element=Answers(wrapped, log)),
        )
        m.record(f"{suffix} {label} log", log)

    symbol = "c:ser/c:marker/c:symbol"
    for style in (None, "filled", "marker", "lineMarker", "smoothMarker", 5):
        for marks in ([], [("mark", "none")], [("mark", "dot")]):
            run(
                "radar",
                f"{style} {marks}",
                {"c:radarStyle": [("mark", style)], symbol: marks},
            )
            for line in ([], [("raw", 1)]):
                run(
                    "xy",
                    f"{style} {marks} {line}",
                    {
                        "c:scatterStyle": [("mark", style)],
                        symbol: marks,
                        "c:ser/c:spPr/a:ln/a:noFill": line,
                    },
                )
    for label, found in (
        ("none", []),
        ("none first", [("raw", None)]),
        ("true", [("raw", Bubble(1))]),
        ("false", [("raw", Bubble(0))]),
        ("boom", [("raw", Bubble(BoolBoom()))]),
        ("no val", [("raw", 3)]),
    ):
        run("bubble", label, {"c:ser/c:bubble3D": found})
    run("radar", "empty", {})
    run("xy", "empty", {})
    for suffix, expr in (
        ("pie", "./c:ser/c:explosion"),
        ("doughnut", "./c:ser/c:explosion"),
        ("line", 'c:ser/c:marker/c:symbol[@val="none"]'),
    ):
        for found in ([], [("raw", 1)]):
            run(suffix, f"found {len(found)}", {expr: found})
    return len(SUFFIXES)


@scenario
def scn_chart_type_of_added_charts(m, out):
    """`Chart.chart_type` of the chart `add_chart` writes for every `XL_CHART_TYPE` member."""
    embedded_workbooks(m, count=80)
    data_mod = m.imp("chart.data")
    kinds = m.imp("enum.chart").XL_CHART_TYPE
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    made = 0
    for kind in kinds:
        if kind.name.startswith("XY_"):
            data = data_mod.XyChartData()
            data.add_series("s").add_data_point(1, 2)
        elif kind.name.startswith("BUBBLE"):
            data = data_mod.BubbleChartData()
            data.add_series("s").add_data_point(1, 2, 3)
        else:
            data = data_mod.CategoryChartData()
            data.categories = ["a", "b"]
            data.add_series("s", (1, 2))
        frame = m.attempt(
            f"add {kind.name}",
            lambda: slide.shapes.add_chart(kind, 0, 0, 100, 100, data).shape_type,
        )
        if frame is None:
            continue
        c = slide.shapes[len(slide.shapes) - 1].chart
        m.attempt(f"type {kind.name}", getattr, c, "chart_type")
        m.record(f"plots {kind.name}", [type(p).__name__ for p in c.plots])
        made += 1
    again = reopen(m, prs, out, "every_chart_type")
    m.record(
        "reopened",
        [
            m.attempt("t", getattr, s.chart, "chart_type")
            for s in again.slides[0].shapes
        ],
    )
    return made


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


class BoolWatch:
    """Records the element's XML when its truth is asked."""

    def __init__(self, log, look, answer):
        self.log = log
        self.look = look
        self.answer = answer

    def __bool__(self):
        self.log.append(self.look())
        return self.answer


@scenario
def scn_plot_self_reads(m, out):
    """Every attribute a plot member reads through `self` or `plot`, in order, with an element
    that changes from one read to the next."""
    mod = m.imp("chart.plot")
    names = {"_element", "_chart"}

    def pair(tag, first="", second=""):
        return [
            parse_c(m, f"<c:{tag} {{ns}}>{first}</c:{tag}>"),
            parse_c(m, f"<c:{tag} {{ns}}>{second}</c:{tag}>"),
        ]

    full = '<c:varyColors val="0"/><c:dLbls/><c:gapWidth val="7"/><c:overlap val="8"/>'
    cases = (
        ("BarPlot", "barChart", "vary_by_categories", (False, True)),
        ("BarPlot", "barChart", "has_data_labels", (False, True)),
        ("BarPlot", "barChart", "gap_width", (9, 150, 600)),
        ("BarPlot", "barChart", "overlap", (9, 0, 600)),
        ("BubblePlot", "bubbleChart", "bubble_scale", (9, None, 600)),
        ("BarPlot", "barChart", "data_labels", ()),
        ("BarPlot", "barChart", "categories", ()),
        ("BarPlot", "barChart", "series", ()),
        ("BarPlot", "barChart", "chart", ()),
    )
    for cls_name, tag, attr, values in cases:
        body = full if tag == "barChart" else '<c:bubbleScale val="6"/>'
        for first, second in ((body, ""), ("", body)):
            log, els = [], pair(tag, first, second)
            cls = watched(
                getattr(mod, cls_name),
                names,
                {"_element": els, "_chart": ["x", "y"]},
                log,
            )
            plot = cls(els[0], "x")
            log.clear()
            tag_ = f"{attr} {bool(first)}"
            m.attempt(f"{tag_} get", lambda: names_of(getattr(plot, attr)))
            m.attempt(f"{tag_} get again", lambda: names_of(getattr(plot, attr)))
            m.record(f"{tag_} reads", log)
            for value in values:
                log, els = [], pair(tag, first, second)
                cls = watched(getattr(mod, cls_name), names, {"_element": els}, log)
                plot = cls(els[0], None)
                log.clear()
                m.attempt(f"{tag_}={value}", setattr, plot, attr, value)
                m.record(f"{tag_}={value} reads", log)
                m.record(f"{tag_}={value} xml", [xml(el) for el in els])
    for attr in ("vary_by_categories", "has_data_labels"):
        for answer in (False, True):
            plot, el = plot_over(m, "barChart", body=full)
            log = []
            m.attempt(
                f"{attr} watched bool {answer}",
                setattr,
                plot,
                attr,
                BoolWatch(log, lambda: kids(el), answer),
            )
            m.record(f"{attr} watched bool {answer} log", log)
            m.record(f"{attr} watched bool {answer} xml", xml(el))

    inspector = mod.PlotTypeInspector
    bodies = {
        "area": ("areaChart", '<c:grouping val="stacked"/>'),
        "area_3d": ("area3DChart", '<c:grouping val="stacked"/>'),
        "bar": ("barChart", '<c:barDir val="bar"/><c:grouping val="stacked"/>'),
        "bubble": ("bubbleChart", ser(bubble3d='val="1"')),
        "doughnut": ("doughnutChart", ser(explosion=True)),
        "line": ("lineChart", ser(marker='<c:symbol val="none"/>')),
        "pie": ("pieChart", ser(explosion=True)),
        "radar": ("radarChart", '<c:radarStyle val="filled"/>'),
        "xy": ("scatterChart", '<c:scatterStyle val="smoothMarker"/>'),
    }
    for suffix, (tag, body) in bodies.items():
        for second in ("barChart", "lineChart", None):
            log = []
            els = [parse_c(m, f"<c:{tag} {{ns}}>{body}</c:{tag}>")]
            if second is None:
                els.append(None)
            else:
                els.append(
                    parse_c(
                        m,
                        f"<c:{second} {{ns}}><c:barDir val='col'/>"
                        f"<c:grouping val='percentStacked'/></c:{second}>",
                    )
                )

            class Plot:
                def __getattribute__(self, name):
                    log.append(name)
                    return els[(log.count("_element") - 1) % 2]

            method = getattr(inspector, f"_differentiate_{suffix}_chart_type")
            m.attempt(f"{suffix} then {second}", method, Plot())
            m.record(f"{suffix} then {second} reads", log)
    return len(cases)


@scenario
def scn_plot_other_elements(m, out):
    """The plot classes over elements of other classes, those that have the member included."""
    mod = m.imp("chart.plot")
    texts = {
        "ser": "<c:ser {ns}/>",
        "lineChart": "<c:lineChart {ns}><c:dLbls/></c:lineChart>",
        "pieChart": "<c:pieChart {ns}><c:varyColors val='0'/></c:pieChart>",
        "bar3DChart": "<c:bar3DChart {ns}><c:gapWidth val='7'/></c:bar3DChart>",
        "valAx": "<c:valAx {ns}/>",
        "chartSpace": "<c:chartSpace {ns}/>",
        "dLbl": "<c:dLbl {ns}/>",
        "gapWidth": "<c:gapWidth {ns}/>",
        "tc": "<a:tc {ns}/>",
        "unknown": "<c:nothing {ns}/>",
    }
    attrs = (
        ("BarPlot", "gap_width", (7,)),
        ("BarPlot", "overlap", (7, 0)),
        ("BubblePlot", "bubble_scale", (7, None)),
        ("BarPlot", "vary_by_categories", (False,)),
        ("BarPlot", "has_data_labels", (True, False)),
        ("BarPlot", "data_labels", ()),
    )
    for label, text in texts.items():
        for cls_name, attr, values in attrs:
            el = parse_c(m, text)
            plot = getattr(mod, cls_name)(el, None)
            m.attempt(f"{label} {attr}", lambda: names_of(getattr(plot, attr)))
            for value in values:
                el = parse_c(m, text)
                plot = getattr(mod, cls_name)(el, None)
                m.attempt(f"{label} {attr}={value}", setattr, plot, attr, value)
                m.record(f"{label} {attr}={value} xml", tree(el))
        el = parse_c(m, text)
        m.attempt(f"{label} factory", lambda: type(mod.PlotFactory(el, None)).__name__)
    return len(texts)


@scenario
def scn_series_line_through_chart_format(m, out):
    """`series.format.line` reaches the `a:ln` of the series' `c:spPr`, to read and to write."""
    embedded_workbooks(m)
    prs, c = chart(m, "COLUMN_CLUSTERED")
    series = c.plots[0].series[0]
    line = series.format.line
    m.record("width absent", line.width)
    m.record("dash absent", line.dash_style)
    m.attempt("fill type absent", lambda: line.fill.type)
    m.record("xml after reads", xml(series._element))
    line.width = m.imp("util").Pt(2)
    line.dash_style = m.imp("enum.dml").MSO_LINE.DASH
    line.fill.solid()
    line.color.rgb = m.imp("dml.color").RGBColor(1, 2, 3)
    m.record("written", [line.width, line.dash_style, line.color.rgb])
    m.record("xml written", xml(series._element))
    line.dash_style = None
    line.width = None
    m.record("cleared", [line.width, line.dash_style])
    again = reopen(m, prs, out, "series_line").slides[0].shapes[0].chart
    return again.plots[0].series[0].format.line.width


@scenario
def scn_percent_child_of_another_class(m, out):
    """The child a foreign element hands a percentage setter keeps its own `val` setter."""
    mod = m.imp("chart.plot")
    members = (
        ("BarPlot", "gap_width", ("get_or_add_gapWidth",)),
        ("BarPlot", "overlap", ("get_or_add_overlap",)),
        ("BubblePlot", "bubble_scale", ("_remove_bubbleScale", "_add_bubbleScale")),
    )
    children = ("gapWidth", "overlap", "bubbleScale", "style", "varyColors", "idx")
    for cls_name, attr, methods in members:
        for tag in children:
            for value in (200, 7, 0, 100, 150, -50, "x"):
                child = parse_c(m, f"<c:{tag} {{ns}}/>")
                element = SimpleNamespace(
                    **{name: (lambda child=child: child) for name in methods}
                )
                label = f"{attr} into {tag} = {value}"
                m.attempt(
                    label, setattr, getattr(mod, cls_name)(element, None), attr, value
                )
                m.record(f"{label} xml", xml(child))
    return len(members)
