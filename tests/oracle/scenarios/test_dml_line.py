"""`pptx.dml.line`: `LineFormat` width, dash style, fill and colour, and its shape-level access."""

import inspect

from tests.oracle.dml_kit import fresh, sp_pr, tag, xml
from tests.oracle.harness import scenario

WIDTHS = [
    0,
    1,
    12700,
    9525,
    -1,
    -12700,
    2147483647,
    2147483648,
    20116800,
    20116801,
    0.0,
    1.5,
    12700.9,
    True,
    False,
    None,
    "12700",
    "x",
    [1],
    float("nan"),
    float("inf"),
    10**30,
    b"1",
    1j,
]


class IntLike(int):
    pass


@scenario
def scn_line_width_dash_fill(m, out):
    util = m.imp("util")
    MSO_LINE = m.imp("enum.dml").MSO_LINE
    _prs, _slide, shape = fresh(m)
    line = shape.line
    m.record(
        "access",
        [
            line is shape.line,
            type(line).__name__,
            shape.ln,
            xml(shape.element.xpath("p:spPr")[0]),
        ],
    )
    m.record("width none", [line.width, type(line.width).__name__, line.dash_style])
    m.record("xml after reads", xml(sp_pr(shape)))
    for value in WIDTHS + [
        util.Pt(1),
        util.Emu(5),
        util.Inches(1),
        util.Cm(1),
        util.Mm(1),
        IntLike(12700),
    ]:
        _prs_w, _slide, shape_w = fresh(m)
        label = f"{type(value).__name__} {value!r}"[:50]
        m.attempt(f"width set {label}", setattr, shape_w.line, "width", value)
        m.attempt(
            f"width get {label}",
            lambda s=shape_w: [s.line.width, type(s.line.width).__name__],
        )
        m.record(f"width xml {label}", xml(sp_pr(shape_w)))
    for member in list(MSO_LINE):
        _prs_d, _slide, shape_d = fresh(m)
        m.attempt(
            f"dash set {member.name}", setattr, shape_d.line, "dash_style", member
        )
        m.attempt(f"dash get {member.name}", lambda s=shape_d: s.line.dash_style)
        m.record(f"dash xml {member.name}", xml(sp_pr(shape_d)))
    for label, value in (
        ("str", "dash"),
        ("int", 3),
        ("float", 1.5),
        ("tuple", (1,)),
        ("object", object()),
        ("None", None),
    ):
        _prs_d, _slide, shape_d = fresh(m)
        shape_d.line.dash_style = MSO_LINE.DASH
        m.attempt(f"dash {label}", setattr, shape_d.line, "dash_style", value)
        m.record(f"dash {label} xml", xml(sp_pr(shape_d)))
    _prs_n, _slide, shape_n = fresh(m)
    m.attempt("dash none no ln", setattr, shape_n.line, "dash_style", None)
    m.record("dash none no ln xml", xml(sp_pr(shape_n)))
    _prs_c, _slide, shape_c = fresh(m)
    sp_pr(shape_c).append(
        tag(
            m,
            "ln",
            '<a:solidFill><a:srgbClr val="00FF00"/></a:solidFill><a:custDash><a:ds d="100000" sp="100000"/></a:custDash>',
        )
    )
    m.record("cust dash get", [shape_c.line.dash_style, shape_c.line.width])
    m.attempt("cust dash none", setattr, shape_c.line, "dash_style", None)
    m.record("cust dash cleared", xml(sp_pr(shape_c)))
    shape_c.line.dash_style = MSO_LINE.SQUARE_DOT
    m.record("cust dash replaced", xml(sp_pr(shape_c)))
    prs_f, _slide, shape_f = fresh(m)
    line_f = shape_f.line
    fill = line_f.fill
    m.record(
        "fill",
        [type(fill).__name__, fill.type, line_f.fill is fill, xml(sp_pr(shape_f))],
    )
    m.attempt("fill fore", lambda: fill.fore_color)
    m.attempt("fill back", lambda: fill.back_color)
    colour = line_f.color
    m.record(
        "colour",
        [
            type(colour).__name__,
            colour.type,
            line_f.color is colour,
            fill.type,
            xml(sp_pr(shape_f)),
        ],
    )
    colour.rgb = m.imp("dml.color").RGBColor(10, 20, 30)
    colour.brightness = -0.5
    line_f.width = util.Pt(2.5)
    line_f.dash_style = MSO_LINE.DASH_DOT
    m.record(
        "styled",
        [
            line_f.width,
            line_f.dash_style,
            colour.rgb,
            colour.brightness,
            xml(sp_pr(shape_f)),
        ],
    )
    fill.background()
    m.record("line background", [fill.type, xml(sp_pr(shape_f))])
    _ = shape_f.line
    m.record("colour after background", [line_f.color is colour, xml(sp_pr(shape_f))])
    prs_f.save(f"{out}/line.pptx")
    _prs_s, _slide, shape_s = fresh(m)
    shape_s.line.fill.solid()
    m.record(
        "solid colour",
        [
            shape_s.line.color.type,
            shape_s.line.color is shape_s.line.color,
            xml(sp_pr(shape_s)),
        ],
    )
    _prs_g, _slide, shape_g = fresh(m)
    shape_g.line.fill.gradient()
    m.record("line gradient", [shape_g.line.fill.type, xml(sp_pr(shape_g))])
    m.attempt("line colour on gradient", lambda: shape_g.line.color.type)
    m.record("line gradient then colour", xml(sp_pr(shape_g)))
    prs_h, _slide, shape_h = fresh(m)
    shape_h.line.fill.patterned()
    shape_h.line.fill.fore_color.rgb = m.imp("dml.color").RGBColor(1, 1, 1)
    shape_h.line.fill.back_color.rgb = m.imp("dml.color").RGBColor(2, 2, 2)
    m.record("line pattern", xml(sp_pr(shape_h)))
    prs_h.save(f"{out}/line-pattern.pptx")
    deck = m.root.Presentation(m.fixture("dml-line.pptx"))
    for si, slide in enumerate(deck.slides):
        for hi, one in enumerate(slide.shapes):
            m.attempt(
                f"fixture {si}:{hi}",
                lambda s=one: [s.line.width, s.line.dash_style, s.line.fill.type],
            )
    for si, slide in enumerate(deck.slides):
        m.record(f"fixture {si} xml", xml(slide.element))
    deck.save(f"{out}/line-fixture.pptx")


