"""`pptx.oxml.shapes.connector` and the freeform members of `pptx.oxml.shapes.autoshape` and
`pptx.oxml.shapes.groupshape`: `CT_Connector.new_cxnSp`, `CT_GroupShape.add_cxnSp` and
`add_freeform_sp`, `CT_Shape.new_freeform_sp` and `add_path`, `CT_Path2DList.add_path` and the
`CT_Path2D` operations."""

# ruff: noqa: B023
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

from tests.oracle.harness import scenario


def tools(m):
    return (
        m.imp("oxml").parse_xml,
        m.imp("oxml.ns").nsdecls,
        m.imp("oxml.shapes.connector").CT_Connector,
        m.imp("oxml.shapes.autoshape").CT_Shape,
        m.imp("oxml.shapes.groupshape").CT_GroupShape,
    )


def tree(parse_xml, nsd, *kids, tag="p:spTree"):
    return parse_xml(
        f'<{tag} {nsd("a", "p")}><p:nvGrpSpPr><p:cNvPr id="1" name="G"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        f"<p:grpSpPr/>{''.join(kids)}</{tag}>"
    )


def sp(nsd, i, sppr="", extra=""):
    return (
        f'<p:sp {nsd("a", "p")}><p:nvSpPr><p:cNvPr id="{i}" name="S{i}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f"<p:spPr>{sppr}</p:spPr>{extra}</p:sp>"
    )


