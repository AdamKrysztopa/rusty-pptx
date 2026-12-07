"""`pptx.oxml.dml` and the background elements of `pptx.oxml.slide`: the members upstream writes by
hand on colour, gradient, pattern, blip-fill and background classes."""

import datetime
import decimal
import itertools
import re

from tests.oracle.harness import scenario


def tools(m):
    return m.imp("oxml").parse_xml, m.imp("oxml.ns").nsdecls


def text(el):
    return str(el.xml)


COLOURS = ("srgbClr", "schemeClr", "hslClr", "prstClr", "scrgbClr", "sysClr")
LUMS = [
    0.5,
    0,
    1,
    -1,
    1.5,
    -3,
    1e-7,
    0.123456789,
    True,
    False,
    2**31,
    -(2**31),
    2**70,
    "x",
    None,
    float("nan"),
    float("inf"),
    [1],
    1j,
    b"1",
]


@scenario
def scn_oxml_color_luminance(m, out):
    parse_xml, nsdecls = tools(m)
    for colour in COLOURS:
        for member in ("add_lumMod", "add_lumOff"):
            for value in LUMS:
                el = parse_xml(f'<a:{colour} {nsdecls("a")} val="FF0000"/>')
                label = f"{colour} {member} {type(value).__name__} {value!r}"[:60]
                m.attempt(label, lambda e=el, v=value, f=member: text(getattr(e, f)(v)))
                m.record(f"{label} after", text(el))
    el = parse_xml(f'<a:srgbClr {nsdecls("a")} val="FF0000"/>')
    m.attempt("no argument", el.add_lumMod)
    m.attempt("two arguments", el.add_lumMod, 1, 2)
    m.attempt("keyword", lambda: text(el.add_lumMod(value=0.25)))
    m.attempt("bad keyword", lambda: el.add_lumMod(val=0.25))
    m.attempt("lumOff keyword", lambda: text(el.add_lumOff(value=0.5)))
    m.attempt("repeat", lambda: text(el.add_lumMod(0.5)))
    m.record("after repeats", text(el))
    cleared = parse_xml(
        f'<a:srgbClr {nsdecls("a")} val="FF0000"><a:alpha val="5"/><a:lumMod val="1"/><a:lumOff val="2"/><a:lumMod val="3"/></a:srgbClr>'
    )
    returned = cleared.clear_lum()
    m.record("clear_lum", [returned is cleared, text(cleared)])
    m.record("clear_lum twice", [cleared.clear_lum() is cleared, text(cleared)])
    m.attempt("clear_lum arg", cleared.clear_lum, 1)
    m.attempt("clear_lum keyword", lambda: cleared.clear_lum(x=1))
    for colour in COLOURS:
        el = parse_xml(f'<a:{colour} {nsdecls("a")}><a:lumMod val="1"/></a:{colour}>')
        m.record(f"{colour} clear", [el.clear_lum() is el, text(el)])
    m.attempt(
        "on lumMod",
        lambda: parse_xml(f'<a:lumMod {nsdecls("a")} val="1"/>').add_lumMod(1),
    )
    m.attempt("on blip", lambda: parse_xml(f"<a:blip {nsdecls('a')}/>").clear_lum())
    m.attempt("on unknown", lambda: parse_xml('<x:y xmlns:x="urn:x"/>').clear_lum())


@scenario
def scn_oxml_fill_factories(m, out):
    parse_xml, nsdecls = tools(m)
    fill = m.imp("oxml.dml.fill")
    grad = fill.CT_GradientFillProperties.new_gradFill()
    m.record("new_gradFill", [text(grad), grad.tag])
    m.record(
        "new_gradFill twice",
        [fill.CT_GradientFillProperties.new_gradFill() is not grad],
    )
    m.attempt("new_gradFill arg", fill.CT_GradientFillProperties.new_gradFill, 1)
    m.attempt("new_gradFill on instance", lambda: text(grad.new_gradFill()))
    lst = fill.CT_GradientStopList.new_gsLst()
    m.record("new_gsLst", [text(lst), lst.tag])
    m.attempt("new_gsLst arg", fill.CT_GradientStopList.new_gsLst, 1)
    m.attempt("new_gsLst on instance", lambda: text(lst.new_gsLst()))
    g = parse_xml(f"<a:gradFill {nsdecls('a')}/>")
    m.attempt("_new_gsLst", lambda: text(g._new_gsLst()))
    m.attempt("_new_gsLst arg", g._new_gsLst, 1)
    m.attempt("_new_gsLst keyword", lambda: g._new_gsLst(x=1))
    p = parse_xml(f"<a:pattFill {nsdecls('a')}/>")
    m.attempt("_new_bgClr", lambda: text(p._new_bgClr()))
    m.attempt("_new_fgClr", lambda: text(p._new_fgClr()))
    m.attempt("_new_bgClr arg", p._new_bgClr, 1)
    m.attempt("_new_fgClr arg", p._new_fgClr, 1)
    m.record("pattFill", text(p))
    bg_pr = parse_xml(f"<p:bgPr {nsdecls('a', 'p')}/>")
    m.attempt("bgPr _new_gradFill", lambda: text(bg_pr._new_gradFill()))
    m.attempt("bgPr _new_gradFill arg", bg_pr._new_gradFill, 1)
    bg = parse_xml(f"<p:bg {nsdecls('a', 'p')}/>")
    added = bg.add_noFill_bgPr()
    m.record("add_noFill_bgPr", [added.tag, text(added), text(bg), bg[0] is added])
    m.attempt("add_noFill_bgPr arg", bg.add_noFill_bgPr, 1)
    m.record("add_noFill_bgPr again", [bg.add_noFill_bgPr().tag, text(bg)])
    ref = parse_xml(f'<p:bg {nsdecls("a", "p")}><p:bgRef idx="1001"/></p:bg>')
    m.attempt("with bgRef", lambda: text(ref.add_noFill_bgPr()))
    m.record("with bgRef xml", text(ref))


