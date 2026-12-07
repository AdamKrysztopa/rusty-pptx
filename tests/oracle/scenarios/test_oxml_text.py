"""`pptx.oxml.text`: the hand-written members of the text element classes."""

from tests.oracle.harness import scenario
from tests.oracle.text_kit import (
    ODD_VALUES,
    IntSub,
    Raises,
    StrSub,
    name_of,
    parse,
    xml,
)

LS = chr(0x2028)
NONCHAR = chr(0xFFFE)

STRINGS = [
    "",
    "plain",
    "\x07",
    "\x0b",
    "\n",
    "\t",
    "\r",
    "\x00",
    "\x08\x0c\x1f",
    "\x7f",
    "a\nb\x0bc\n",
    "\n\n",
    "\x0b",
    "😀 _x0041_",
    "é" + LS,
    NONCHAR,
    "  ",
    StrSub("sub\x07"),
]


def lst(el, path):
    return el.xpath(path)


@scenario
def scn_oxml_run_text_and_escape(m, out):
    text = m.imp("oxml.text")
    Run = text.CT_RegularTextRun
    variants = {
        "t": "<a:r {ns}><a:t>x</a:t></a:r>",
        "empty t": "<a:r {ns}><a:t/></a:r>",
        "space": "<a:r {ns}><a:t> </a:t></a:r>",
        "no t": "<a:r {ns}/>",
        "rPr": '<a:r {ns}><a:rPr b="1"/><a:t>x</a:t></a:r>',
        "two t": "<a:r {ns}><a:t>a</a:t><a:t>b</a:t></a:r>",
        "tail": "<a:r {ns}><a:t>x<a:extra/>y</a:t></a:r>",
    }
    for name, source in variants.items():
        el = parse(m, source)
        m.attempt(f"{name} get", lambda e=el: e.text)
        for n, value in enumerate(STRINGS + ODD_VALUES + [Raises()]):
            el = parse(m, source)
            label = f"{name} set {n} {type(value).__name__}"
            m.attempt(label, setattr, el, "text", value)
            m.attempt(f"{label} get", lambda e=el: e.text)
            m.record(f"{label} xml", xml(el))
    for n, value in enumerate(STRINGS + ODD_VALUES):
        label = f"escape {n} {type(value).__name__}"
        m.attempt(label, Run._escape_ctrl_chars, value)
        el = parse(m, variants["t"])
        m.attempt(f"{label} instance", el._escape_ctrl_chars, value)
    m.attempt("escape none", Run._escape_ctrl_chars)
    m.attempt("escape two", Run._escape_ctrl_chars, "a", "b")
    m.attempt("escape keyword", Run._escape_ctrl_chars, s="a\x07")
    m.attempt("escape bad keyword", Run._escape_ctrl_chars, t="a")
    m.record("escape kind", type(Run.__dict__["_escape_ctrl_chars"]).__name__)


