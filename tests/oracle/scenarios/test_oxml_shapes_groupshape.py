"""`pptx.oxml.shapes.groupshape`: `CT_GroupShape` as a shape tree (`p:spTree`) and as a group
(`p:grpSp`): adding shapes, ids, extents, and the shape-element members it shares."""

# ruff: noqa: B023
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

from tests.oracle.harness import scenario


def tools(m):
    return (
        m.imp("oxml").parse_xml,
        m.imp("oxml.ns").nsdecls,
        m.imp("oxml.shapes.groupshape").CT_GroupShape,
    )


def norm(value):
    if isinstance(value, (list, tuple)):
        return [norm(v) for v in value]
    if hasattr(value, "xpath") and hasattr(value, "tag"):
        return ["element", value.tag]
    return value


def sp(nsd, i, x=None, y=None, cx=None, cy=None, extra=""):
    xfrm = ""
    if x is not None or cx is not None:
        off = f'<a:off x="{x}" y="{y}"/>' if x is not None else ""
        ext = f'<a:ext cx="{cx}" cy="{cy}"/>' if cx is not None else ""
        xfrm = f"<a:xfrm>{off}{ext}</a:xfrm>"
    return (
        f'<p:sp {nsd("a", "p")}><p:nvSpPr><p:cNvPr id="{i}" name="S{i}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f"<p:spPr>{xfrm}</p:spPr>{extra}</p:sp>"
    )


def tree(parse_xml, nsd, *kids, tag="p:spTree", ids=1):
    return parse_xml(
        f'<{tag} {nsd("a", "p")}><p:nvGrpSpPr><p:cNvPr id="{ids}" name="G"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        f"<p:grpSpPr/>{''.join(kids)}</{tag}>"
    )


def inner(xml):
    """`xml` of a child written without the namespace declarations the parent carries."""
    return xml.replace(
        ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"',
        "",
    )


@scenario
def scn_group_shape_adders(m, out):
    parse_xml, nsdecls, CT_GroupShape = tools(m)
    PP = m.imp("enum.shapes").PP_PLACEHOLDER
    tr = tree(parse_xml, nsdecls)
    a = tr.add_autoshape(2, "Rect", "rect", 1, 2, 3, 4)
    b = tr.add_textbox(3, "Text", 5, 6, 7, 8)
    c = tr.add_placeholder(4, "Title 3", PP.TITLE, "horz", "full", 0)
    d = tr.add_grpSp()
    e = tr.add_placeholder(5, "Pic", PP.PICTURE, "vert", "half", 3)
    m.record(
        "added",
        [a.tag, b.tag, c.tag, d.tag, e.tag, [x.tag for x in tr.iter_shape_elms()]],
    )
    m.record("xml", str(tr.xml))
    m.record("group facts", [d.shape_id, d.shape_name, d.x, d.cx])
    ext = parse_xml(
        f'<p:spTree {nsdecls("a", "p")}><p:nvGrpSpPr><p:cNvPr id="1" name="G"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/><p:extLst/></p:spTree>'
    )
    ext.add_autoshape(2, "A", "rect", 1, 2, 3, 4)
    ext.add_grpSp()
    m.record("before extLst", str(ext.xml))
    for label, fn in (
        ("autoshape bad", lambda: tr.add_autoshape(1, "n", "p", "x", 2, 3, 4)),
        ("autoshape few", lambda: tr.add_autoshape(1, "n", "p", 2, 3, 4)),
        (
            "autoshape kw",
            lambda: tr.add_autoshape(
                id_=7, name="kw", prst="rect", x=1, y=2, cx=3, cy=4
            ).get("id"),
        ),
        (
            "autoshape kw typo",
            lambda: tr.add_autoshape(
                id_=7, name="kw", prst="rect", x=1, y=2, cx=3, cyy=4
            ),
        ),
        ("textbox bad", lambda: tr.add_textbox(1, "n", None, 2, 3, 4)),
        ("textbox few", lambda: tr.add_textbox(1, "n", 2, 3, 4)),
        (
            "placeholder bad type",
            lambda: tr.add_placeholder(9, "n", 999, "horz", "full", 0),
        ),
        (
            "placeholder few",
            lambda: tr.add_placeholder(9, "n", PP.BODY, "horz", "full"),
        ),
        ("add_grpSp args", lambda: tr.add_grpSp(1)),
        ("add_grpSp ids", lambda: [tr.add_grpSp().shape_id for _ in range(3)]),
        (
            "placeholder body",
            lambda: str(tr.add_placeholder(20, "Body", PP.BODY, "horz", "full", 1).xml),
        ),
        (
            "placeholder date",
            lambda: str(
                tr.add_placeholder(21, "Date", PP.DATE, "horz", "half", 10).xml
            ),
        ),
    ):
        m.attempt(label, fn)
    m.record("final ids", [x.get("id") for x in tr.xpath("//p:cNvPr")])
    m.record("static new_grpSp", [str(CT_GroupShape.new_grpSp(7, "Group 6").xml)])
    m.attempt("new_grpSp bad", CT_GroupShape.new_grpSp, "x", 1, 2)
    m.attempt("new_grpSp few", CT_GroupShape.new_grpSp, 1)
    m.attempt("new_grpSp floats", lambda: str(CT_GroupShape.new_grpSp(1.5, 2.5).xml))
    m.attempt("new_grpSp str id", lambda: str(CT_GroupShape.new_grpSp("5", "x").xml))
    m.attempt("new_grpSp instance", lambda: str(tr.new_grpSp(3, "z").xml))
    m.attempt("new_grpSp kw", lambda: str(CT_GroupShape.new_grpSp(id_=3, name="z").xml))


