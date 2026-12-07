"""`pptx.chart.series`: the series classes, `SeriesCollection` and `_SeriesFactory`, on the XML an
upstream chart carries and on hand-built `c:ser` elements.

Probes of python-pptx 1.0.2 (CPython 3.13, 2026-11-22) behind the scenarios:
  `SeriesCollection[i]` indexes a real tuple (`series.py:231`), so the error is the tuple's;
  `name` reads `./c:tx//c:pt/c:v/text()`; `values` goes through `ptCount_val` and `pt_v(idx)` per
  index, so the first failing index raises; `invert_if_negative` and `smooth` add their element
  before the value is looked at, so a rejected value leaves it behind.
"""

# Every closure defined in a loop below is called inside its own iteration.
# ruff: noqa: B023

import sys
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

from tests.oracle.chart_kit import (
    chart,
    embedded_workbooks,
    kids,
    parse_c,
    reopen,
    strip,
    xml,
)
from tests.oracle.harness import scenario

XCHARTS = (
    "c:areaChart",
    "c:barChart",
    "c:bubbleChart",
    "c:doughnutChart",
    "c:lineChart",
    "c:pieChart",
    "c:radarChart",
    "c:scatterChart",
)
CLASSLESS_3D = (
    "c:bar3DChart",
    "c:line3DChart",
    "c:ofPieChart",
    "c:pie3DChart",
    "c:stockChart",
    "c:surfaceChart",
    "c:surface3DChart",
    "c:area3DChart",
)


class Indexed:
    def __init__(self, n):
        self.n = n

    def __index__(self):
        return self.n


def ser_in(m, inner="", parent="c:barChart", head=True):
    """The `c:ser` of `<PARENT><c:ser>[idx, order]INNER</c:ser></PARENT>`."""
    lead = '<c:idx val="0"/><c:order val="0"/>' if head else ""
    root = parse_c(m, f"<{parent} {{ns}}><c:ser>{lead}{inner}</c:ser></{parent}>")
    return root[0]


def val_of(pts, cnt='<c:ptCount val="4"/>', tag="val"):
    return (
        f"<c:{tag}><c:numRef><c:numCache>{cnt}{pts}</c:numCache></c:numRef></c:{tag}>"
    )


def pt(idx, text):
    return f'<c:pt idx="{idx}"><c:v>{text}</c:v></c:pt>'


def mro_names(cls):
    return [k.__name__ for k in cls.__mro__]


def coll(m, c):
    """The `SeriesCollection` over the chart's plot area (what `chart.series` builds)."""
    return SeriesCollection_of(m, c._chartSpace.xpath(".//c:plotArea")[0])


def SeriesCollection_of(m, parent):
    return m.imp("chart.series").SeriesCollection(parent)


def series_of(m, ser):
    """The class `_SeriesFactory` picks, constructed directly from the module."""
    return m.imp("chart.series")._SeriesFactory(ser)


@scenario
def scn_series_subtype_errors(m, out):
    mod = m.imp("chart.series")
    prs, c = chart(m, "COLUMN_CLUSTERED")
    good = mod._SeriesFactory(c._chartSpace.xpath(".//c:ser")[0])
    m.record("good lookup", type(good).__name__)

    for tag in XCHARTS:
        ser = ser_in(m, parent=tag)
        m.attempt(
            f"factory {tag}", lambda ser=ser: type(mod._SeriesFactory(ser)).__name__
        )
        m.attempt(
            f"mro {tag}", lambda ser=ser: mro_names(type(mod._SeriesFactory(ser)))
        )
    for tag in (*CLASSLESS_3D, "c:plotArea", "c:fooChart"):
        ser = ser_in(m, parent=tag)
        m.attempt(
            f"factory {tag}", lambda ser=ser: type(mod._SeriesFactory(ser)).__name__
        )
        m.record(
            f"good again after {tag}", type(mod._SeriesFactory(good._ser)).__name__
        )

    loose = parse_c(m, "<c:ser {ns}><c:idx val='0'/></c:ser>")
    m.attempt("detached", mod._SeriesFactory, loose)
    m.attempt("None", mod._SeriesFactory, None)
    m.attempt("object", mod._SeriesFactory, object())
    m.attempt("no argument", mod._SeriesFactory)
    m.attempt("two arguments", mod._SeriesFactory, loose, loose)

    # through a collection: the plot area holds a chart element without an element class
    for tag in CLASSLESS_3D:
        area = parse_c(
            m,
            f"<c:plotArea {{ns}}><{tag}><c:ser><c:idx val='0'/><c:order val='0'/></c:ser></{tag}></c:plotArea>",
        )
        cl = mod.SeriesCollection(area)
        m.attempt(f"collection len {tag}", len, cl)
        m.attempt(f"collection [0] {tag}", lambda cl=cl: cl[0])

    # a removed series keeps answering from its detached subtree; its factory lookup fails
    _prs2, c2 = chart(m, "COLUMN_CLUSTERED")
    sers = c2._chartSpace.xpath(".//c:ser")
    held = mod.BarSeries(sers[1])
    m.record("held before", [held.index, str(held.name)])
    sers[1].getparent().remove(sers[1])
    m.record("held after removal", [held.index, str(held.name), len(coll(m, c2))])
    m.attempt("factory on removed", mod._SeriesFactory, sers[1])

    embedded_workbooks(m)
    again = reopen(m, prs, out, "series-subtype")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", [type(s).__name__ for s in coll(m, shape.chart)])
    return [type(s).__name__ for s in coll(m, c)]