@scenario
def scn_oxml_text_body_members(m, out):
    text = m.imp("oxml.text")
    Body = text.CT_TextBody
    for name in ("new", "new_a_txBody", "new_p_txBody", "new_txPr"):
        fn = getattr(Body, name)
        made = fn()
        m.record(name, [xml(made), name_of(made)])
        m.attempt(f"{name} arg", fn, 1)
        m.attempt(f"{name} keyword", fn, x=1)
        m.record(f"{name} kind", type(Body.__dict__[name]).__name__)
    for name in ("_txBody_tmpl", "_a_txBody_tmpl", "_p_txBody_tmpl"):
        fn = getattr(Body, name)
        m.record(name, fn())
        m.attempt(f"{name} arg", fn, 1)
        m.record(f"{name} kind", type(Body.__dict__[name]).__name__)

    class Sub(Body):
        @classmethod
        def _txBody_tmpl(cls):
            return '<p:txBody xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:bodyPr/><a:p/><a:p/></p:txBody>'

    m.attempt("subclass override", lambda: len(Sub.new().xpath("a:p")))
    instance = Body.new()
    m.attempt("new via instance", lambda: xml(instance.new()))
    m.attempt("tmpl via instance", lambda: instance._txBody_tmpl())
    bodies = {
        "one empty": "<p:txBody {ns}><a:bodyPr/><a:p/></p:txBody>",
        "one text": "<p:txBody {ns}><a:bodyPr/><a:p><a:r><a:t>x</a:t></a:r></a:p></p:txBody>",
        "one br": "<p:txBody {ns}><a:bodyPr/><a:p><a:br/></a:p></p:txBody>",
        "two empty": "<p:txBody {ns}><a:bodyPr/><a:p/><a:p/></p:txBody>",
        "none": "<p:txBody {ns}><a:bodyPr/></p:txBody>",
        "lst": "<p:txBody {ns}><a:bodyPr/><a:lstStyle/><a:p><a:pPr/></a:p><a:p/></p:txBody>",
        "pPr": '<p:txBody {ns}><a:bodyPr/><a:p><a:pPr lvl="1"><a:defRPr b="1"/></a:pPr></a:p></p:txBody>',
        "fld": "<p:txBody {ns}><a:bodyPr/><a:p><a:fld><a:t>7</a:t></a:fld></a:p></p:txBody>",
        "empty fld": "<p:txBody {ns}><a:bodyPr/><a:p><a:fld/></a:p></p:txBody>",
        "bad run": "<p:txBody {ns}><a:bodyPr/><a:p><a:r/></a:p></p:txBody>",
        "space": "<p:txBody {ns}><a:bodyPr/><a:p><a:r><a:t> </a:t></a:r></a:p></p:txBody>",
        "comment": "<p:txBody {ns}><a:bodyPr/><a:p><!--c--><a:endParaRPr/></a:p></p:txBody>",
        "c:txPr": '<c:txPr {ns} xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"><a:bodyPr/><a:p/></c:txPr>',
    }
    for name, source in bodies.items():
        el = parse(m, source)
        m.attempt(f"{name} is_empty", lambda e=el: e.is_empty)
        m.attempt(f"{name} defRPr", lambda e=el: xml(e.defRPr))
        m.record(f"{name} after defRPr", xml(el))
        el = parse(m, source)
        m.attempt(f"{name} clear_content", el.clear_content)
        m.record(f"{name} cleared", xml(el))
        m.attempt(f"{name} is_empty cleared", lambda e=el: e.is_empty)
        m.attempt(f"{name} unclear", el.unclear_content)
        m.record(f"{name} uncleared", xml(el))
        m.attempt(f"{name} unclear again", el.unclear_content)
        m.attempt(f"{name} clear arg", el.clear_content, 1)
        m.attempt(f"{name} unclear arg", el.unclear_content, 1)
        m.attempt(f"{name} set is_empty", setattr, el, "is_empty", True)
        m.attempt(f"{name} set defRPr", setattr, el, "defRPr", 1)


@scenario
def scn_oxml_paragraph_members(m, out):
    paragraphs = {
        "empty": "<a:p {ns}/>",
        "run": "<a:p {ns}><a:r><a:t>a</a:t></a:r></a:p>",
        "mixed": "<a:p {ns}><a:pPr/><a:r><a:t>a</a:t></a:r><a:br/><a:fld><a:t>7</a:t></a:fld><a:r><a:t/></a:r><a:endParaRPr/></a:p>",
        "bad run": "<a:p {ns}><a:r/></a:p>",
        "fld no t": "<a:p {ns}><a:fld/></a:p>",
        "foreign": "<a:p {ns}><!--c--><a:r><a:t>a</a:t></a:r><a:unknown/><a:endParaRPr/></a:p>",
        "tails": "<a:p {ns}><a:r><a:t>a</a:t></a:r>tail<a:br/>tail2</a:p>",
        "ends": "<a:p {ns}><a:r><a:t>a</a:t></a:r><a:endParaRPr/></a:p>",
    }
    for name, source in paragraphs.items():
        el = parse(m, source)
        m.attempt(f"{name} text", lambda e=el: e.text)
        m.attempt(
            f"{name} content_children",
            lambda e=el: [[name_of(c), c.text] for c in e.content_children],
        )
        m.attempt(
            f"{name} content_children kind",
            lambda e=el: type(e.content_children).__name__,
        )
        m.attempt(f"{name} set content_children", setattr, el, "content_children", ())
        m.attempt(f"{name} set text", setattr, el, "text", "x")
        el = parse(m, source)
        m.attempt(f"{name} add_br", lambda e=el: name_of(e.add_br()))
        m.record(f"{name} after br", xml(el))
        m.attempt(f"{name} add_br arg", el.add_br, 1)
        el = parse(m, source)
        m.attempt(f"{name} add_r", lambda e=el: name_of(e.add_r()))
        m.record(f"{name} after add_r", xml(el))
        el = parse(m, source)
        m.attempt(f"{name} _new_r", lambda e=el: xml(e._new_r()))
        m.attempt(f"{name} _new_r arg", el._new_r, 1)
        for n, value in enumerate(STRINGS + ODD_VALUES + [Raises()]):
            el = parse(m, source)
            label = f"{name} add_r {n} {type(value).__name__}"
            m.attempt(label, lambda e=el, v=value: name_of(e.add_r(v)))
            m.record(f"{label} xml", xml(el))
            el = parse(m, source)
            label = f"{name} append_text {n} {type(value).__name__}"
            m.attempt(label, el.append_text, value)
            m.record(f"{label} xml", xml(el))
        el = parse(m, source)
        m.attempt(f"{name} add_r keyword", lambda e=el: name_of(e.add_r(text="k")))
        m.attempt(f"{name} add_r two", el.add_r, "a", "b")
        m.attempt(f"{name} add_r bad keyword", el.add_r, txt="a")
        m.attempt(f"{name} append_text none", el.append_text)
        m.attempt(f"{name} append_text two", el.append_text, "a", "b")
        m.attempt(f"{name} append_text keyword", el.append_text, text="k\nj")
        m.record(f"{name} after keywords", xml(el))