@scenario
def scn_group_shape_ids(m, out):
    parse_xml, nsdecls, _CT_GroupShape = tools(m)
    cases = {
        "empty": tree(parse_xml, nsdecls),
        "dense": tree(
            parse_xml, nsdecls, sp(nsdecls, 2), sp(nsdecls, 3), sp(nsdecls, 4)
        ),
        "gaps": tree(
            parse_xml, nsdecls, sp(nsdecls, 2), sp(nsdecls, 5), sp(nsdecls, 9)
        ),
        "start gap": tree(parse_xml, nsdecls, sp(nsdecls, 4), ids=2),
        "unordered": tree(
            parse_xml, nsdecls, sp(nsdecls, 7), sp(nsdecls, 3), sp(nsdecls, 2)
        ),
        "huge": tree(parse_xml, nsdecls, sp(nsdecls, 99999999999999999999999)),
        "non digit": tree(parse_xml, nsdecls, sp(nsdecls, "x1"), sp(nsdecls, 2)),
        "zero": tree(parse_xml, nsdecls, sp(nsdecls, 0), sp(nsdecls, 1)),
        "negative": tree(parse_xml, nsdecls, sp(nsdecls, -3)),
        "dup": tree(parse_xml, nsdecls, sp(nsdecls, 2), sp(nsdecls, 2)),
        "unicode digits": tree(parse_xml, nsdecls, sp(nsdecls, "٣")),
        "superscript": tree(parse_xml, nsdecls, sp(nsdecls, "²")),
        "plus": tree(parse_xml, nsdecls, sp(nsdecls, "+4")),
        "other ids": tree(
            parse_xml,
            nsdecls,
            sp(
                nsdecls,
                2,
                extra='<p:extLst><p:ext uri="u"><x:y xmlns:x="u" id="50"/></p:ext></p:extLst>',
            ),
        ),
        "group": tree(parse_xml, nsdecls, tag="p:grpSp", ids=5),
    }
    for label, el in cases.items():
        m.attempt(
            f"{label} max_shape_id", lambda e=el: [e.max_shape_id, type(e.max_shape_id)]
        )
        m.attempt(f"{label} _next_shape_id", lambda e=el: e._next_shape_id)
        m.attempt(
            f"{label} iter_shape_elms",
            lambda e=el: [x.tag for x in e.iter_shape_elms()],
        )
        m.attempt(
            f"{label} iter_ph_elms", lambda e=el: [x.tag for x in e.iter_ph_elms()]
        )
    child = cases["gaps"].xpath("./p:sp")[1]
    m.attempt("child max id (document scope)", lambda: child.getparent().max_shape_id)
    m.attempt("set max_shape_id", setattr, cases["gaps"], "max_shape_id", 1)
    m.attempt("set _next_shape_id", setattr, cases["gaps"], "_next_shape_id", 1)
    outer = tree(parse_xml, nsdecls, sp(nsdecls, 2), sp(nsdecls, 3))
    grp = outer.add_grpSp()
    outer.remove(grp)
    m.attempt("detached ids", lambda: [grp.max_shape_id, grp._next_shape_id])
    m.attempt(
        "detached add_grpSp",
        lambda: [(g := grp.add_grpSp()).shape_id, g.shape_name],
    )
    outer.append(grp)
    m.attempt(
        "reattached ids",
        lambda: [outer.max_shape_id, outer._next_shape_id, str(outer.xml)],
    )