@scenario
def scn_new_cxnsp_and_adders(m, out):
    parse_xml, nsdecls, CT_Connector, CT_Shape, _CT_GroupShape = tools(m)
    MSO_CONNECTOR = m.imp("enum.shapes").MSO_CONNECTOR
    cases = {
        "plain": (7, "Connector 6", "line", 1, 2, 3, 4, False, False),
        "flip h": (7, "Connector 6", "line", 1, 2, 3, 4, True, False),
        "flip v": (7, "Connector 6", "line", 1, 2, 3, 4, False, True),
        "flip both": (7, "Connector 6", "bentConnector3", 1, 2, 3, 4, True, True),
        "truthy": (7, "c", "curvedConnector3", 1, 2, 3, 4, 1, "x"),
        "falsy": (7, "c", "line", 1, 2, 3, 4, 0, ""),
        "none flips": (7, "c", "line", 1, 2, 3, 4, None, None),
        "float coords": (7.5, "c", "line", 1.5, 2.25, 3.0, 4e20, False, False),
        "bool coords": (True, "c", "line", True, False, True, False, False, False),
        "str coords": ("7", "c", "line", "1", "2", "3", "4", False, False),
        "big coords": (10**25, "c", "line", 10**25, -(10**25), 0, 0, False, False),
        "escaped name": (7, "<&>\"'", "li<ne", 1, 2, 3, 4, False, False),
        "empty": (0, "", "", 0, 0, 0, 0, False, False),
        "none id": (None, "c", "line", 1, 2, 3, 4, False, False),
        "none prst": (7, "c", None, 1, 2, 3, 4, False, False),
        "int name": (7, 5, "line", 1, 2, 3, 4, False, False),
        "list x": (7, "c", "line", [1], 2, 3, 4, False, False),
        "nan": (7, "c", "line", float("nan"), float("inf"), 3, 4, False, False),
        "quote": (7, 'a"b', "line", 1, 2, 3, 4, False, False),
    }
    for label, args in cases.items():
        m.attempt(
            f"new_cxnSp {label}", lambda a=args: str(CT_Connector.new_cxnSp(*a).xml)
        )
    m.attempt(
        "new_cxnSp kw",
        lambda: str(
            CT_Connector.new_cxnSp(
                id_=1,
                name="n",
                prst="line",
                x=1,
                y=2,
                cx=3,
                cy=4,
                flipH=True,
                flipV=False,
            ).xml
        ),
    )
    m.attempt("new_cxnSp few", CT_Connector.new_cxnSp, 1, "n", "line", 1, 2, 3, 4, True)
    m.attempt(
        "new_cxnSp many",
        CT_Connector.new_cxnSp,
        1,
        "n",
        "line",
        1,
        2,
        3,
        4,
        True,
        False,
        1,
    )
    m.attempt(
        "new_cxnSp typo",
        lambda: CT_Connector.new_cxnSp(1, "n", "line", 1, 2, 3, 4, True, False, x2=1),
    )
    m.attempt("new_cxnSp none", CT_Connector.new_cxnSp)
    probe = parse_xml(
        f'<p:cxnSp {nsdecls("a", "p")}><p:nvCxnSpPr><p:cNvPr id="1" name="x"/><p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr><p:spPr/></p:cxnSp>'
    )
    m.attempt(
        "new_cxnSp from element",
        lambda: str(probe.new_cxnSp(2, "n", "line", 1, 2, 3, 4, False, True).xml),
    )
    m.record(
        "connector parts",
        [
            probe.xpath("./p:nvCxnSpPr")[0].tag,
            probe.xpath("./p:spPr")[0].tag,
            probe.shape_id,
            probe.shape_name,
            probe.x,
            probe.flipH,
        ],
    )

    tr = tree(parse_xml, nsdecls)
    for kind in MSO_CONNECTOR:
        m.attempt(
            f"add_cxnSp {kind!r}",
            lambda k=kind: str(
                tr.add_cxnSp(9, "Connector 8", k, 1, 2, 3, 4, False, True).xml
            ),
        )
    m.record("tree", str(tr.xml))
    for label, args in {
        "int type": (9, "n", 1, 1, 2, 3, 4, False, False),
        "str type": (9, "n", "line", 1, 2, 3, 4, False, False),
        "none type": (9, "n", None, 1, 2, 3, 4, False, False),
        "bad coords": (9, "n", MSO_CONNECTOR.STRAIGHT, "x", 2, 3, 4, False, False),
        "few": (9, "n", MSO_CONNECTOR.STRAIGHT, 2, 3, 4, False, False),
        "many": (9, "n", MSO_CONNECTOR.STRAIGHT, 1, 2, 3, 4, False, False, 1),
    }.items():
        before = len(tr.xpath("./*"))
        m.attempt(f"add_cxnSp {label}", lambda a=args: tr.add_cxnSp(*a).tag)
        m.record(f"add_cxnSp {label} count", len(tr.xpath("./*")) - before)
    m.attempt(
        "add_cxnSp kw",
        lambda: (
            tr.add_cxnSp(
                id_=3,
                name="k",
                type_member=MSO_CONNECTOR.CURVE,
                x=1,
                y=2,
                cx=3,
                cy=4,
                flipH=1,
                flipV=0,
            ).tag
        ),
    )
    ext = tree(parse_xml, nsdecls)
    ext.append(parse_xml(f"<p:extLst {nsdecls('p')}/>"))
    ext.add_cxnSp(2, "c", MSO_CONNECTOR.ELBOW, 1, 2, 3, 4, False, False)
    ext.add_freeform_sp(1, 2, 3, 4)
    m.record("before extLst", [child.tag for child in ext.xpath("./*")])

    free = tree(parse_xml, nsdecls, sp(nsdecls, 2), sp(nsdecls, 5), sp(nsdecls, 9))
    made = free.add_freeform_sp(10, 20, 30, 40)
    m.record(
        "add_freeform_sp",
        [
            str(made.xml),
            made.shape_id,
            made.shape_name,
            [c.tag for c in free.xpath("./*")][-2:],
        ],
    )
    again = free.add_freeform_sp(1, 2, 3, 4)
    m.record("second freeform", [again.shape_id, again.shape_name])
    for label, args in {
        "floats": (1.5, 2.5, 3.5, 4.5),
        "strings": ("1", "2", "3", "4"),
        "none": (None, 2, 3, 4),
        "bool": (True, False, True, False),
        "big": (10**25, 0, 0, 0),
        "list": ([1], 2, 3, 4),
        "few": (1, 2, 3),
        "many": (1, 2, 3, 4, 5),
    }.items():
        before = len(free.xpath("./*"))
        m.attempt(
            f"add_freeform_sp {label}", lambda a=args: str(free.add_freeform_sp(*a).xml)
        )
        m.record(f"add_freeform_sp {label} count", len(free.xpath("./*")) - before)
    m.attempt(
        "add_freeform_sp kw",
        lambda: free.add_freeform_sp(x=1, y=2, cx=3, cy=4).shape_name,
    )
    m.attempt(
        "add_freeform_sp typo", lambda: free.add_freeform_sp(x=1, y=2, cx=3, cz=4)
    )
    grp = tree(parse_xml, nsdecls, tag="p:grpSp")
    m.record(
        "in group",
        [
            grp.add_freeform_sp(1, 2, 3, 4).shape_name,
            grp.add_cxnSp(3, "c", MSO_CONNECTOR.STRAIGHT, 1, 2, 3, 4, False, False).tag,
        ],
    )
    big = tree(parse_xml, nsdecls, sp(nsdecls, 99999999999999999999999))
    m.attempt("freeform huge id", lambda: [big.add_freeform_sp(1, 2, 3, 4).shape_id])
    junk = tree(parse_xml, nsdecls, sp(nsdecls, "x1"))
    m.attempt("freeform junk id", lambda: junk.add_freeform_sp(1, 2, 3, 4).shape_name)
    m.record(
        "static members",
        [
            type(CT_Shape.__dict__.get("new_freeform_sp")),
            type(CT_Connector.__dict__.get("new_cxnSp")),
        ],
    )


