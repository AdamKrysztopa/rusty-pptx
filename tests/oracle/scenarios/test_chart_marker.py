"""`pptx.chart.marker.Marker`: `size`, `style` and `format` of a marker on a series and on a data
point, on the XML an upstream chart carries.

Probes of python-pptx 1.0.2 (CPython 3.13, 2026-11-22) behind the scenario:
  the getters create nothing; the setters create `c:marker`, remove the old child and only then
  validate, so a rejected value leaves `<c:marker><c:size/></c:marker>` (or `<c:symbol/>`) behind;
  `size = None` removes `c:size` and keeps `c:marker`; `format` always creates `c:marker`.
"""

# ruff: noqa: B018, B023

import numbers
import sys
from decimal import Decimal
from fractions import Fraction

from tests.oracle.chart_kit import kids, parse_c, reopen, strip, xml
from tests.oracle.harness import scenario


class MyInt(int):
    """An int subclass: `%d` formatting and the integral check both accept it."""


class BadStr(int):
    def __str__(self):
        raise RuntimeError("boom")


class BadRepr(int):
    def __repr__(self):
        raise RuntimeError("repr boom")


class Watched(int):
    """Records each text conversion with the marker XML at that moment."""

    log = []  # noqa: RUF012
    look = None

    def __str__(self):
        Watched.log.append(["str", Watched.look()])
        return int.__str__(self)

    def __repr__(self):
        Watched.log.append(["repr", Watched.look()])
        return int.__repr__(self)


class Index:
    """An integer that is no int subclass, registered as `numbers.Integral`."""

    def __init__(self, n):
        self.n = n

    def __int__(self):
        return self.n

    __index__ = __int__

    def __lt__(self, other):
        return self.n < other

    def __gt__(self, other):
        return self.n > other

    def __str__(self):
        return str(self.n)


numbers.Integral.register(Index)


def sers(c):
    return c._chartSpace.xpath(".//c:ser")


def marker_xml(holder):
    return [xml(el) for el in holder.xpath("c:marker")]


def name_of(value):
    if hasattr(value, "name") and hasattr(value, "value"):
        return f"{type(value).__name__}.{value.name}"
    if isinstance(value, Index):
        return f"Index:{value.n}"
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{type(value).__name__}:{int.__repr__(value)}"
    return f"{type(value).__name__}:{str(value)[:30]}"


def drive(m, label, marker, holder, attr, values):
    for i, value in enumerate(values):
        tag = f"{label} {attr} {i} {name_of(value)}"
        m.attempt(tag + " set", setattr, marker, attr, value)
        m.record(tag + " xml", marker_xml(holder))
        m.attempt(tag + " get", getattr, marker, attr)


def sizes():
    return [2, 72, 9, 1, 73, True, False, 2.0, "5", 10**30, -1, MyInt(7), None, 5]


def styles(m):
    enum = m.imp("enum.chart")
    members = list(enum.XL_MARKER_STYLE)
    return [
        *members,
        None,
        8,
        True,
        5.0,
        "circle",
        enum.XL_CHART_TYPE.PIE,
        enum.XL_MARKER_STYLE.CIRCLE,
    ]


def bare_series(m):
    """The first series of the line chart of `cht-marker-props.pptx`, its `c:marker` removed."""
    prs = m.root.Presentation(m.fixture("cht-marker-props.pptx"))
    c = next(s.chart for s in prs.slides[0].shapes if s.has_chart)
    ser = sers(c)[0]
    strip(ser, "marker")
    return prs, c, ser