@scenario
def scn_oxml_blip_crop(m, out):
    parse_xml, nsdecls = tools(m)
    ns = nsdecls("a")
    cases = [
        (0.1, 0.2, 0.3, 0.4),
        [0.5] * 4,
        (0, 0, 0, 0),
        (1, 2, 3, 4),
        (-0.5, 1.5, 0, 0),
        (True, False, 1, 0),
        (1, 2, 3),
        (1, 2, 3, 4, 5),
        (),
        "abcd",
        "abc",
        5,
        None,
        (0.1, "x", 0.3, 0.4),
        (0.1, 0.2, None, 0.4),
        (0.1, 0.2, 0.3, float("nan")),
        (0.1, 0.2, 0.3, float("inf")),
        (0.1, 0.2, 0.3, 10**30),
        iter((1, 2, 3, 4)),
        iter((1, 2, 3)),
        {1: 0, 2: 0, 3: 0, 4: 0},
        {1, 2, 3, 4},
        range(4),
        (x for x in (0.1, 0.2, 0.3, 0.4)),
        b"abcd",
        bytearray(b"ab"),
        datetime.date(2020, 1, 1),
        decimal.Decimal(1),
        re.compile("x"),
        [0.1] * 6,
        {1: 0, 2: 0, 3: 0, 4: 0, 5: 0},
        "abcde",
        "",
    ]
    for n, cropping in enumerate(cases):
        el = parse_xml(f"<a:blipFill {ns}><a:blip/><a:stretch/></a:blipFill>")
        label = f"crop {n} {type(cropping).__name__}"
        m.attempt(label, el.crop, cropping)
        m.record(f"{label} after", text(el))
    for size in (0, 3, 4, 5, 6, 12):
        el = parse_xml(f"<a:blipFill {ns}><a:blip/><a:stretch/></a:blipFill>")
        seen = []

        def counted(n=size, log=seen):
            for i in range(n):
                log.append(i)
                yield float(i)

        m.attempt(f"counted {size}", el.crop, counted())
        m.record(f"counted {size} read", [list(seen), text(el)])
    for size in (5, 8):
        el = parse_xml(f"<a:blipFill {ns}><a:blip/><a:stretch/></a:blipFill>")
        rest = iter(range(size))
        m.attempt(f"shared iterator {size}", el.crop, rest)
        m.record(f"shared iterator {size} left", [list(rest), text(el)])

    def guarded():
        for n in itertools.count():
            if n == 500:
                raise RuntimeError("read past the fifth item")
            yield 0

    el = parse_xml(f"<a:blipFill {ns}><a:blip/><a:stretch/></a:blipFill>")
    m.attempt("endless iterator", el.crop, guarded())
    m.record("endless iterator after", text(el))
    el = parse_xml(
        f"<a:blipFill {ns}><a:blip/><a:srcRect l='5'/><a:stretch/></a:blipFill>"
    )
    m.attempt("existing srcRect", el.crop, (0.1, 0.2, 0.3, 0.4))
    m.record("existing srcRect after", text(el))
    el = parse_xml(f"<a:blipFill {ns}><a:blip/><a:stretch/></a:blipFill>")
    m.attempt("no arg", el.crop)
    m.attempt("two args", el.crop, 1, 2)
    m.attempt("keyword", lambda: el.crop(cropping=(0.1, 0.2, 0.3, 0.4)))
    m.attempt("bad keyword", lambda: el.crop(crop=(0.1, 0.2, 0.3, 0.4)))
    m.record("after keyword", text(el))
    m.attempt("on other", lambda: parse_xml(f"<a:blip {ns}/>").crop((1, 2, 3, 4)))
    el = parse_xml(f"<a:blipFill {ns}/>")
    m.attempt("empty fill", el.crop, (1, 2, 3, 4))
    m.record("empty fill after", text(el))


@scenario
def scn_oxml_dml_line_module(m, out):
    parse_xml, nsdecls = tools(m)
    line = m.imp("oxml.dml.line")
    cls = line.CT_PresetLineDashProperties
    m.record("class", cls.__name__)
    dash = m.imp("enum.dml").MSO_LINE
    ln = parse_xml(f'<a:ln {nsdecls("a")}><a:prstDash val="dash"/></a:ln>')
    m.record("prstDash_val", ln.prstDash_val)
    for member in (
        dash.SOLID,
        dash.DASH_DOT,
        dash.DASH_DOT_DOT,
        dash.LONG_DASH,
        dash.SQUARE_DOT,
    ):
        ln.prstDash_val = member
        m.record(f"set {member.name}", text(ln))
    for bad in ("dash", 3, None):
        m.attempt(f"set {bad!r}", setattr, ln, "prstDash_val", bad)
        m.record(f"after {bad!r}", text(ln))
    el = parse_xml(f'<a:prstDash {nsdecls("a")} val="sysDot"/>')
    m.record("element", [el.tag, text(el)])