@scenario
def scn_series_collection_indexing(m, out):
    prs, c = chart(m, "LINE_MARKERS", cats=3, series=3)
    sc = coll(m, c)
    m.record("type", type(sc).__name__)
    m.record("bases", mro_names(type(sc)))
    m.record("len", len(sc))
    m.record("names", [str(s.name) for s in sc])
    m.record("reversed", [str(s.name) for s in reversed(sc)])
    s0 = sc[0]
    m.record("fresh series each time", sc[0] is s0)
    m.record("element identity", sc[0]._element is s0._element)
    m.relate("two lookups", s0, sc[0])
    m.record("in", s0 in sc)
    m.record("count", sc.count(s0))
    m.attempt("index", sc.index, s0)
    m.record("kinds", [type(s).__name__ for s in sc])
    for label, key in (
        ("slice", slice(1, None)),
        ("float", 1.0),
        ("True", True),
        ("False", False),
        ("big", 10**30),
        ("-big", -(10**30)),
        ("3", 3),
        ("-3", -3),
        ("-4", -4),
        ("2", 2),
        ("str", "a"),
        ("None", None),
        ("index obj", Indexed(1)),
        ("index obj big", Indexed(10**30)),
        ("tuple", (0,)),
    ):
        m.attempt(f"[{label}]", lambda key=key: type(sc[key]).__name__)
    m.attempt("[1] name", lambda: str(sc[1].name))
    m.attempt("[-1] name", lambda: str(sc[-1].name))

    plot = SeriesCollection_of(m, c._chartSpace.xpath(".//c:plotArea/c:lineChart")[0])
    m.record("xChart collection", [len(plot), [str(s.name) for s in plot]])

    # a collection over a detached element and over a stand-in
    m.attempt(
        "object parent len",
        lambda: len(m.imp("chart.series").SeriesCollection(object())),
    )
    m.attempt(
        "None parent [0]", lambda: m.imp("chart.series").SeriesCollection(None)[0]
    )
    m.attempt("no parent", m.imp("chart.series").SeriesCollection)

    # failure after one good step, then recovery after an edit
    sers = c._chartSpace.xpath(".//c:ser")
    m.record("good step", str(sc[2].name))
    sers[2].getparent().remove(sers[2])
    m.record("after removal", [len(sc), [str(s.name) for s in sc]])
    m.attempt("[2] after removal", lambda: sc[2])

    embedded_workbooks(m)
    again = reopen(m, prs, out, "series-collection")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", [str(s.name) for s in coll(m, shape.chart)])
    return len(sc)