@scenario
def scn_shape_ids_in_a_deep_tree(m, out):
    parse_xml, nsdecls, _CT_GroupShape = tools(m)
    make = m.imp("oxml.xmlchemy").OxmlElement
    tr = tree(parse_xml, nsdecls, sp(nsdecls, 2))
    cur = tr.xpath("./p:nvGrpSpPr/p:nvPr")[0]
    for _ in range(60000):
        child = make("p:extLst")
        cur.append(child)
        cur = child
    cur.set("id", "7")
    m.record("ids", [tr.max_shape_id, tr._next_shape_id])
    added = tr.add_autoshape(tr._next_shape_id, "S", "rect", 0, 0, 1, 1)
    m.record("added", [added.shape_id, tr.max_shape_id, len(tr.xpath("./p:sp"))])
    group = tr.add_grpSp()
    m.record("group", [group.shape_id, group.shape_name])


@scenario
def scn_group_shape_iteration(m, out):
    parse_xml, nsdecls, _CT_GroupShape = tools(m)
    ph = '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr>'
    kids = [
        sp(nsdecls, 2),
        sp(nsdecls, 3).replace("<p:nvPr/>", ph),
        f'<p:graphicFrame {nsdecls("a", "p")}><p:nvGraphicFramePr><p:cNvPr id="4" name="T"/><p:cNvGraphicFramePr/><p:nvPr><p:ph idx="5"/></p:nvPr></p:nvGraphicFramePr></p:graphicFrame>',
        f'<p:pic {nsdecls("a", "p")}><p:nvPicPr><p:cNvPr id="6" name="P"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr></p:pic>',
        f'<p:cxnSp {nsdecls("a", "p")}><p:nvCxnSpPr><p:cNvPr id="7" name="C"/><p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr></p:cxnSp>',
        f'<p:contentPart {nsdecls("a", "p")} r:id="rId1" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/>',
        f"<p:extLst {nsdecls('p')}/>",
        "<!-- comment -->",
        f'<p:sp {nsdecls("a", "p")}><p:nvSpPr><p:cNvPr id="8" name="odd"/><p:cNvSpPr/><p:nvPr><p:ph/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>',
    ]
    tr = tree(parse_xml, nsdecls, *kids)
    m.record("shape elms", [x.tag for x in tr.iter_shape_elms()])
    m.attempt(
        "ph elms",
        lambda: [
            [x.tag, x.ph_idx, x.ph_type, x.ph_orient, x.ph_sz]
            for x in tr.iter_ph_elms()
        ],
    )
    it = tr.iter_shape_elms()
    first = next(it)
    first.getparent().remove(first)
    m.attempt("after removing the current", lambda: [x.tag for x in it])
    it2 = tr.iter_ph_elms()
    next(it2)
    tr.add_textbox(30, "T", 1, 2, 3, 4)
    m.attempt("with an append", lambda: [x.tag for x in it2])
    m.attempt("exhausted", next, it2)
    m.attempt("args", tr.iter_shape_elms, 1)
    m.attempt("args ph", tr.iter_ph_elms, 1)
    m.record(
        "iter is iter",
        [
            iter(it2) is it2,
            iter(tr.iter_shape_elms()) is not iter(tr.iter_shape_elms()),
        ],
    )
    m.attempt(
        "empty tree",
        lambda: [
            list(tree(parse_xml, nsdecls).iter_shape_elms()),
            list(tree(parse_xml, nsdecls).iter_ph_elms()),
        ],
    )
    sp_el = parse_xml(kids[1])
    m.record(
        "shape element ph members",
        [
            sp_el.ph.tag,
            sp_el.has_ph_elm,
            sp_el.ph_idx,
            sp_el.ph_type,
            sp_el.ph_orient,
            sp_el.ph_sz,
        ],
    )
    plain = parse_xml(kids[0])
    for attr in ("ph_idx", "ph_type", "ph_orient", "ph_sz"):
        m.attempt(f"plain {attr}", getattr, plain, attr)
    m.record("plain ph", [plain.ph, plain.has_ph_elm])


@scenario
def scn_group_extents_beyond_i128(m, out):
    parse_xml, nsdecls, _CT_GroupShape = tools(m)
    for label, x, cx in (
        ("i128 max plus one", 2**127 - 1, 1),
        ("past i128", 2**130, 5),
        ("span", -(2**127), 2**127 - 1),
        ("exact", 2**128 + 10, 1),
        ("negative", -(2**129), 3),
    ):
        outer = tree(parse_xml, nsdecls)
        grp = outer.add_grpSp()
        grp.add_autoshape(3, "A", "rect", x, 0, cx, 1)
        grp.add_autoshape(4, "B", "rect", 2**128 if label == "exact" else 0, 0, 1, 1)
        m.attempt(
            f"{label} extents",
            lambda g=grp: [[int(v), type(v).__name__] for v in g._child_extents],
        )
        m.attempt(
            f"{label} recalculate", lambda g=grp: [g.recalculate_extents(), str(g.xml)]
        )