@scenario
def scn_freeform_sp_and_paths(m, out):
    parse_xml, nsdecls, _CT_Connector, CT_Shape, _CT_GroupShape = tools(m)
    for label, args in {
        "plain": (7, "Freeform 6", 1, 2, 3, 4),
        "float": (7.9, "f", 1.9, 2.1, 3.5, -4.5),
        "bool": (True, "f", True, False, 1, 0),
        "big": (10**20, "f", 10**20, 10**20, 10**20, 10**20),
        "str id": ("7", "f", 1, 2, 3, 4),
        "str coord": (7, "f", "1", 2, 3, 4),
        "none name": (7, None, 1, 2, 3, 4),
        "int name": (7, 5, 1, 2, 3, 4),
        "none coord": (7, "f", None, 2, 3, 4),
        "nan": (7, "f", float("nan"), 2, 3, 4),
        "inf": (7, "f", float("inf"), 2, 3, 4),
        "percent": (7, "100%", 1, 2, 3, 4),
        "angle": (7, "<&>", 1, 2, 3, 4),
        "list": (7, "f", [1], 2, 3, 4),
        "few": (7, "f", 1, 2, 3),
        "many": (7, "f", 1, 2, 3, 4, 5),
    }.items():
        m.attempt(
            f"new_freeform_sp {label}",
            lambda a=args: str(CT_Shape.new_freeform_sp(*a).xml),
        )
    m.attempt(
        "new_freeform_sp kw",
        lambda: str(
            CT_Shape.new_freeform_sp(shape_id=1, name="n", x=1, y=2, cx=3, cy=4).xml
        ),
    )
    m.attempt(
        "new_freeform_sp typo",
        lambda: CT_Shape.new_freeform_sp(shape_id=1, name="n", x=1, y=2, cx=3, cz=4),
    )
    m.attempt("new_freeform_sp none", CT_Shape.new_freeform_sp)
    plain = parse_xml(sp(nsdecls, 4, "<a:xfrm/>"))
    m.attempt("add_path not freeform", lambda: plain.add_path(w=1, h=2))
    m.attempt("add_path not freeform pos", lambda: plain.add_path(1, 2))
    free = CT_Shape.new_freeform_sp(7, "Freeform 6", 1, 2, 3, 4)

    def paths(shape):
        return shape.xpath("./p:spPr/a:custGeom/a:pathLst/a:path")

    m.record("custGeom", [len(free.xpath("./p:spPr/a:custGeom")), len(paths(free))])
    path = free.add_path(w=100, h=200)
    m.record("path", [path.tag, path.get("w"), path.get("h"), str(path.xml)])
    path2 = free.add_path(300, 400)
    m.record(
        "path2", [path2.get("w"), path2.get("h"), len(paths(free)), path2 is not path]
    )
    for label, kwargs in {
        "w none": {"w": None, "h": 1},
        "h none": {"w": 1, "h": None},
        "negative w": {"w": -1, "h": 1},
        "negative h": {"w": 1, "h": -1},
        "float": {"w": 1.5, "h": 2.5},
        "str": {"w": "5", "h": "6"},
        "big": {"w": 10**25, "h": 1},
        "bool": {"w": True, "h": False},
        "bad str": {"w": "x", "h": 1},
        "zero": {"w": 0, "h": 0},
    }.items():
        before = len(paths(free))
        m.attempt(f"add_path {label}", lambda k=kwargs: [free.add_path(**k).tag])
        m.record(
            f"add_path {label} state",
            [
                len(paths(free)) - before,
                [(p.get("w"), p.get("h")) for p in paths(free)][before:],
            ],
        )
    m.attempt("add_path none", free.add_path)
    m.attempt("add_path one", free.add_path, 1)
    m.attempt("add_path three", free.add_path, 1, 2, 3)
    m.attempt("add_path typo", lambda: free.add_path(w=1, k=2))
    lst = free.xpath("./p:spPr/a:custGeom/a:pathLst")[0]
    m.attempt(
        "list add_path",
        lambda: [lst.add_path(5, 6).get("w"), lst.add_path(w=7, h=8).get("h")],
    )
    m.attempt("list add_path none", lst.add_path)
    m.attempt("list add_path bad", lambda: lst.add_path("x", 1))
    m.record("list state", [(p.get("w"), p.get("h")) for p in paths(free)])
    no_lst = parse_xml(sp(nsdecls, 5, "<a:custGeom/>"))
    m.attempt(
        "add_path creates pathLst", lambda: [no_lst.add_path(1, 2).tag, str(no_lst.xml)]
    )
    path = paths(free)[0]
    m.record("empty path", [len(path.xpath("./*"))])
    mv = path.add_moveTo(10, 20)
    ln = path.add_lnTo(30, 40)
    cl = path.add_close()
    pt = lambda e, n: e.xpath("./a:pt")[0].get(n)
    m.record(
        "ops",
        [
            mv.tag,
            ln.tag,
            cl.tag,
            str(path.xml),
            pt(mv, "x"),
            pt(mv, "y"),
            pt(ln, "x"),
            pt(ln, "y"),
        ],
    )
    m.record("order", [c.tag for c in path.xpath("./*")][-3:])
    for name in ("add_moveTo", "add_lnTo"):
        fn = getattr(path, name)
        for label, args in {
            "floats": (1.5, 2.5),
            "bool": (True, False),
            "str": ("1", "2"),
            "bad str": ("x", 2),
            "none x": (None, 2),
            "none y": (1, None),
            "negative": (-1, -2),
            "big": (10**25, 1),
            "big y": (1, 10**25),
            "nan": (float("nan"), 1),
            "list": ([1], 2),
        }.items():
            before = len(path.xpath("./*"))
            m.attempt(f"{name} {label}", lambda a=args: [fn(*a).tag])
            m.record(
                f"{name} {label} state",
                [
                    len(path.xpath("./*")) - before,
                    [
                        (c.tag, [(p.get("x"), p.get("y")) for p in c.xpath("./*")])
                        for c in path.xpath("./*")
                    ][before:],
                ],
            )
        m.attempt(f"{name} none", fn)
        m.attempt(f"{name} one", fn, 1)
        m.attempt(f"{name} three", fn, 1, 2, 3)
        m.attempt(f"{name} kw", lambda: fn(y=3, x=4).tag)
        m.attempt(f"{name} typo", lambda: fn(x=3, z=4))
    m.attempt("add_close args", path.add_close, 1)
    m.attempt("add_close", lambda: path.add_close().tag)
    m.record("final path", str(path.xml))
    m.record("final shape", str(free.xml))


@scenario
def scn_txbody_of_an_element_that_declares_none(m, out):
    parse_xml, nsdecls, *_ = tools(m)
    shapes = {
        "p:cxnSp": "<p:nvCxnSpPr/>",
        "p:pic": "<p:nvPicPr/>",
        "p:graphicFrame": "<p:nvGraphicFramePr/>",
    }
    for tag, first in shapes.items():
        for label, body in (
            ("absent", ""),
            ("present", "<p:txBody><a:bodyPr/><a:p/></p:txBody>"),
            ("another namespace", "<a:txBody/>"),
        ):
            element = parse_xml(f"<{tag} {nsdecls('a', 'p')}>{first}{body}</{tag}>")
            found = element.txBody
            m.record(
                f"{tag} {label}",
                [found is None, None if found is None else str(found.xml)],
            )
            if found is not None:
                m.record(f"{tag} {label} is the child", found is element[1])
        m.attempt(f"{tag} assign", setattr, element, "txBody", None)