@scenario
def scn_series_props(m, out):
    mod = m.imp("chart.series")
    _prs, c = chart(m, "COLUMN_CLUSTERED", cats=4, series=2)
    bar = coll(m, c)[0]
    ser = bar._element

    # name
    m.record("name", str(bar.name))
    m.record("index", bar.index)
    m.record("index 2nd", coll(m, c)[1].index)
    for label, inner in (
        ("none", ""),
        ("lit", "<c:tx><c:v>lit</c:v></c:tx>"),
        (
            "ref",
            "<c:tx><c:strRef><c:strCache><c:ptCount val='2'/>"
            + pt(0, "A")
            + pt(1, "B")
            + "</c:strCache></c:strRef></c:tx>",
        ),
        (
            "empty v",
            "<c:tx><c:strRef><c:strCache>"
            + "<c:pt idx='0'><c:v/></c:pt>"
            + pt(1, "B")
            + "</c:strCache></c:strRef></c:tx>",
        ),
        (
            "nested",
            "<c:tx><c:strRef><c:extLst><c:pt><c:v>deep</c:v></c:pt></c:extLst></c:strRef></c:tx>",
        ),
        (
            "tail",
            "<c:tx>x<c:strRef><c:strCache><c:pt idx='0'><c:v>t</c:v></c:pt></c:strCache></c:strRef></c:tx>",
        ),
    ):
        s = mod.BarSeries(ser_in(m, inner))
        m.attempt(f"name {label}", lambda s=s: str(s.name))
    m.attempt(
        "index huge",
        lambda: (
            mod.BarSeries(
                parse_c(m, '<c:ser {ns}><c:idx val="99999999999999999999"/></c:ser>')
            ).index
        ),
    )
    m.attempt("index missing", lambda: mod.BarSeries(ser_in(m, head=False)).index)
    m.attempt(
        "index no val",
        lambda: mod.BarSeries(parse_c(m, "<c:ser {ns}><c:idx/></c:ser>")).index,
    )
    m.attempt(
        "index junk",
        lambda: mod.BarSeries(parse_c(m, '<c:ser {ns}><c:idx val="x"/></c:ser>')).index,
    )
    m.attempt("name of None", lambda: str(mod.BarSeries(None).name))
    m.attempt("index of None", lambda: mod.BarSeries(None).index)
    m.attempt("no argument", mod.BarSeries)
    m.attempt("two arguments", mod.BarSeries, ser, ser)
    m.record("instance state", sorted(k for k in vars(bar) if k.startswith("_")))
    m.attempt("name assign", setattr, bar, "name", "x")
    m.attempt("index assign", setattr, bar, "index", 3)

    # invert_if_negative
    m.record("inv kids", kids(ser))
    m.record("inv absent", bar.invert_if_negative)
    for label, value in (
        ("True", True),
        ("False", False),
        ("1", 1),
        ("0", 0),
        ("None", None),
        ("2", 2),
        ("x", "x"),
        ("1.0", 1.0),
        ("empty list", []),
    ):
        m.attempt(f"inv = {label}", setattr, bar, "invert_if_negative", value)
        m.record(f"inv xml {label}", [xml(e) for e in ser.xpath("c:invertIfNegative")])
        m.attempt(f"inv get {label}", lambda: bar.invert_if_negative)
    m.record("inv kids after", kids(ser))

    class Raises:
        def __bool__(self):
            raise RuntimeError("no bool")

    fresh = mod.BarSeries(ser_in(m, "<c:cat/><c:val/>"))
    m.attempt("inv raising bool", setattr, fresh, "invert_if_negative", Raises())
    m.record("inv raising bool kids", kids(fresh._element))
    m.attempt("inv del", delattr, bar, "invert_if_negative")

    # smooth
    prs2, c2 = chart(m, "LINE_MARKERS", cats=3, series=2)
    line = coll(m, c2)[0]
    lser = line._element
    m.record("smooth new chart", line.smooth)
    m.record("smooth kids", kids(lser))
    for label, value in (("False", False), ("True", True), ("0", 0), ("1", 1)):
        m.attempt(f"smooth = {label}", setattr, line, "smooth", value)
        m.record(f"smooth xml {label}", [xml(e) for e in lser.xpath("c:smooth")])
        m.attempt(f"smooth get {label}", lambda: line.smooth)
    bare = mod.LineSeries(
        ser_in(m, "<c:marker/><c:cat/><c:val/>", parent="c:lineChart")
    )
    m.record("smooth absent", bare.smooth)
    for label, value in (("x", "x"), ("None", None), ("2", 2), ("1.0", 1.0)):
        s = mod.LineSeries(
            ser_in(m, "<c:marker/><c:cat/><c:val/>", parent="c:lineChart")
        )
        m.attempt(f"smooth rejected {label}", setattr, s, "smooth", value)
        m.record(
            f"smooth rejected kids {label}",
            [xml(e) for e in s._element.xpath("c:smooth")],
        )
        m.attempt(f"smooth after rejected {label}", lambda s=s: s.smooth)
    m.attempt(
        "smooth bad attr",
        lambda: (
            mod.LineSeries(parse_c(m, '<c:ser {ns}><c:smooth val="x"/></c:ser>')).smooth
        ),
    )
    m.attempt("smooth del", delattr, line, "smooth")

    # lazyproperty members: identity and the XML they create
    for cls_name, kind in (
        ("LINE_MARKERS", "line"),
        ("XY_SCATTER", "xy"),
        ("BUBBLE", "bubble"),
        ("COLUMN_CLUSTERED", "bar"),
        ("RADAR", "radar"),
        ("PIE", "pie"),
    ):
        _prs, cx = chart(m, cls_name, cats=3, series=1)
        s = coll(m, cx)[0]
        e = s._element
        m.record(f"{kind} class", [type(s).__name__, mro_names(type(s))])
        before = kids(e)
        f = s.format
        m.record(f"{kind} format", [type(f).__name__, f is s.format, kids(e) == before])
        p = s.points
        m.record(
            f"{kind} points",
            [type(p).__name__, p is s.points, len(p), kids(e) == before],
        )
        if hasattr(s, "marker"):
            mk = s.marker
            m.record(
                f"{kind} marker", [type(mk).__name__, mk is s.marker, kids(e) == before]
            )
        else:
            m.attempt(f"{kind} marker", getattr, s, "marker")
        if hasattr(s, "data_labels"):
            m.record(f"{kind} dLbls before", kids(e))
            dl = s.data_labels
            m.record(
                f"{kind} data_labels", [type(dl).__name__, dl is s.data_labels, kids(e)]
            )
            m.record(f"{kind} dLbls xml", [xml(x) for x in e.xpath("c:dLbls")])
        else:
            m.attempt(f"{kind} data_labels", getattr, s, "data_labels")
        m.attempt(f"{kind} format assign", setattr, s, "format", 1)
        m.attempt(f"{kind} format del", delattr, s, "format")
    m.attempt("data_labels on stand-in", lambda: mod.BarSeries(object()).data_labels)
    m.attempt("format on None", lambda: mod.BarSeries(None).format)
    m.attempt("points on None", lambda: type(mod.BarSeries(None).points).__name__)
    m.attempt("marker on None", lambda: type(mod.LineSeries(None).marker).__name__)

    # XySeries.iter_values is a generator method
    _prs3, c3 = chart(m, "XY_SCATTER", cats=4, series=1)
    xs = coll(m, c3)[0]
    gen = xs.iter_values()
    m.record("iter type", type(gen).__name__)
    m.record(
        "iter generator",
        [hasattr(gen, "send"), hasattr(gen, "throw"), hasattr(gen, "close")],
    )
    m.record("iter next 1", next(gen))
    yv = xs._element.xpath("c:yVal//c:pt[@idx='2']/c:v")[0]
    yv.text = "99.5"
    m.record("iter next 2 sees edit", next(gen))
    m.record("iter rest", list(gen))
    m.attempt("iter after exhaustion", next, gen)
    m.record("iter send", [type(xs.iter_values()).__name__])
    g2 = xs.iter_values()
    m.attempt("send non-None first", g2.send, 1)
    g3 = xs.iter_values()
    m.record("send None", g3.send(None))
    m.attempt("throw", g3.throw, KeyError("boom"))
    m.attempt("next after throw", next, g3)
    g4 = xs.iter_values()
    m.record("g4 first", next(g4))
    m.record("g4 close", g4.close())
    m.attempt("next after close", next, g4)
    g5 = xs.iter_values()
    m.record("g5 name", [g5.__name__, g5.__qualname__])
    m.record("values", xs.values)
    m.record("values type", type(xs.values).__name__)
    m.attempt("values assign", setattr, xs, "values", ())
    m.attempt("iter_values 1 arg", xs.iter_values, 1)
    m.attempt(
        "iter lazy: no yVal",
        lambda: list(
            mod.XySeries(
                parse_c(m, "<c:ser {ns}><c:idx val='0'/></c:ser>")
            ).iter_values()
        ),
    )
    m.attempt("iter lazy: stand-in", lambda: list(mod.XySeries(object()).iter_values()))
    lazy = mod.XySeries(object()).iter_values()
    m.record("creation reads nothing", type(lazy).__name__)
    m.attempt("first next of stand-in", next, lazy)
    m.attempt("next after failure", next, lazy)

    class Override(mod.XySeries):
        def iter_values(self):
            yield 1.0
            yield 2.0

    m.record("override values", Override(xs._element).values)

    # BubbleSeries.points is a BubblePoints
    _prs4, c4 = chart(m, "BUBBLE", cats=3, series=1)
    bs = coll(m, c4)[0]
    m.record(
        "bubble",
        [type(bs).__name__, type(bs.points).__name__, len(bs.points), bs.values],
    )
    m.record("bubble mro", mro_names(type(bs)))

    embedded_workbooks(m)
    again = reopen(m, prs2, out, "series-props")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            for i, s in enumerate(coll(m, shape.chart)):
                m.record(f"reopened {i}", [str(s.name), s.index, s.smooth, s.values])
    return [line.smooth, bar.invert_if_negative]


