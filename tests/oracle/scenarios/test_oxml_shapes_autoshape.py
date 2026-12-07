"""`pptx.oxml.shapes.autoshape` and the shape-related members of `pptx.oxml.shapes.shared`:
`CT_Shape`, `CT_PresetGeometry2D`, `CT_ShapeProperties`, `CT_Transform2D`, `CT_LineProperties` and the
members of `BaseShapeElement` every shape element has."""

# ruff: noqa: B023
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

from tests.oracle.harness import scenario


def norm(value):
    """An element is recorded by its tag: its class is the oxml port's concern, not this task's."""
    if isinstance(value, (list, tuple)):
        return [norm(v) for v in value]
    if hasattr(value, "xpath") and hasattr(value, "tag"):
        return ["element", value.tag]
    return value


def tools(m):
    return (
        m.imp("oxml").parse_xml,
        m.imp("oxml.ns").nsdecls,
        m.imp("oxml.shapes.autoshape").CT_Shape,
    )


def sp_xml(nsd, body="", cnvsppr="<p:cNvSpPr/>", nvpr="<p:nvPr/>", sppr=""):
    return (
        f'<p:sp {nsd("a", "p")}><p:nvSpPr><p:cNvPr id="4" name="Shape 3"/>{cnvsppr}{nvpr}</p:nvSpPr>'
        f"<p:spPr>{sppr}</p:spPr>{body}</p:sp>"
    )


@scenario
def scn_new_autoshape_sp(m, out):
    _parse_xml, _nsdecls, CT_Shape = tools(m)
    for args in (
        (9, "Rounded Rectangle 8", "roundRect", 111, 222, 333, 444),
        (1, "", "rect", 0, 0, 0, 0),
        (-5, "<&>\"'", "x", -1, -2, -3, -4),
        (9.9, "float", "r", 1.9, 2.1, 3.5, -4.5),
        (True, "bool", "r", True, False, 1, 0),
        (10**20, "big", "r", 10**20, 10**20, 10**20, 10**20),
        (3, 5, 7, 1, 2, 3, 4),
        (3, None, None, 1, 2, 3, 4),
        (3, "x", "r", "1", 2, 3, 4),
        (3, "x", "r", 1, None, 3, 4),
        (3, "x", "r", 1, 2, [3], 4),
        (3, "x", "r", 1, 2, 3, float("nan")),
        (3, "x", "r", 1, 2, 3, float("inf")),
        ("3", "x", "r", 1, 2, 3, 4),
    ):
        m.attempt(
            f"args {args!r}"[:60], lambda a=args: str(CT_Shape.new_autoshape_sp(*a).xml)
        )
    m.attempt("too few", CT_Shape.new_autoshape_sp, 1, "x", "r", 1, 2, 3)
    m.attempt("too many", CT_Shape.new_autoshape_sp, 1, "x", "r", 1, 2, 3, 4, 5)
    m.attempt(
        "kwargs",
        lambda: str(
            CT_Shape.new_autoshape_sp(
                id_=1, name="n", prst="p", left=1, top=2, width=3, height=4
            ).xml
        ),
    )
    m.attempt(
        "bad kwarg",
        lambda: CT_Shape.new_autoshape_sp(
            id_=1, name="n", prst="p", left=1, top=2, width=3, hight=4
        ),
    )
    sp = CT_Shape.new_autoshape_sp(9, "N", "roundRect", 1, 2, 3, 4)
    m.record(
        "type facts",
        [
            sp.tag,
            sp.shape_id,
            sp.shape_name,
            sp.prst,
            sp.is_autoshape,
            sp.is_textbox,
            sp.has_custom_geometry,
            sp.ph,
            sp.has_ph_elm,
            sp.x,
            sp.y,
            sp.cx,
            sp.cy,
            sp.rot,
            sp.flipH,
            sp.flipV,
        ],
    )
    m.attempt(
        "instance call", lambda: str(sp.new_autoshape_sp(1, "n", "p", 1, 2, 3, 4).xml)
    )


