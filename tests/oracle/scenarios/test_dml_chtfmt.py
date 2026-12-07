"""`pptx.dml.chtfmt.ChartFormat`: `fill` and `line` over every parent element kind that declares
`c:spPr`, and what each read leaves in the tree.

Probes of python-pptx 1.0.2 (CPython 3.13, 2026-11-22): each of `fill` and `line` runs
`get_or_add_spPr()` on the parent on first read, so the position of `c:spPr` is the parent class's;
the value is cached on the proxy; `ChartFormat(None).fill` is
`AttributeError: 'NoneType' object has no attribute 'get_or_add_spPr'`.
"""

# ruff: noqa: B018, B023

from tests.oracle.chart_kit import kids, parse_c, reopen, xml
from tests.oracle.harness import scenario

PARENTS = (
    (
        "ser",
        "<c:ser {ns}><c:idx val='0'/><c:order val='0'/><c:tx/><c:marker/><c:cat/><c:val/></c:ser>",
    ),
    ("ser bare", "<c:ser {ns}><c:idx val='0'/><c:order val='0'/></c:ser>"),
    ("dPt", "<c:dPt {ns}><c:idx val='1'/><c:marker/></c:dPt>"),
    ("dPt idx only", "<c:dPt {ns}><c:idx val='1'/></c:dPt>"),
    ("marker", "<c:marker {ns}><c:symbol val='circle'/><c:size val='9'/></c:marker>"),
    ("marker empty", "<c:marker {ns}/>"),
    (
        "valAx",
        (
            "<c:valAx {ns}><c:axId val='1'/><c:scaling/><c:delete val='0'/><c:axPos val='l'/>"
            "<c:tickLblPos val='nextTo'/><c:crossAx val='2'/><c:crosses val='autoZero'/></c:valAx>"
        ),
    ),
    (
        "catAx",
        (
            "<c:catAx {ns}><c:axId val='1'/><c:scaling/><c:delete val='0'/><c:axPos val='b'/>"
            "<c:majorTickMark val='out'/><c:tickLblPos val='nextTo'/><c:txPr/><c:crossAx val='2'/>"
            "</c:catAx>"
        ),
    ),
    (
        "dateAx",
        (
            "<c:dateAx {ns}><c:axId val='1'/><c:scaling/><c:delete val='0'/><c:axPos val='b'/>"
            "<c:tickLblPos val='nextTo'/><c:crossAx val='2'/></c:dateAx>"
        ),
    ),
    ("majorGridlines", "<c:majorGridlines {ns}/>"),
    ("title", "<c:title {ns}><c:layout/><c:overlay val='0'/></c:title>"),
    ("title with txPr", "<c:title {ns}><c:tx/><c:overlay val='0'/><c:txPr/></c:title>"),
    ("dLbl", "<c:dLbl {ns}><c:idx val='0'/><c:txPr/></c:dLbl>"),
    (
        "with spPr",
        "<c:ser {ns}><c:idx val='0'/><c:order val='0'/><c:spPr><a:ln/></c:spPr></c:ser>",
    ),
    ("plotArea", "<c:plotArea {ns}><c:layout/></c:plotArea>"),
    ("legend", "<c:legend {ns}><c:legendPos val='r'/></c:legend>"),
)


def sers(c):
    return c._chartSpace.xpath(".//c:ser")


@scenario
def scn_chart_format_creates_spPr(m, out):
    fmt_cls = m.imp("dml.chtfmt").ChartFormat
    color = m.imp("dml.color")

    for label, text in PARENTS:
        el = parse_c(m, text)
        fmt = fmt_cls(el)
        m.record(label + " before", kids(el))
        m.attempt(
            label + " fill", lambda: [type(fmt.fill).__name__, fmt.fill is fmt.fill]
        )
        m.record(label + " after fill", xml(el))
        m.attempt(label + " fill type", lambda: fmt.fill.type)
        m.attempt(
            label + " line", lambda: [type(fmt.line).__name__, fmt.line is fmt.line]
        )
        m.record(label + " after line", xml(el))
        m.record(label + " kids", kids(el))
        m.attempt(label + " fill assign", setattr, fmt, "fill", 1)
        m.attempt(label + " line delete", delattr, fmt, "line")

    # a read of line first, then fill, on a fresh parent: the order does not matter for the tree
    el = parse_c(m, PARENTS[0][1])
    fmt = fmt_cls(el)
    m.attempt("line first", lambda: type(fmt.line).__name__)
    m.record("line first kids", kids(el))
    m.attempt("then fill", lambda: type(fmt.fill).__name__)
    m.record("line then fill", xml(el))

    # writing through the proxies
    el = parse_c(m, PARENTS[0][1])
    fmt = fmt_cls(el)
    fmt.fill.solid()
    fmt.fill.fore_color.rgb = color.RGBColor(0x12, 0x34, 0x56)
    m.record("written", xml(el))
    m.attempt("fill type written", lambda: fmt.fill.type)
    fmt.fill.background()
    m.record("background", xml(el))

    # class facts and foreign elements
    m.record(
        "class",
        [
            fmt_cls.__name__,
            [k.__name__ for k in fmt_cls.__mro__],
            [k.__name__ for k in fmt_cls.__bases__],
        ],
    )
    m.attempt("hash", hash, fmt)
    m.relate("same element", fmt, fmt_cls(el))
    m.relate("same instance", fmt, fmt)
    m.relate("other element", fmt, fmt_cls(parse_c(m, PARENTS[0][1])))
    m.attempt("no element", fmt_cls)
    m.attempt("none fill", lambda: fmt_cls(None).fill)
    m.attempt("none line", lambda: fmt_cls(None).line)
    m.attempt("object fill", lambda: fmt_cls(object()).fill)
    m.attempt("object line", lambda: fmt_cls(object()).line)

    # failure after one recorded good step: a parent that declares no spPr
    plot = parse_c(m, "<c:plotArea {ns}><c:layout/></c:plotArea>")
    good = fmt_cls(parse_c(m, PARENTS[0][1]))
    m.record("good step", type(good.fill).__name__)
    m.attempt("plotArea fill", lambda: fmt_cls(plot).fill)
    m.record("plotArea untouched", xml(plot))

    # save and reopen through a real chart
    prs = m.root.Presentation(m.fixture("cht-series.pptx"))
    c = next(s.chart for s in prs.slides[0].shapes if s.has_chart)
    first, second = sers(c)[:2]
    f1 = fmt_cls(first)
    f1.fill.solid()
    f1.fill.fore_color.rgb = color.RGBColor(0xAA, 0xBB, 0xCC)
    fmt_cls(second).line
    again = reopen(m, prs, out, "chart-format")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            for i, el in enumerate(sers(shape.chart)):
                reopened = fmt_cls(el)
                m.record(f"reopened {i} before", kids(el))
                m.attempt(f"reopened {i} fill type", lambda: reopened.fill.type)
                m.record(f"reopened {i} after", kids(el))