@scenario(min_results=20)
def scn_sparse_indices_missing_cache(m, out):
    mod = m.imp("chart.series")

    def values(
        label,
        inner,
        cnt='<c:ptCount val="4"/>',
        pts="",
        parent="c:barChart",
        cls="BarSeries",
        tag="val",
    ):
        body = inner if inner is not None else val_of(pts, cnt, tag)
        s = getattr(mod, cls)(ser_in(m, body, parent=parent))
        m.attempt(f"values {label}", lambda: repr(s.values))

    values("gaps", None, pts=pt(2, "2.5") + pt(0, "1"))
    values("dup idx", None, pts=pt(0, "1") + pt(0, "9"))
    values(
        "pt past count", None, cnt='<c:ptCount val="2"/>', pts=pt(0, "1") + pt(5, "9")
    )
    values("count small", None, cnt='<c:ptCount val="1"/>', pts=pt(0, "1") + pt(1, "2"))
    values("two ptCounts", None, cnt='<c:ptCount val="2"/><c:ptCount val="5"/>')
    values("idx 01", None, pts=pt("01", "5") + pt(1, "7"))
    values("idx spaced", None, pts=pt(" 1 ", "5"))
    values("idx plus", None, pts=pt("+1", "5"))
    values("idx float", None, pts=pt("1.0", "5"))
    values("idx exp", None, pts=pt("1e0", "5"))
    values("idx negative", None, pts=pt("-1", "5"))
    values("idx missing attr", None, pts="<c:pt><c:v>5</c:v></c:pt>")
    values("idx junk", None, pts=pt("x", "5") + pt(1, "7"))
    values("no cache", "<c:val><c:numRef/></c:val>")
    values("no numRef", "<c:val/>")
    values("no val", "")
    values(
        "numLit",
        "<c:val><c:numLit><c:ptCount val='1'/><c:pt idx='0'><c:v>3</c:v></c:pt></c:numLit></c:val>",
    )
    values("no ptCount", None, cnt="", pts=pt(0, "1"))
    values("zero count", None, cnt='<c:ptCount val="0"/>', pts=pt(0, "1"))
    values("empty v", None, pts="<c:pt idx='0'><c:v/></c:pt>")
    values(
        "empty v after bad",
        None,
        pts="<c:pt idx='2'><c:v/></c:pt><c:pt idx='1'><c:v>x</c:v></c:pt>",
    )
    values("no v", None, pts="<c:pt idx='0'/>")
    values("v with child", None, pts="<c:pt idx='0'><c:v>1<c:x/>2</c:v></c:pt>")
    values("v with comment", None, pts="<c:pt idx='0'><c:v>1<!--c-->2</c:v></c:pt>")
    values("second v", None, pts="<c:pt idx='0'><c:v>1</c:v><c:v>2</c:v></c:pt>")
    values(
        "nested pt",
        None,
        cnt='<c:ptCount val="1"/>',
        pts="<c:x><c:pt idx='0'><c:v>8</c:v></c:pt></c:x>",
    )
    values("pie", None, parent="c:pieChart", cls="PieSeries", pts=pt(1, "4"))
    values("radar", None, parent="c:radarChart", cls="RadarSeries", pts=pt(3, "4"))
    values("area", None, parent="c:areaChart", cls="AreaSeries", pts=pt(0, "4"))
    values("line", None, parent="c:lineChart", cls="LineSeries", pts=pt(0, "4"))

    # XY and bubble read yVal
    for cls, parent in (
        ("XySeries", "c:scatterChart"),
        ("BubbleSeries", "c:bubbleChart"),
    ):
        for label, inner in (
            ("yVal gaps", val_of(pt(2, "2.5") + pt(0, "1"), tag="yVal")),
            ("xVal only", val_of(pt(0, "1"), tag="xVal")),
            ("no yVal", ""),
            ("yVal no cache", "<c:yVal><c:numRef/></c:yVal>"),
            ("both", val_of(pt(0, "1"), tag="xVal") + val_of(pt(1, "6"), tag="yVal")),
        ):
            s = getattr(mod, cls)(ser_in(m, inner, parent=parent))
            m.attempt(f"{cls} {label}", lambda s=s: repr(s.values))
            m.attempt(f"{cls} {label} iter", lambda s=s: repr(list(s.iter_values())))

    # a large count with two points: the length and the values only
    big = mod.BarSeries(
        ser_in(
            m, val_of(pt(0, "1.5") + pt(99999, "2.5"), cnt='<c:ptCount val="100000"/>')
        )
    )
    vals = big.values
    m.record(
        "100000 count", [len(vals), vals[0], vals[1], vals[99999], vals.count(None)]
    )

    # a failing index in the middle: the lowest failing idx raises, whatever the document order
    m.attempt(
        "first failing index",
        lambda: mod.BarSeries(ser_in(m, val_of(pt(3, "x") + pt(1, "y")))).values,
    )

    # an edit between two reads
    s = mod.BarSeries(
        ser_in(m, val_of(pt(0, "1") + pt(1, "2"), cnt='<c:ptCount val="2"/>'))
    )
    m.record("before edit", s.values)
    s._element.xpath(".//c:pt[@idx='1']/c:v")[0].text = "20"
    s._element.xpath(".//c:ptCount")[0].set("val", "3")
    m.record("after edit", s.values)

    prs, c = chart(m, "COLUMN_CLUSTERED", cats=5, series=2)
    for i, ser in enumerate(coll(m, c)):
        m.record(f"chart series {i}", ser.values)
    strip(coll(m, c)[0]._element.xpath(".//c:numCache")[0], "pt")
    m.record("chart series 0 stripped", coll(m, c)[0].values)
    embedded_workbooks(m)
    again = reopen(m, prs, out, "series-sparse")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", [s.values for s in coll(m, shape.chart)])