@scenario
def scn_new_textbox_sp(m, out):
    _parse_xml, _nsdecls, CT_Shape = tools(m)
    for args in (
        (9, "TextBox 8", 111, 222, 333, 444),
        (0, "", 0, 0, 0, 0),
        (1, "<&>", -1, -2, -3, -4),
        (1.5, "f", 1.5, 2.5, 3.5, 4.5),
        (1, 2, 3, 4, 5, 6),
        (1, "x", "a", 2, 3, 4),
        (1, "x", 1, 2, 3),
    ):
        m.attempt(
            f"args {args!r}"[:60], lambda a=args: str(CT_Shape.new_textbox_sp(*a).xml)
        )
    m.attempt(
        "kwargs",
        lambda: str(
            CT_Shape.new_textbox_sp(
                id_=1, name="n", left=1, top=2, width=3, height=4
            ).xml
        ),
    )
    m.record("template", CT_Shape._textbox_sp_tmpl())
    m.attempt("template args", CT_Shape._textbox_sp_tmpl, 1)
    m.record(
        "template filled",
        CT_Shape._textbox_sp_tmpl() % (3, "T", 1, 2, 3, 4)
        if False
        else str(CT_Shape.new_textbox_sp(3, "T", 1, 2, 3, 4).xml),
    )
    sp = CT_Shape.new_textbox_sp(9, "N", 1, 2, 3, 4)
    m.record(
        "facts",
        [
            sp.is_autoshape,
            sp.is_textbox,
            sp.has_custom_geometry,
            sp.prst,
            sp.txBody.tag,
        ],
    )
    m.attempt("instance template", lambda: sp._textbox_sp_tmpl())


@scenario
def scn_new_placeholder_sp(m, out):
    _parse_xml, _nsdecls, CT_Shape = tools(m)
    PP = m.imp("enum.shapes").PP_PLACEHOLDER
    for member in PP:
        for orient, sz, idx in (
            ("horz", "full", 0),
            ("vert", "half", 10),
            ("horz", "quarter", 3),
        ):
            m.attempt(
                f"{member.name} {orient} {sz} {idx}",
                lambda a=(member, orient, sz, idx): str(
                    CT_Shape.new_placeholder_sp(2, "Name 1", *a).xml
                ),
            )
    for label, args in (
        ("int type", (2, "n", 1, "horz", "full", 0)),
        ("bad type", (2, "n", 999, "horz", "full", 0)),
        ("str type", (2, "n", "title", "horz", "full", 0)),
        ("none type", (2, "n", None, "horz", "full", 0)),
        ("bad orient", (2, "n", PP.TITLE, "diag", "full", 0)),
        ("bad sz", (2, "n", PP.TITLE, "horz", "huge", 0)),
        ("bad idx", (2, "n", PP.TITLE, "horz", "full", -1)),
        ("str idx", (2, "n", PP.TITLE, "horz", "full", "1")),
        ("float idx", (2, "n", PP.TITLE, "horz", "full", 1.5)),
        ("none orient", (2, "n", PP.TITLE, None, "full", 0)),
        ("name with quote", (2, 'a"b', PP.TITLE, "horz", "full", 0)),
        ("name with amp", (2, "a&b", PP.TITLE, "horz", "full", 0)),
        ("name with lt", (2, "a<b", PP.TITLE, "horz", "full", 0)),
        ("id str", ("7", "n", PP.TITLE, "horz", "full", 0)),
        ("id none", (None, "n", PP.TITLE, "horz", "full", 0)),
        ("name int", (7, 8, PP.TITLE, "horz", "full", 0)),
        ("too few", (2, "n", PP.TITLE, "horz", "full")),
    ):
        m.attempt(label, lambda a=args: str(CT_Shape.new_placeholder_sp(*a).xml))
    m.attempt(
        "kwargs",
        lambda: str(
            CT_Shape.new_placeholder_sp(
                id_=2, name="n", ph_type=PP.BODY, orient="horz", sz="full", idx=1
            ).xml
        ),
    )