@scenario
def scn_oxml_body_properties_autofit(m, out):
    MSO_AUTO_SIZE = m.imp("enum.text").MSO_AUTO_SIZE
    bodies = {
        "none": "<a:bodyPr {ns}/>",
        "no": "<a:bodyPr {ns}><a:noAutofit/></a:bodyPr>",
        "norm": '<a:bodyPr {ns}><a:normAutofit fontScale="50000"/></a:bodyPr>',
        "sp": "<a:bodyPr {ns}><a:spAutoFit/></a:bodyPr>",
        "two": "<a:bodyPr {ns}><a:noAutofit/><a:spAutoFit/></a:bodyPr>",
        "scene": "<a:bodyPr {ns}><a:scene3d/><a:extLst/></a:bodyPr>",
        "scene sp": "<a:bodyPr {ns}><a:spAutoFit/><a:scene3d/><a:extLst/></a:bodyPr>",
    }
    for name, source in bodies.items():
        el = parse(m, source)
        m.attempt(f"{name} get", lambda e=el: e.autofit)
        for n, value in enumerate(
            list(MSO_AUTO_SIZE)
            + ODD_VALUES
            + [IntSub(0), IntSub(2), -2, 3, 1.0, 2.0, Raises()]
        ):
            el = parse(m, source)
            label = f"{name} set {n} {type(value).__name__}"
            m.attempt(label, setattr, el, "autofit", value)
            m.attempt(f"{label} get", lambda e=el: e.autofit)
            m.record(f"{label} xml", xml(el))


@scenario
def scn_oxml_character_properties_members(m, out):
    props = {
        "empty": "<a:rPr {ns}/>",
        "latin": '<a:rPr {ns}><a:latin typeface="X"/></a:rPr>',
        "link": '<a:rPr {ns}><a:hlinkClick r:id="rId9"/></a:rPr>',
        "ordered": '<a:rPr {ns}><a:solidFill><a:srgbClr val="FF0000"/></a:solidFill><a:latin typeface="X"/><a:hlinkMouseOver r:id="rId3"/><a:extLst/></a:rPr>',
        "end": "<a:endParaRPr {ns}/>",
        "def": "<a:defRPr {ns}/>",
    }
    for name, source in props.items():
        for n, value in enumerate(
            ["rId1", "", "x" * 50, 1, None, True, b"r", [], StrSub("rId2"), "é😀"]
        ):
            el = parse(m, source)
            label = f"{name} add_hlinkClick {n} {type(value).__name__}"
            m.attempt(label, lambda e=el, v=value: name_of(e.add_hlinkClick(v)))
            m.record(f"{label} xml", xml(el))
        el = parse(m, source)
        m.attempt(f"{name} add_hlinkClick none", el.add_hlinkClick)
        m.attempt(f"{name} add_hlinkClick two", el.add_hlinkClick, "a", "b")
        m.attempt(
            f"{name} add_hlinkClick keyword",
            lambda e=el: name_of(e.add_hlinkClick(rId="rId7")),
        )
        m.record(f"{name} after keyword", xml(el))
        m.attempt(f"{name} _new_gradFill", lambda e=el: xml(e._new_gradFill()))
        m.attempt(f"{name} _new_gradFill arg", el._new_gradFill, 1)
    for name, source in {
        "fld": "<a:fld {ns}><a:t>x</a:t></a:fld>",
        "fld empty": "<a:fld {ns}><a:t/></a:fld>",
        "fld none": "<a:fld {ns}/>",
        "br": "<a:br {ns}/>",
        "br rPr": "<a:br {ns}><a:rPr/></a:br>",
    }.items():
        el = parse(m, source)
        m.attempt(f"{name} text", lambda e=el: e.text)
        m.attempt(f"{name} set text", setattr, el, "text", "x")