@scenario
def scn_number_text_through_cpython(m, out):
    mod = m.imp("chart.series")

    def v(text):
        s = mod.BarSeries(ser_in(m, val_of(pt(0, text), cnt='<c:ptCount val="1"/>')))
        return repr(s.values)

    for text in (
        " 1.5 ",
        "1_000",
        "+5",
        "nan",
        "NaN",
        "inf",
        "-Infinity",
        "1e400",
        "-1e400",
        "٣",
        "1" * 400,
        "0x10",
        "1,5",
        "abc",
        "1.5.5",
        "1e",
        ".5",
        "5.",
        "1__0",
        "_1",
        "1_",
        " 1",
        "\n2\t",
        "1۲",
        "１",
        "0.1",
        "1e-400",
        "123456789012345678901234567890",
        "1.7976931348623157e308",
        "1.7976931348623159e308",
        "-0",
        "infinity",
        "+nan",
    ):
        m.attempt(f"v {text[:12]!r}", v, text)
    for body in ("<c:v></c:v>", "<c:v/>", "<c:v> </c:v>"):
        s = mod.BarSeries(
            ser_in(
                m, val_of(f"<c:pt idx='0'>{body}</c:pt>", cnt='<c:ptCount val="1"/>')
            )
        )
        m.attempt(f"v {body}", lambda s=s: repr(s.values))

    def count(text):
        s = mod.BarSeries(ser_in(m, val_of("", cnt=f'<c:ptCount val="{text}"/>')))
        return len(s.values)

    for text in (
        "1_0",
        " 2 ",
        "+2",
        "٣",
        "-1",
        "2.0",
        "x",
        "",
        "0",
        "00",
        "-0",
        "+-1",
        "1__0",
        "0x2",
        "2e1",
        "²",
    ):
        m.attempt(f"ptCount {text!r}", count, text)

    limit = (
        sys.get_int_max_str_digits() if hasattr(sys, "get_int_max_str_digits") else None
    )
    if limit is not None:
        m.attempt("ptCount 5000 digits at the default limit", count, "9" * 5000)
        m.attempt("ptCount 4301 digits at the default limit", count, "9" * 4301)
        sys.set_int_max_str_digits(640)
        try:
            m.attempt("ptCount 700 digits at limit 640", count, "9" * 700)
            m.attempt("ptCount 640 digits at limit 640", count, "0" * 639 + "1")
            s = mod.BarSeries(
                parse_c(m, '<c:ser {ns}><c:idx val="' + "7" * 700 + '"/></c:ser>')
            )
            m.attempt("index 700 digits at limit 640", lambda: s.index)
        finally:
            sys.set_int_max_str_digits(limit)
        s = mod.BarSeries(
            parse_c(m, '<c:ser {ns}><c:idx val="' + "7" * 700 + '"/></c:ser>')
        )
        m.attempt("index 700 digits at the default", lambda: s.index == int("7" * 700))
        wide = mod.BarSeries(
            parse_c(m, '<c:ser {ns}><c:idx val="' + "7" * 5000 + '"/></c:ser>')
        )
        m.attempt("index 5000 digits", lambda: wide.index)

    # point-count reads of the element through the series, one per source
    for tag, cnt in (
        ("c:cat", "cat"),
        ("c:xVal", "xVal"),
        ("c:yVal", "yVal"),
        ("c:bubbleSize", "bubbleSize"),
    ):
        el = ser_in(
            m,
            f"<{tag}><c:numRef><c:numCache><c:ptCount val=' 3 '/></c:numCache></c:numRef></{tag}>",
        )
        m.attempt(
            f"{cnt}_ptCount_val",
            lambda el=el, cnt=cnt: getattr(el, f"{cnt}_ptCount_val"),
        )

    prs, c = chart(m, "COLUMN_CLUSTERED", cats=3, series=1)
    s = coll(m, c)[0]
    s._element.xpath(".//c:val//c:pt[@idx='1']/c:v")[0].text = "1_5"
    m.record("saved 1_5", s.values)
    embedded_workbooks(m)
    again = reopen(m, prs, out, "series-number-text")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", coll(m, shape.chart)[0].values)


CHART_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"

OTHER_ELEMENTS = (
    ("tc", "<a:tc {ns}/>"),
    ("dPt", "<c:dPt {ns}><c:idx val='3'/></c:dPt>"),
    ("barChart", "<c:barChart {ns}/>"),
    ("plotArea", "<c:plotArea {ns}/>"),
    ("smooth", "<c:smooth {ns} val='0'/>"),
    ("pt", "<c:pt {ns} idx='0'><c:v>1</c:v></c:pt>"),
    ("dLbl", "<c:dLbl {ns}><c:idx val='1'/></c:dLbl>"),
)


@scenario
def scn_series_negative_counts(m, out):
    mod = m.imp("chart.series")
    for text in (
        str(-(1 << 100)),
        "-1",
        str(-(2**63)),
        str(-(2**63) - 1),
        "-" + "9" * 40,
        "-0",
        "0",
    ):
        for cls_name, tag, parent in (
            ("BarSeries", "val", "c:barChart"),
            ("XySeries", "yVal", "c:scatterChart"),
            ("BubbleSeries", "yVal", "c:bubbleChart"),
        ):
            body = val_of(pt(0, "1"), cnt=f'<c:ptCount val="{text}"/>', tag=tag)
            series = getattr(mod, cls_name)(ser_in(m, body, parent=parent))
            label = f"{cls_name} count {text[:24]} ({len(text)})"
            m.attempt(label, lambda series=series: series.values)
            if hasattr(series, "iter_values"):
                m.attempt(
                    label + " iter",
                    lambda series=series: tuple(series.iter_values()),
                )
    prs, c = chart(m, "XY_SCATTER", cats=3, series=1)
    first = coll(m, c)[0]
    count = first._element.xpath("c:yVal//c:ptCount")[0]
    count.set("val", str(-(1 << 100)))
    m.attempt("chart negative", lambda: first.values)
    count.set("val", "3")
    embedded_workbooks(m)
    again = reopen(m, prs, out, "series-negative-count")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", coll(m, shape.chart)[0].values)