@scenario
def scn_shape_element_predicates(m, out):
    parse_xml, nsdecls, _CT_Shape = tools(m)
    cases = {
        "autoshape": sp_xml(nsdecls, sppr='<a:prstGeom prst="rect"/>'),
        "placeholder": sp_xml(nsdecls, nvpr='<p:nvPr><p:ph type="title"/></p:nvPr>'),
        "placeholder with geometry": sp_xml(
            nsdecls,
            nvpr='<p:nvPr><p:ph idx="2"/></p:nvPr>',
            sppr='<a:prstGeom prst="rect"/>',
        ),
        "textbox": sp_xml(
            nsdecls, cnvsppr='<p:cNvSpPr txBox="1"/>', sppr='<a:prstGeom prst="rect"/>'
        ),
        "textbox false": sp_xml(
            nsdecls, cnvsppr='<p:cNvSpPr txBox="0"/>', sppr='<a:prstGeom prst="rect"/>'
        ),
        "textbox no geometry": sp_xml(nsdecls, cnvsppr='<p:cNvSpPr txBox="1"/>'),
        "freeform": sp_xml(nsdecls, sppr="<a:custGeom><a:pathLst/></a:custGeom>"),
        "bare": sp_xml(nsdecls),
        "bad txBox": sp_xml(
            nsdecls,
            cnvsppr='<p:cNvSpPr txBox="maybe"/>',
            sppr='<a:prstGeom prst="rect"/>',
        ),
        "line": sp_xml(
            nsdecls,
            sppr='<a:xfrm><a:off x="1" y="2"/><a:ext cx="3" cy="4"/></a:xfrm><a:prstGeom prst="rect"/><a:ln w="12700"><a:solidFill><a:srgbClr val="FF0000"/></a:solidFill><a:prstDash val="dash"/></a:ln>',
        ),
    }
    for label, xml in cases.items():
        sp = parse_xml(xml)
        for attr in (
            "is_autoshape",
            "is_textbox",
            "has_custom_geometry",
            "prst",
            "prstGeom",
            "ln",
            "ph",
            "has_ph_elm",
            "ph_idx",
            "ph_type",
            "ph_orient",
            "ph_sz",
            "txBody",
            "x",
            "y",
            "cx",
            "cy",
            "rot",
            "flipH",
            "flipV",
            "shape_id",
            "shape_name",
            "xfrm",
            "_nvXxPr",
        ):
            m.attempt(f"{label} {attr}", lambda s=sp, a=attr: norm(getattr(s, a)))
    sp = parse_xml(cases["line"])
    ln = sp.ln
    m.record(
        "ln",
        [ln.tag, norm(ln.eg_fillProperties), ln.prstDash_val, sp.get_or_add_ln() is ln],
    )
    bare = parse_xml(cases["bare"])
    m.record("bare get_or_add_ln", [bare.get_or_add_ln().tag, str(bare.xml)])
    m.attempt("bare get_or_add_ln args", bare.get_or_add_ln, 1)
    m.record("new txBody", [str(bare._new_txBody().xml)])
    m.attempt("new txBody args", bare._new_txBody, 1)
    m.attempt("set predicate", setattr, sp, "is_autoshape", True)
    m.attempt("set ph", setattr, sp, "ph", 1)
    m.attempt("set shape_id", setattr, sp, "shape_id", 1)
    m.attempt("set prst", setattr, sp, "prst", "x")
    m.attempt("set ln", setattr, sp, "ln", 1)


@scenario
def scn_line_properties_members(m, out):
    parse_xml, nsdecls, _CT_Shape = tools(m)
    PD = m.imp("enum.dml").MSO_LINE_DASH_STYLE
    base = f"<a:ln {nsdecls('a')}>%s</a:ln>"
    for label, body in (
        ("empty", ""),
        ("solid", "<a:solidFill><a:srgbClr val='00FF00'/></a:solidFill>"),
        ("nofill dash", "<a:noFill/><a:prstDash val='sysDot'/>"),
        (
            "custDash",
            "<a:solidFill><a:srgbClr val='00FF00'/></a:solidFill><a:custDash><a:ds d='1' sp='2'/></a:custDash>",
        ),
        ("bad dash", "<a:prstDash val='zigzag'/>"),
        (
            "all",
            "<a:gradFill/><a:prstDash val='dash'/><a:round/><a:headEnd/><a:tailEnd/>",
        ),
    ):
        ln = parse_xml(base % body)
        m.attempt(f"{label} fill", lambda: norm(ln.eg_fillProperties))
        m.attempt(f"{label} dash", lambda: norm(ln.prstDash_val))
        for value in (PD.DASH, PD.SOLID, PD.ROUND_DOT, None, "dash", 5, 99):
            m.attempt(f"{label} set {value!r}", setattr, ln, "prstDash_val", value)
            m.attempt(
                f"{label} after {value!r}", lambda: [ln.prstDash_val, str(ln.xml)]
            )
        m.attempt(f"{label} set eg_fillProperties", setattr, ln, "eg_fillProperties", 1)