@scenario
def scn_marker_props(m, out):
    marker_cls = m.imp("chart.marker").Marker

    # (a) positive: a series without c:marker; reads create nothing, then every setter on it
    _prs, _c, ser = bare_series(m)
    mk = marker_cls(ser)
    m.record("bare kids", kids(ser))
    m.attempt("bare size", getattr, mk, "size")
    m.attempt("bare style", getattr, mk, "style")
    m.record("bare kids after reads", kids(ser))
    drive(m, "ser", mk, ser, "size", sizes())
    drive(m, "ser", mk, ser, "style", styles(m))
    drive(m, "ser again", mk, ser, "size", [2, 72])
    m.record("ser final", marker_xml(ser))

    # child order inside c:marker: symbol, size, spPr
    _prs, _c, ser2 = bare_series(m)
    mk2 = marker_cls(ser2)
    enum = m.imp("enum.chart")
    mk2.size = 9
    mk2.style = enum.XL_MARKER_STYLE.SQUARE
    mk2.size = 5
    m.record("order", marker_xml(ser2))
    mk2.format
    m.record("order with spPr", marker_xml(ser2))
    mk2.style = enum.XL_MARKER_STYLE.DIAMOND
    mk2.size = None
    m.record("order after removals", marker_xml(ser2))

    # values equal to a member without being ints, and int subclasses with callbacks
    _prs, _c, ser_n = bare_series(m)
    mk_n = marker_cls(ser_n)
    drive(
        m,
        "numeric",
        mk_n,
        ser_n,
        "style",
        [
            Fraction(8, 1),
            Decimal(8),
            complex(8, 0),
            Fraction(17, 2),
            Decimal("8.5"),
        ],
    )

    # int subclasses with callbacks: what is called, when, and what a failure leaves
    _prs, _c, ser_w = bare_series(m)
    mk_w = marker_cls(ser_w)
    Watched.look = lambda: marker_xml(ser_w)
    for attr, values in (
        (
            "size",
            [
                9,
                BadStr(7),
                8,
                BadRepr(7),
                BadRepr(99),
                BadStr(99),
                Watched(9),
                Watched(99),
                Index(6),
                Index(99),
            ],
        ),
        ("style", [BadRepr(8), BadRepr(99), BadStr(8), Watched(5), Watched(99)]),
    ):
        Watched.log = []
        drive(m, "callbacks", mk_w, ser_w, attr, values)
        m.record(f"callbacks {attr} trace", Watched.log)

    # (c) the same on a c:dPt parent, and a series with siblings around c:marker
    _prs, _c3, ser3 = bare_series(m)
    dpt = ser3.get_or_add_dPt_for_point(1)
    m.record("dPt before", xml(dpt))
    mk3 = marker_cls(dpt)
    m.attempt("dPt size", getattr, mk3, "size")
    m.record("dPt after read", xml(dpt))
    drive(m, "dPt", mk3, dpt, "size", [7, 1, 73, None, 3])
    drive(m, "dPt", mk3, dpt, "style", [enum.XL_MARKER_STYLE.STAR, "x", None])
    mk3.format
    m.record("dPt after format", xml(dpt))

    for label, text in (
        (
            "crowded ser",
            (
                "<c:ser {ns}><c:idx val='0'/><c:order val='0'/><c:tx/><c:spPr/>"
                "<c:invertIfNegative val='0'/><c:pictureOptions/><c:dPt><c:idx val='1'/></c:dPt>"
                "<c:dLbls/><c:cat/><c:val/><c:smooth val='0'/></c:ser>"
            ),
        ),
        (
            "xy ser",
            (
                "<c:ser {ns}><c:idx val='0'/><c:order val='0'/><c:spPr/><c:xVal/><c:yVal/>"
                "<c:smooth val='0'/></c:ser>"
            ),
        ),
        (
            "bubble ser",
            (
                "<c:ser {ns}><c:idx val='0'/><c:order val='0'/><c:invertIfNegative val='0'/>"
                "<c:xVal/><c:yVal/><c:bubbleSize/><c:bubble3D val='0'/></c:ser>"
            ),
        ),
        (
            "dPt crowded",
            (
                "<c:dPt {ns}><c:idx val='1'/><c:invertIfNegative val='0'/><c:bubble3D val='0'/>"
                "<c:explosion val='5'/><c:spPr/><c:pictureOptions/></c:dPt>"
            ),
        ),
    ):
        el = parse_c(m, text)
        crowded = marker_cls(el)
        m.attempt(label + " format", lambda: type(crowded.format).__name__)
        m.record(label + " kids", kids(el))
        el2 = parse_c(m, text)
        crowded2 = marker_cls(el2)
        m.attempt(label + " size", setattr, crowded2, "size", 4)
        m.attempt(label + " style", setattr, crowded2, "style", enum.XL_MARKER_STYLE.X)
        m.record(label + " kids via setters", kids(el2))

    # (d) malformed reads
    for frag in (
        "<c:size/>",
        '<c:size val="abc"/>',
        '<c:size val="1"/>',
        '<c:size val=" 7 "/>',
        '<c:size val="7.0"/>',
        '<c:size val="5"/><c:size val="6"/>',
        "<c:symbol/>",
        '<c:symbol val="bogus"/>',
        '<c:symbol val="picture"/>',
        '<c:symbol val="auto"/>',
    ):
        el = parse_c(m, "<c:ser {ns}><c:marker>" + frag + "</c:marker></c:ser>")
        bad = marker_cls(el)
        m.attempt("malformed " + frag + " size", getattr, bad, "size")
        m.attempt("malformed " + frag + " style", getattr, bad, "style")

    # (e) format: creates c:marker once, caches, wraps the same element
    _prs, _c, ser5 = bare_series(m)
    mk5 = marker_cls(ser5)
    m.record("format before", kids(ser5))
    fmt = mk5.format
    m.record("format after", kids(ser5))
    m.record(
        "format facts",
        [
            type(fmt).__name__,
            mk5.format is fmt,
            fmt._element is ser5.xpath("c:marker")[0],
            fmt._element.tag.split("}")[1],
        ],
    )
    m.attempt("format assign", setattr, mk5, "format", 1)
    m.attempt("format delete", delattr, mk5, "format")
    m.record("format kids after failed assign", kids(ser5))

    # class facts
    m.record(
        "class",
        [
            marker_cls.__name__,
            [k.__name__ for k in marker_cls.__mro__],
            [k.__name__ for k in marker_cls.__bases__],
        ],
    )
    m.attempt("hash", hash, mk5)
    m.relate("same element", mk5, marker_cls(ser5))
    m.relate("same instance", mk5, mk5)
    m.attempt("no element", marker_cls)
    m.attempt("none size", lambda: marker_cls(None).size)
    m.attempt("none style", lambda: marker_cls(None).style)
    m.attempt("none format", lambda: marker_cls(None).format)
    m.attempt("object size", lambda: marker_cls(object()).size)
    m.attempt("object style", lambda: marker_cls(object()).style)
    plot = parse_c(m, "<c:plotArea {ns}><c:layout/></c:plotArea>")
    on_plot = marker_cls(plot)
    m.attempt("plotArea size", getattr, on_plot, "size")
    m.attempt("plotArea style", getattr, on_plot, "style")
    m.attempt("plotArea set size", setattr, on_plot, "size", 5)
    m.attempt("plotArea set style", setattr, on_plot, "style", None)
    m.attempt("plotArea format", lambda: on_plot.format)
    m.record("plotArea xml", xml(plot))

    # huge integers against the interpreter's digit limit
    limit = (
        sys.get_int_max_str_digits() if hasattr(sys, "get_int_max_str_digits") else None
    )
    if limit is not None:
        _prs, _c, ser6 = bare_series(m)
        mk6 = marker_cls(ser6)
        sys.set_int_max_str_digits(640)
        try:
            m.attempt("digit limit 10**700", setattr, mk6, "size", 10**700)
            m.attempt("digit limit 10**600", setattr, mk6, "size", 10**600)
        finally:
            sys.set_int_max_str_digits(limit)
        m.record("digit limit xml", marker_xml(ser6))

    # (f) failure after one recorded good step
    _prs, _c, ser7 = bare_series(m)
    mk7 = marker_cls(ser7)
    mk7.size = 12
    m.record("failure good step", [marker_xml(ser7), mk7.size])
    m.attempt("failure step", setattr, mk7, "size", 73)
    m.record("failure xml", marker_xml(ser7))
    m.attempt("failure getter", getattr, mk7, "size")
    mk7.size = 13
    m.record("failure recovered", [marker_xml(ser7), mk7.size])

    # (g) save and reopen
    prs8, c8, ser8 = bare_series(m)
    mk8 = marker_cls(ser8)
    mk8.size = 11
    mk8.style = enum.XL_MARKER_STYLE.TRIANGLE
    second = sers(c8)[1]
    marker_cls(second).size = 3
    marker_cls(second).format
    again = reopen(m, prs8, out, "marker-props")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            both = sers(shape.chart)
            for i, el in enumerate(both):
                reopened = marker_cls(el)
                m.record(
                    f"reopened {i}",
                    [reopened.size, reopened.style, marker_xml(el)],
                )