@scenario
def scn_group_transform_and_extents(m, out):
    parse_xml, nsdecls, CT_GroupShape = tools(m)
    outer = tree(parse_xml, nsdecls)
    grp = outer.add_grpSp()
    m.record(
        "new group",
        [
            grp.x,
            grp.y,
            grp.cx,
            grp.cy,
            norm(grp.xfrm),
            norm(grp.chOff),
            norm(grp.chExt),
            norm(grp.get_or_add_xfrm()),
        ],
    )
    m.record(
        "child extents empty",
        [grp._child_extents, [type(v) for v in grp._child_extents]],
    )
    grp.add_autoshape(10, "A", "rect", 10, 20, 30, 40)
    grp.add_autoshape(11, "B", "rect", 5, 50, 100, 10)
    m.record(
        "child extents", [grp._child_extents, [type(v) for v in grp._child_extents]]
    )
    m.record("before recalc", [grp.x, grp.y, grp.cx, grp.cy])
    m.record(
        "recalc",
        [grp.recalculate_extents(), grp.x, grp.y, grp.cx, grp.cy, str(grp.xfrm.xml)],
    )
    m.record(
        "ch",
        [
            grp.chOff.get("x"),
            grp.chOff.get("y"),
            grp.chExt.get("cx"),
            grp.chExt.get("cy"),
        ],
    )
    nested = grp.add_grpSp()
    nested.add_autoshape(12, "C", "rect", 1000, 2000, 30, 40)
    nested.recalculate_extents()
    m.record(
        "nested",
        [[nested.x, nested.y, nested.cx, nested.cy], [grp.x, grp.y, grp.cx, grp.cy]],
    )
    outer.recalculate_extents()
    m.record("tree recalc is a no-op", [outer.recalculate_extents(), str(outer.xml)])
    loose = parse_xml(CT_GroupShape.new_grpSp(1, "L").xml)
    m.attempt("loose recalc", loose.recalculate_extents)
    m.attempt(
        "loose children", lambda: norm(loose.add_autoshape(2, "x", "rect", 1, 2, 3, 4))
    )
    m.attempt("loose recalc 2", loose.recalculate_extents)
    for label, kids in (
        ("no xfrm", [sp(nsdecls, 2)]),
        ("one without", [sp(nsdecls, 2), sp(nsdecls, 3, 1, 2, 3, 4)]),
        ("off only", [sp(nsdecls, 2, 1, 2)]),
        ("negative", [sp(nsdecls, 2, -5, -6, 10, 10), sp(nsdecls, 3, 3, 3, 1, 1)]),
        ("overflow", [sp(nsdecls, 2, 27273042316900, 0, 27273042316900, 1)]),
        ("zero size", [sp(nsdecls, 2, 4, 4, 0, 0)]),
        ("huge", [sp(nsdecls, 2, 0, 0, 10**25 + 1, 3)]),
    ):
        wrapper = tree(parse_xml, nsdecls)
        g = wrapper.add_grpSp()
        for k in kids:
            g.append(parse_xml(k))
        m.attempt(f"{label} extents", lambda: g._child_extents)
        m.attempt(f"{label} recalc", g.recalculate_extents)
        m.attempt(
            f"{label} after",
            lambda: [
                g.x,
                g.y,
                g.cx,
                g.cy,
                str(g.xfrm.xml) if g.xfrm is not None else None,
            ],
        )
    m.attempt("chOff on tree", lambda: [norm(outer.chOff), norm(outer.chExt)])
    m.attempt("xfrm on tree", lambda: norm(outer.xfrm))
    m.attempt("get_or_add_xfrm on tree", lambda: norm(outer.get_or_add_xfrm()))
    m.attempt("set group x", setattr, grp, "x", 77)
    m.attempt("group after set", lambda: [grp.x, grp.cx])
    m.attempt("group set bad", setattr, grp, "cx", -1)
    m.attempt(
        "group rot", lambda: [setattr(grp, "rot", 30), grp.rot, str(grp.xfrm.xml)]
    )
    m.attempt(
        "group flips", lambda: [setattr(grp, "flipV", True), grp.flipV, grp.flipH]
    )
    m.attempt("recalc args", grp.recalculate_extents, 1)
    m.attempt("get_or_add_xfrm args", grp.get_or_add_xfrm, 1)
    m.attempt("set extents", setattr, grp, "_child_extents", 1)
    m.attempt("set chOff", setattr, grp, "chOff", 1)
    m.attempt("set xfrm", setattr, grp, "xfrm", 1)