@scenario
def scn_transform_and_shape_properties(m, out):
    parse_xml, nsdecls, _CT_Shape = tools(m)
    xfrm_xml = f"<a:xfrm {nsdecls('a')}%s>%s</a:xfrm>"
    for label, attrs, body in (
        ("empty", "", ""),
        ("off only", "", '<a:off x="1" y="2"/>'),
        ("ext only", "", '<a:ext cx="3" cy="4"/>'),
        (
            "full",
            ' rot="5400000" flipH="1" flipV="true"',
            '<a:off x="1" y="2"/><a:ext cx="3" cy="4"/><a:chOff x="5" y="6"/><a:chExt cx="7" cy="8"/>',
        ),
        ("bad off", "", '<a:off x="a" y="2"/>'),
        ("missing off y", "", '<a:off x="1"/>'),
        ("neg ext", "", '<a:ext cx="-3" cy="4"/>'),
        ("big", "", '<a:off x="99999999999999999999999" y="2"/>'),
        ("bad rot", ' rot="x"', ""),
        ("neg rot", ' rot="-5400000"', ""),
        ("huge rot", ' rot="2160000000000"', ""),
    ):
        x = parse_xml(xfrm_xml % (attrs, body))
        for attr in ("x", "y", "cx", "cy"):
            m.attempt(f"{label} {attr}", lambda a=attr: norm(getattr(x, a)))
        for attr, value in (
            ("x", 10),
            ("y", -10),
            ("cx", 20),
            ("cy", 0),
            ("x", "s"),
            ("cx", -1),
            ("cy", 1.5),
            ("x", None),
        ):
            m.attempt(f"{label} set {attr}={value!r}", setattr, x, attr, value)
        m.attempt(f"{label} xml", lambda: str(x.xml))
        m.attempt(f"{label} new off", lambda: str(x._new_off().xml))
        m.attempt(f"{label} new ext", lambda: str(x._new_ext().xml))
    spPr_xml = f"<p:spPr {nsdecls('a', 'p')}>%s</p:spPr>"
    for label, body in (
        ("none", ""),
        ("xfrm", '<a:xfrm><a:off x="1" y="2"/><a:ext cx="3" cy="4"/></a:xfrm>'),
        ("partial", '<a:xfrm><a:off x="1" y="2"/></a:xfrm>'),
        ("bad", '<a:xfrm><a:off x="q" y="2"/></a:xfrm>'),
        ("neg", '<a:xfrm><a:off x="-1" y="-2"/><a:ext cx="-3" cy="4"/></a:xfrm>'),
    ):
        sp_pr = parse_xml(spPr_xml % body)
        for attr in ("x", "y", "cx", "cy"):
            m.attempt(
                f"spPr {label} {attr}",
                lambda a=attr: [getattr(sp_pr, a), type(getattr(sp_pr, a))],
            )
            m.attempt(f"spPr {label} set {attr}", setattr, sp_pr, attr, 1)
        m.attempt(f"spPr {label} gradFill", lambda: str(sp_pr._new_gradFill().xml))
    m.attempt("gradFill args", parse_xml(spPr_xml % "")._new_gradFill, 1)


@scenario
def scn_preset_geometry_guides(m, out):
    parse_xml, nsdecls, _CT_Shape = tools(m)
    base = f'<a:prstGeom {nsdecls("a")} prst="roundRect">%s</a:prstGeom>'
    for label, body in (
        ("none", ""),
        ("empty avLst", "<a:avLst/>"),
        ("one", '<a:avLst><a:gd name="adj" fmla="val 7"/></a:avLst>'),
        (
            "three",
            '<a:avLst><a:gd name="adj1" fmla="val 1"/><a:gd name="adj2" fmla="val 2"/><a:gd name="adj3" fmla="val 3"/></a:avLst>',
        ),
        ("junk fmla", '<a:avLst><a:gd name="x" fmla="*/ 1 2 3"/></a:avLst>'),
    ):
        geom = parse_xml(base % body)
        m.attempt(
            f"{label} gd_lst",
            lambda: [(g.get("name"), g.get("fmla")) for g in geom.gd_lst],
        )
        for k, make in enumerate(
            (
                list,
                lambda: [("adj1", 111)],
                lambda: [
                    ("adj1", 111),
                    ("adj2", 222),
                    ("adj3", 333),
                    ("adj4", 444),
                    ("adj5", 555),
                ],
                lambda: [("adj", 1.9)],
                lambda: [("adj", True)],
                lambda: [("adj", -5)],
                lambda: [("adj", 10**30)],
                lambda: [("adj", "7")],
                lambda: [("adj", None)],
                lambda: [(5, 1)],
                lambda: [(None, 1)],
                lambda: [("adj",)],
                lambda: [("adj", 1, 2)],
                lambda: ["ab"],
                lambda: [1],
                lambda: 5,
                lambda: None,
                lambda: (("adj", 1),),
                lambda: iter([("adj", 2)]),
                lambda: {"adj": 1},
            )
        ):
            m.attempt(
                f"{label} rewrite #{k}",
                lambda g=make: [geom.rewrite_guides(g()), str(geom.xml)],
            )
        m.attempt(f"{label} rewrite none", geom.rewrite_guides)
        m.attempt(f"{label} rewrite two args", geom.rewrite_guides, [], [])
        m.attempt(
            f"{label} rewrite kw", lambda: geom.rewrite_guides(guides=[("adj", 5)])
        )
        m.attempt(f"{label} set gd_lst", setattr, geom, "gd_lst", 1)
    geom = parse_xml(base % "")
    m.attempt(
        "zip guides",
        lambda: [geom.rewrite_guides(zip(["a", "b"], [1, 2])), str(geom.xml)],
    )