@scenario
def scn_series_xy_values_dispatch(m, out):
    mod = m.imp("chart.series")

    def ys(value, parent="c:scatterChart"):
        body = val_of(pt(0, value), cnt='<c:ptCount val="1"/>', tag="yVal")
        return ser_in(m, body, parent=parent)

    for cls_name in ("XySeries", "BubbleSeries"):
        base = getattr(mod, cls_name)
        m.record(f"{cls_name} plain", base(ys("1")).values)

        class Dynamic(base):
            def __getattribute__(self, name):
                if name == "iter_values":
                    return lambda: iter([99])
                return super().__getattribute__(name)

        m.attempt(f"{cls_name} dynamic", lambda: Dynamic(ys("1")).values)

        log = []

        class Flipping(base):
            def __getattribute__(self, name):
                if name in ("_element", "iter_values"):
                    log.append(name)
                if name == "_element":
                    return ys(str(log.count("_element")))
                return super().__getattribute__(name)

        flipping = Flipping(ys("0"))
        m.attempt(f"{cls_name} flipping element", lambda: flipping.values)
        m.record(f"{cls_name} read order", list(log))

        reads = []

        class StandIn(base):
            @property
            def _element(self):
                reads.append(1)
                return SimpleNamespace(
                    yVal=SimpleNamespace(ptCount_val=2, pt_v=lambda i: len(reads))
                )

            @_element.setter
            def _element(self, value):
                pass

        m.attempt(f"{cls_name} stand-in element", lambda: StandIn(ys("0")).values)
        m.record(f"{cls_name} stand-in reads", len(reads))

        other = base(ys("7"))

        class Borrow(base):
            def __getattribute__(self, name):
                if name == "iter_values":
                    return other.iter_values
                return super().__getattribute__(name)

        m.attempt(f"{cls_name} borrowed method", lambda: Borrow(ys("1")).values)

        class Hidden(base):
            def __getattribute__(self, name):
                if name == "iter_values":
                    raise LookupError("no values")
                return super().__getattribute__(name)

        m.attempt(f"{cls_name} lookup raises", lambda: Hidden(ys("1")).values)

        class Forwarding(base):
            def __getattribute__(self, name):
                return super().__getattribute__(name)

        m.attempt(f"{cls_name} forwarding", lambda: Forwarding(ys("4")).values)

        patched = base(ys("1"))
        patched.iter_values = lambda: iter([5])
        m.attempt(f"{cls_name} instance attribute", lambda: patched.values)
        del patched.iter_values
        m.attempt(f"{cls_name} instance attribute removed", lambda: patched.values)

        class Method(base):
            def iter_values(self):
                yield 8

        m.attempt(f"{cls_name} method override", lambda: Method(ys("1")).values)

    prs, c = chart(m, "XY_SCATTER", cats=3, series=1)
    first = coll(m, c)[0]
    m.record("chart values", first.values)
    embedded_workbooks(m)
    again = reopen(m, prs, out, "series-xy-dispatch")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", coll(m, shape.chart)[0].values)


@scenario
def scn_series_invert_setter_order(m, out):
    mod = m.imp("chart.series")

    def children(el):
        return [xml(x) for x in el.xpath("c:invertIfNegative")]

    for label, inner in (
        ("absent", "<c:cat/><c:val/>"),
        ("present", '<c:invertIfNegative val="0"/><c:cat/>'),
    ):
        for truth in (True, False):
            el = ser_in(m, inner)
            series = mod.BarSeries(el)
            seen = []

            class Truth:
                def __bool__(self, el=el, seen=seen, truth=truth):
                    seen.append(children(el))
                    return truth

            m.attempt(
                f"{label} {truth} set",
                setattr,
                series,
                "invert_if_negative",
                Truth(),
            )
            m.record(f"{label} {truth} seen", seen)
            m.record(f"{label} {truth} after", [kids(el), children(el)])

        el = ser_in(m, inner)
        series = mod.BarSeries(el)
        seen = []

        class Raising:
            def __bool__(self, el=el, seen=seen, series=series):
                seen.append([children(el), series.invert_if_negative])
                raise RuntimeError("no bool")

        m.attempt(f"{label} raising", setattr, series, "invert_if_negative", Raising())
        m.record(f"{label} raising seen", seen)
        m.record(f"{label} raising after", [kids(el), children(el)])

        el = ser_in(m, inner)
        series = mod.BarSeries(el)
        removed = []

        class Removing:
            def __bool__(self, el=el, removed=removed):
                for child in el.xpath("c:invertIfNegative"):
                    el.remove(child)
                    removed.append(child)
                return False

        m.attempt(
            f"{label} removing", setattr, series, "invert_if_negative", Removing()
        )
        m.record(
            f"{label} removing after",
            [kids(el), len(removed), [xml(x) for x in removed]],
        )

        el = ser_in(m, inner)
        holder = ser_in(m, "<c:cat/>")
        series = mod.BarSeries(el)

        class Moving:
            def __bool__(self, el=el, holder=holder):
                for child in el.xpath("c:invertIfNegative"):
                    holder.append(child)
                return False

        m.attempt(f"{label} moving", setattr, series, "invert_if_negative", Moving())
        m.record(f"{label} moving after", [kids(el), kids(holder), children(holder)])

    prs, c = chart(m, "COLUMN_CLUSTERED", cats=3, series=1)
    series = coll(m, c)[0]
    seen = []

    class OnChart:
        def __bool__(self):
            seen.append(kids(series._element))
            return False

    m.attempt("chart set", setattr, series, "invert_if_negative", OnChart())
    m.record("chart seen", seen)
    embedded_workbooks(m)
    again = reopen(m, prs, out, "series-invert-order")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            first = coll(m, shape.chart)[0]
            m.record("reopened", [first.invert_if_negative, children(first._element)])