@scenario
def scn_shape_element_xfrm_members(m, out):
    parse_xml, nsdecls, _CT_GroupShape = tools(m)
    pic = parse_xml(
        f'<p:pic {nsdecls("a", "p")}><p:nvPicPr><p:cNvPr id="3" name="Pic"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill/><p:spPr/></p:pic>'
    )
    cxn = parse_xml(
        f'<p:cxnSp {nsdecls("a", "p")}><p:nvCxnSpPr><p:cNvPr id="4" name="Cxn"/><p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr><p:spPr><a:xfrm flipH="1"><a:off x="1" y="2"/><a:ext cx="3" cy="4"/></a:xfrm></p:spPr></p:cxnSp>'
    )
    gf = parse_xml(
        f'<p:graphicFrame {nsdecls("a", "p")}><p:nvGraphicFramePr><p:cNvPr id="5" name="Frame"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="10" y="20"/><a:ext cx="30" cy="40"/></p:xfrm><a:graphic/></p:graphicFrame>'
    )
    for label, el in (("pic", pic), ("cxn", cxn), ("frame", gf)):
        m.attempt(
            f"{label} read",
            lambda e=el: [
                e.x,
                e.y,
                e.cx,
                e.cy,
                e.rot,
                e.flipH,
                e.flipV,
                e.shape_id,
                e.shape_name,
                norm(e.xfrm),
            ],
        )
        for attr, value in (
            ("x", 5),
            ("y", 6),
            ("cx", 7),
            ("cy", 8),
            ("rot", 90.0),
            ("flipV", True),
        ):
            m.attempt(f"{label} set {attr}", setattr, el, attr, value)
        m.attempt(
            f"{label} after",
            lambda e=el: [e.x, e.y, e.cx, e.cy, e.rot, e.flipH, e.flipV, str(e.xml)],
        )
        m.attempt(f"{label} get_or_add_xfrm", lambda e=el: norm(e.get_or_add_xfrm()))
    m.attempt(
        "_get_xfrm_attr",
        lambda: [
            cxn._get_xfrm_attr(n)
            for n in ("x", "y", "cx", "cy", "flipH", "flipV", "rot")
        ],
    )
    m.attempt("_get_xfrm_attr bad name", cxn._get_xfrm_attr, "nope")
    m.attempt("_get_xfrm_attr no xfrm", pic._get_xfrm_attr, "x")
    bare = lambda: parse_xml(
        f'<p:pic {nsdecls("a", "p")}><p:nvPicPr><p:cNvPr id="3" name="P"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill/><p:spPr/></p:pic>'
    )
    m.attempt("_get_xfrm_attr not str no xfrm", bare()._get_xfrm_attr, 5)
    m.attempt("_get_xfrm_attr not str no xfrm tuple", bare()._get_xfrm_attr, ("x",))
    cold = bare()
    m.attempt(
        "_set_xfrm_attr not str adds the xfrm",
        lambda: [cold._set_xfrm_attr(5, 1)],
    )
    m.record("after not str", [str(cold.xml)])
    m.attempt("_get_xfrm_attr not str", cxn._get_xfrm_attr, 5)
    m.attempt("_get_xfrm_attr args", cxn._get_xfrm_attr)
    m.attempt("_set_xfrm_attr", lambda: [cxn._set_xfrm_attr("x", 42), cxn.x])
    m.attempt("_set_xfrm_attr bad name", cxn._set_xfrm_attr, "nope", 1)
    m.attempt("_set_xfrm_attr bad value", cxn._set_xfrm_attr, "x", "s")
    m.attempt("_set_xfrm_attr args", cxn._set_xfrm_attr, "x")
    m.attempt("_nvXxPr", lambda: [norm(e._nvXxPr) for e in (pic, cxn, gf)])
    m.attempt(
        "empty element _nvXxPr", lambda: parse_xml(f"<p:sp {nsdecls('p')}/>")._nvXxPr
    )
    m.attempt(
        "empty element shape_id", lambda: parse_xml(f"<p:sp {nsdecls('p')}/>").shape_id
    )
    m.attempt("empty element x", lambda: parse_xml(f"<p:sp {nsdecls('p')}/>").x)
    m.attempt("unknown member", lambda: parse_xml(f"<p:sp {nsdecls('p')}/>").nope)
    m.attempt(
        "set unknown member then read",
        lambda: [setattr(pic, "scratch", 1), pic.scratch],
    )