class Host:
    """A stand-in parent of a line: it holds the line properties element or None."""

    def __init__(self, ln=None):
        self.ln = ln
        self.added = 0

    def get_or_add_ln(self):
        self.added += 1
        return self.ln


@scenario
def scn_line_format_construction(m, out):
    LineFormat = m.imp("dml.line").LineFormat
    m.record("signature", list(inspect.signature(LineFormat).parameters))
    m.record("init signature", list(inspect.signature(LineFormat.__init__).parameters))
    m.record("mro", [c.__name__ for c in LineFormat.__mro__])
    m.attempt("no args", LineFormat)
    m.attempt("two args", LineFormat, 1, 2)
    m.attempt("keyword", lambda: type(LineFormat(parent=Host())).__name__)
    m.attempt("bad keyword", LineFormat, perent=1)
    host = Host()
    line = LineFormat(host)
    m.attempt("width no ln", lambda: line.width)
    m.attempt("dash no ln", lambda: line.dash_style)
    m.attempt("dash none no ln", setattr, line, "dash_style", None)
    m.attempt("fill none ln", lambda: line.fill)
    m.attempt("colour none ln", lambda: line.color)
    m.attempt("set width none ln", setattr, line, "width", 5)
    m.record("added", host.added)
    prs, _slide, shape = fresh(m)
    ln = shape.get_or_add_ln()
    m.record(
        "get_or_add_ln",
        [shape.get_or_add_ln() is ln, shape.ln is ln, xml(sp_pr(shape))],
    )
    m.attempt("get_or_add_ln arg", shape.get_or_add_ln, 1)
    m.attempt("get_or_add_ln keyword", lambda: shape.get_or_add_ln(a=1))
    other = LineFormat(Host(ln))
    m.record(
        "stand-in with ln",
        [other.width, other.dash_style, other.fill.type, other.fill is other.fill],
    )
    other.width = 12700
    other.dash_style = m.imp("enum.dml").MSO_LINE.DASH
    m.record("stand-in set", xml(sp_pr(shape)))
    m.attempt("private", lambda: [other._ln is ln, other._get_or_add_ln() is ln])
    m.record("repr", repr(other).split(" at ")[0])
    m.record("members", sorted(vars(other)))
    prs.save(f"{out}/line-construct.pptx")