@scenario
def scn_series_factory_dict_lookup(m, out):
    mod = m.imp("chart.series")
    bar = f"{{{CHART_NS}}}barChart"

    def parented(tag):
        return SimpleNamespace(getparent=lambda: SimpleNamespace(tag=tag))

    class HashRaises:
        def __hash__(self):
            raise RuntimeError("hash")

    class HashKeyError:
        def __hash__(self):
            raise KeyError("hash")

    class EqRaises(str):
        __hash__ = str.__hash__

        def __eq__(self, other):
            raise RuntimeError("eq")

    class EqKeyError(str):
        __hash__ = str.__hash__

        def __eq__(self, other):
            raise KeyError("eq")

    class Sub(str):
        pass

    class Matches:
        def __hash__(self):
            return hash(bar)

        def __eq__(self, other):
            return other == bar

        def __str__(self):
            return "matches"

    class StrRaises:
        def __str__(self):
            raise OSError("str")

    for label, tag in (
        ("list", []),
        ("dict", {}),
        ("set", set()),
        ("tuple one", (1,)),
        ("tuple two", (1, 2)),
        ("tuple empty", ()),
        ("None", None),
        ("int", 3),
        ("bytes", b"x"),
        ("str hit", bar),
        ("str miss", "x"),
        ("str prefixed", "c:barChart"),
        ("str subclass", Sub(bar)),
        ("hash raises", HashRaises()),
        ("hash KeyError", HashKeyError()),
        ("eq raises", EqRaises(bar)),
        ("eq KeyError", EqKeyError(bar)),
        ("equal object", Matches()),
        ("str raises", StrRaises()),
    ):
        m.attempt(
            label,
            lambda tag=tag: type(mod._SeriesFactory(parented(tag))).__name__,
        )

    def failing():
        raise KeyError("parent")

    m.attempt(
        "getparent KeyError",
        mod._SeriesFactory,
        SimpleNamespace(getparent=failing),
    )
    m.attempt("no tag", mod._SeriesFactory, SimpleNamespace(getparent=object))
    prs, c = chart(m, "COLUMN_CLUSTERED", cats=3, series=1)
    m.record("chart", type(coll(m, c)[0]).__name__)
    embedded_workbooks(m)
    again = reopen(m, prs, out, "series-factory-lookup")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", type(coll(m, shape.chart)[0]).__name__)


@scenario
def scn_series_native_element_members(m, out):
    mod = m.imp("chart.series")

    def assign(cls_name, member, value):
        return lambda el: setattr(getattr(mod, cls_name)(el), member, value)

    reads = (
        ("index", lambda el: mod.BarSeries(el).index),
        ("name", lambda el: str(mod.BarSeries(el).name)),
        ("values", lambda el: mod.BarSeries(el).values),
        ("xy values", lambda el: mod.XySeries(el).values),
        ("bubble values", lambda el: mod.BubbleSeries(el).values),
        ("iter", lambda el: tuple(mod.XySeries(el).iter_values())),
        ("invert", lambda el: mod.BarSeries(el).invert_if_negative),
        ("invert set", assign("BarSeries", "invert_if_negative", False)),
        ("smooth", lambda el: mod.LineSeries(el).smooth),
        ("smooth set", assign("LineSeries", "smooth", False)),
        ("data_labels", lambda el: type(mod.BarSeries(el).data_labels).__name__),
        ("points", lambda el: type(mod.BarSeries(el).points).__name__),
        ("format", lambda el: type(mod.BarSeries(el).format).__name__),
        ("collection len", lambda el: len(mod.SeriesCollection(el))),
        ("collection [0]", lambda el: type(mod.SeriesCollection(el)[0]).__name__),
        ("factory", lambda el: type(mod._SeriesFactory(el)).__name__),
    )
    for element_label, text in OTHER_ELEMENTS:
        for read_label, read in reads:
            el = parse_c(m, text)
            m.attempt(f"{element_label} {read_label}", read, el)
            m.record(f"{element_label} {read_label} xml", xml(el))

    prs, c = chart(m, "COLUMN_CLUSTERED", cats=3, series=1)
    area = c._chartSpace.xpath(".//c:plotArea/c:barChart")[0]
    labels = mod.BarSeries(area).data_labels
    m.record("barChart labels", [type(labels).__name__, kids(area)])
    embedded_workbooks(m)
    again = reopen(m, prs, out, "series-native-members")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            found = shape.chart._chartSpace.xpath(".//c:plotArea/c:barChart")[0]
            m.record("reopened", kids(found))