@scenario
def scn_oxml_paragraph_properties_spacing(m, out):
    util = m.imp("util")
    values = [
        None,
        1,
        2,
        1.5,
        0,
        -1,
        0.5,
        True,
        False,
        util.Pt(12),
        util.Emu(100),
        util.Length(5),
        util.Centipoints(7),
        "1.5",
        "x",
        [1],
        10**30,
        float("nan"),
        float("inf"),
        IntSub(3),
        Raises(),
    ]
    paragraphs = {
        "none": "<a:pPr {ns}/>",
        "pct": '<a:pPr {ns}><a:lnSpc><a:spcPct val="150000"/></a:lnSpc><a:spcBef><a:spcPct val="1000"/></a:spcBef><a:spcAft><a:spcPct val="2000"/></a:spcAft></a:pPr>',
        "pts": '<a:pPr {ns}><a:lnSpc><a:spcPts val="2000"/></a:lnSpc><a:spcBef><a:spcPts val="600"/></a:spcBef><a:spcAft><a:spcPts val="1200"/></a:spcAft></a:pPr>',
        "both": '<a:pPr {ns}><a:lnSpc><a:spcPct val="100000"/><a:spcPts val="900"/></a:lnSpc></a:pPr>',
        "empty": "<a:pPr {ns}><a:lnSpc/><a:spcBef/><a:spcAft/></a:pPr>",
        "no val": "<a:pPr {ns}><a:lnSpc><a:spcPct/></a:lnSpc><a:spcBef><a:spcPts/></a:spcBef></a:pPr>",
        "late": "<a:pPr {ns}><a:buNone/><a:defRPr/></a:pPr>",
    }
    for name, source in paragraphs.items():
        el = parse(m, source)
        for what in ("line_spacing", "space_before", "space_after"):
            m.attempt(
                f"{name} {what}",
                lambda e=el, w=what: [getattr(e, w), type(getattr(e, w)).__name__],
            )
        for what in ("line_spacing", "space_before", "space_after"):
            for n, value in enumerate(values):
                el = parse(m, source)
                label = f"{name} set {what} {n} {type(value).__name__}"
                m.attempt(label, setattr, el, what, value)
                m.attempt(f"{label} get", lambda e=el, w=what: getattr(e, w))
                m.record(f"{label} xml", xml(el))
    spacings = {
        "empty": "<a:lnSpc {ns}/>",
        "pct": '<a:lnSpc {ns}><a:spcPct val="1000"/></a:lnSpc>',
        "pts": '<a:lnSpc {ns}><a:spcPts val="1000"/></a:lnSpc>',
        "both": '<a:lnSpc {ns}><a:spcPct val="1000"/><a:spcPts val="900"/></a:lnSpc>',
    }
    for name, source in spacings.items():
        for method in ("set_spcPct", "set_spcPts"):
            for n, value in enumerate(values):
                el = parse(m, source)
                label = f"{name} {method} {n} {type(value).__name__}"
                m.attempt(label, getattr(el, method), value)
                m.record(f"{label} xml", xml(el))
            el = parse(m, source)
            m.attempt(f"{name} {method} none", getattr(el, method))
            m.attempt(f"{name} {method} two", getattr(el, method), 1, 2)
            m.attempt(f"{name} {method} keyword", getattr(el, method), value=2)
            m.attempt(f"{name} {method} bad keyword", getattr(el, method), v=2)
            m.record(f"{name} {method} after", xml(el))