@scenario
def scn_series_smooth_equal_objects(m, out):
    """`CT_Boolean.val`'s setter compares the value in the interpreter: `value == True` removes the
    attribute, `value not in (True, False)` raises with `'%s' % value`, and `{True: "1", False:
    "0"}[value]` spells the rest; `c:smooth` is added before any of it runs."""
    mod = m.imp("chart.series")

    def line(inner="<c:cat/><c:val/>"):
        return mod.LineSeries(ser_in(m, inner, parent="c:lineChart"))

    def smooth_xml(series):
        return [xml(x) for x in series._element.xpath("c:smooth")]

    class Equal:
        """Equal to `target` only; `hashed` picks the dictionary entry it reaches."""

        def __init__(self, log, series, target, hashed):
            self.log = log
            self.series = series
            self.target = target
            self.hashed = hashed

        def note(self, name):
            self.log.append([name, smooth_xml(self.series)])

        def __eq__(self, other):
            self.note(f"eq {other!r}")
            return other is self.target

        def __hash__(self):
            self.note("hash")
            if self.hashed is None:
                raise TypeError("unhashable on purpose")
            return self.hashed

        def __bool__(self):
            self.note("bool")
            return False

        def __repr__(self):
            self.note("repr")
            return "Equal()"

        def __str__(self):
            self.note("str")
            return "as text"

    class Unhashable:
        __hash__ = None

        def __init__(self, log, series, target):
            self.log = log
            self.series = series
            self.target = target

        def __eq__(self, other):
            self.log.append([f"eq {other!r}", smooth_xml(self.series)])
            return other is self.target

    class Raising:
        def __eq__(self, other):
            raise RuntimeError("eq")

        __hash__ = object.__hash__

    class Answers:
        """`__eq__` answers an object whose truth is taken."""

        def __init__(self, answer):
            self.answer = answer

        def __eq__(self, other):
            return self.answer

        def __hash__(self):
            return hash(True)

        def __str__(self):
            return "answers"

    class BadStr:
        def __str__(self):
            raise OSError("str")

    class MyInt(int):
        pass

    class MyStr(str):
        pass

    for start_label, inner in (
        ("absent", "<c:cat/><c:val/>"),
        ("false", '<c:cat/><c:val/><c:smooth val="0"/>'),
    ):
        for label, build in (
            ("equals True", lambda log, s: Equal(log, s, True, 1)),
            ("equals True unhashable", lambda log, s: Unhashable(log, s, True)),
            ("equals False hashed False", lambda log, s: Equal(log, s, False, 0)),
            ("equals False hashed True", lambda log, s: Equal(log, s, False, 1)),
            ("equals False hash raises", lambda log, s: Equal(log, s, False, None)),
            ("equals False unhashable", lambda log, s: Unhashable(log, s, False)),
            ("equals neither", lambda log, s: Equal(log, s, None, 1)),
            ("eq raises", lambda log, s: Raising()),
            ("eq answers yes", lambda log, s: Answers("yes")),
            ("eq answers empty", lambda log, s: Answers("")),
            ("str raises", lambda log, s: BadStr()),
            ("int subclass 0", lambda log, s: MyInt(0)),
            ("int subclass 1", lambda log, s: MyInt(1)),
            ("int subclass 2", lambda log, s: MyInt(2)),
            ("str subclass", lambda log, s: MyStr("1")),
            ("Decimal 0", lambda log, s: Decimal(0)),
            ("Decimal 1", lambda log, s: Decimal(1)),
            ("Fraction 0", lambda log, s: Fraction(0)),
            ("complex 1", lambda log, s: complex(1, 0)),
            ("tuple one", lambda log, s: (1,)),
            ("tuple two", lambda log, s: (1, 2)),
            ("list", lambda log, s: []),
            ("object", lambda log, s: SimpleNamespace(a=1)),
            ("None", lambda log, s: None),
            ("huge", lambda log, s: 10**30),
        ):
            series = line(inner)
            log = []
            value = build(log, series)
            tag = f"{start_label} {label}"
            m.attempt(tag, setattr, series, "smooth", value)
            m.record(tag + " calls", list(log))
            m.record(tag + " xml", smooth_xml(series))

    # the element is added first even when the comparison removes it
    series = line()
    removed = []

    class Removing:
        def __eq__(self, other):
            for child in series._element.xpath("c:smooth"):
                series._element.remove(child)
                removed.append(child)
            return other is False

        def __hash__(self):
            return 0

    m.attempt("removing", setattr, series, "smooth", Removing())
    m.record(
        "removing after",
        [kids(series._element), [xml(x) for x in removed]],
    )
    stand_in = SimpleNamespace(val=None)
    series = mod.LineSeries(SimpleNamespace(get_or_add_smooth=lambda: stand_in))
    sentinel = Answers("yes")
    m.attempt("stand-in", setattr, series, "smooth", sentinel)
    m.record("stand-in value is the object", stand_in.val is sentinel)

    prs, c = chart(m, "LINE_MARKERS", cats=3, series=2)
    first, second = coll(m, c)[0], coll(m, c)[1]
    log = []
    m.attempt("chart true", setattr, first, "smooth", Equal(log, first, True, 1))
    m.attempt("chart false", setattr, second, "smooth", Equal(log, second, False, 0))
    m.record("chart xml", [smooth_xml(first), smooth_xml(second)])
    embedded_workbooks(m)
    again = reopen(m, prs, out, "series-smooth-equal")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", [s.smooth for s in coll(m, shape.chart)])


@scenario
def scn_series_values_shortcut_and_iterator(m, out):
    """`iter_values` asks `range` for one iterator, and `values` runs whatever the class that
    defines `iter_values` holds now."""
    import builtins

    mod = m.imp("chart.series")
    log = []

    class Once:
        def __init__(self, items):
            self.items = iter(items)
            self.asked = 0

        def __iter__(self):
            self.asked += 1
            log.append(f"iter {self.asked}")
            if self.asked > 1:
                raise RuntimeError("iter called twice")
            return self

        def __next__(self):
            return next(self.items)

    element = SimpleNamespace(
        yVal=SimpleNamespace(ptCount_val=2, pt_v=lambda idx: idx * 1.5)
    )
    it = mod.XySeries(element).iter_values()
    real = builtins.range
    got = []
    builtins.range = lambda *args: Once(real(*args))
    try:
        for _turn in (0, 1, 2):
            try:
                got.append(next(it))
            except Exception as exc:  # noqa: BLE001
                got.append(type(exc).__name__)
    finally:
        builtins.range = real
    m.record("values over a once-only iterator", got)
    m.record("iterator log", log)

    ser = parse_c(
        m,
        "<c:ser {ns}><c:yVal><c:numRef><c:numCache><c:ptCount val='1'/>"
        "<c:pt idx='0'><c:v>1</c:v></c:pt></c:numCache></c:numRef></c:yVal></c:ser>",
    )
    for cls in (mod.XySeries, mod.BubbleSeries):
        owner = next(k for k in cls.__mro__ if "iter_values" in k.__dict__)
        saved = owner.__dict__["iter_values"]
        owner.iter_values = lambda self: iter([99.0])
        try:
            m.attempt(f"{cls.__name__} defining class patched", lambda: cls(ser).values)
        finally:
            owner.iter_values = saved
        m.record(f"{cls.__name__} restored", cls(ser).values)
    return 1
