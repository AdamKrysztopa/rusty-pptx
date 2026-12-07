"""`pptx.oxml.shapes.picture`: `CT_Picture` (its templates, factories, cropping and outline members)
and `CT_GroupShape.add_pic`."""

# ruff: noqa: RUF059
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

from tests.oracle.harness import scenario


def xml(element):
    """An element's serialization as a plain string: upstream's is a `str` subclass."""
    return str(element.xml)


def tools(m):
    return (
        m.imp("oxml").parse_xml,
        m.imp("oxml.ns").nsdecls,
        m.imp("oxml.shapes.picture").CT_Picture,
        m.imp("oxml.shapes.picture").CT_PictureNonVisual,
    )


def pic(m, **kw):
    CT_Picture = tools(m)[2]
    return CT_Picture.new_pic(7, "Picture 6", "d", "rId9", 100, 200, 300, 400)


def pic_xml(nsd, blip_fill, sp_pr="<p:spPr/>"):
    return (
        f'<p:pic {nsd("a", "p", "r")}><p:nvPicPr><p:cNvPr id="1" name="x"/><p:cNvPicPr/>'
        f"<p:nvPr/></p:nvPicPr>{blip_fill}{sp_pr}</p:pic>"
    )


@scenario
def scn_ct_picture_templates_and_factories(m, out):
    parse_xml, nsdecls, CT_Picture, _ = tools(m)
    for name in ("_pic_tmpl", "_pic_ph_tmpl", "_pic_video_tmpl"):
        m.record(name, getattr(CT_Picture, name)())
        m.attempt(f"{name} extra", getattr(CT_Picture, name), 1)
    for desc in (
        "kittens.jpg",
        "bits&bobs.png",
        "img&.png",
        "im<ag>e.png",
        "",
        "a\"b'c",
        "ünï",
        "tab\there",
    ):
        m.attempt(
            f"new_pic {desc!r}",
            lambda d=desc: xml(
                CT_Picture.new_pic(7, "Picture 6", d, "rId9", 100, 200, 300, 400)
            ),
        )
        m.attempt(
            f"new_ph_pic {desc!r}",
            lambda d=desc: xml(CT_Picture.new_ph_pic(7, "Picture 6", d, "rId9")),
        )
    for args in (
        (1, "n", 5, "r", 1, 2, 3, 4),
        (1, "n", None, "r", 1, 2, 3, 4),
        (1, "n", "d", "r", "x", 2, 3, 4),
        (1, "n", "d", "r", 1.5, 2.5, 3.5, 4.5),
        (1.5, "n", "d", "r", 1, 2, 3, 4),
        ("1", "n", "d", "r", 1, 2, 3, 4),
        (1, "n<&>", "d", "r", 1, 2, 3, 4),
        (10**20, "big", "d", "r", 10**20, -(10**20), 0, 1),
        (True, "bool", "d", "r", True, False, 1, 0),
        (1, "n", "d", "r", 1, 2, 3),
        (1, "n", "d", "r", 1, 2, 3, 4, 5),
    ):
        m.attempt(f"new_pic {args!r}"[:70], lambda a=args: xml(CT_Picture.new_pic(*a)))
    m.attempt(
        "new_pic kwargs",
        lambda: xml(
            CT_Picture.new_pic(
                shape_id=1, name="n", desc="d", rId="r", x=1, y=2, cx=3, cy=4
            )
        ),
    )
    m.attempt(
        "new_pic bad kwarg",
        lambda: CT_Picture.new_pic(
            shape_id=1, name="n", desc="d", rId="r", x=1, y=2, cx=3, dy=4
        ),
    )
    m.attempt(
        "new_ph_pic kwargs",
        lambda: xml(CT_Picture.new_ph_pic(id_=3, name="n", desc="d", rId="r")),
    )
    m.attempt("new_ph_pic few", CT_Picture.new_ph_pic, 1, "n", "d")
    m.attempt("new_ph_pic many", CT_Picture.new_ph_pic, 1, "n", "d", "r", 5)
    m.attempt("new_ph_pic markup in name", CT_Picture.new_ph_pic, 1, "n<x", "d", "r")
    m.attempt("new_ph_pic markup in desc", CT_Picture.new_ph_pic, 1, "n", "d<x", "r")
    m.attempt("new_ph_pic amp in desc", CT_Picture.new_ph_pic, 1, "n", "d&x", "r")
    m.attempt("new_ph_pic numbers", lambda: xml(CT_Picture.new_ph_pic(3.5, 4, 5, 6)))
    m.attempt(
        "new_ph_pic id str", lambda: xml(CT_Picture.new_ph_pic("x", "n", "d", "r"))
    )
    for args in (
        (1, "v", "rIdv", "rIdm", "rIdp", 1, 2, 3, 4),
        (1, "v&", "rIdv", "rIdm", "rIdp", 1, 2, 3, 4),
        (1, "v", "rIdv", "rIdm", "rIdp", 1, 2, 3),
    ):
        m.attempt(
            f"new_video_pic {args!r}"[:70],
            lambda a=args: xml(CT_Picture.new_video_pic(*a)),
        )
    m.attempt(
        "new_video_pic kwargs",
        lambda: xml(
            CT_Picture.new_video_pic(
                shape_id=1,
                shape_name="v",
                video_rId="a",
                media_rId="b",
                poster_frame_rId="c",
                x=1,
                y=2,
                cx=3,
                cy=4,
            )
        ),
    )
    p = pic(m)
    m.record(
        "instance access",
        [p.new_pic is not None, p._pic_tmpl() == CT_Picture._pic_tmpl()],
    )
    m.record("instance factories", xml(p.new_ph_pic(1, "n", "d", "r")))
    m.record("tags", [p.tag, p.shape_id, p.shape_name, p.has_ph_elm, p.blip_rId])


@scenario
def scn_ct_picture_members(m, out):
    parse_xml, nsdecls, CT_Picture, _ = tools(m)
    p = pic(m)
    for side in ("l", "t", "r", "b"):
        m.record(f"srcRect_{side} default", getattr(p, f"srcRect_{side}"))
        m.attempt(f"_srcRect_x({side})", p._srcRect_x, side)
    m.attempt("_srcRect_x none", p._srcRect_x, None)
    m.attempt("_srcRect_x int", p._srcRect_x, 5)
    m.attempt("_srcRect_x bad name", p._srcRect_x, "nope")
    m.attempt("_srcRect_x arity", p._srcRect_x)
    m.record("blip_rId", p.blip_rId)
    p.srcRect_l = 0.25
    m.record("after l", xml(p))
    for side, value in (
        ("t", 1),
        ("r", -0.5),
        ("b", 1.5),
        ("l", 0),
        ("t", True),
        ("r", 10**3),
    ):
        m.attempt(
            f"set {side}={value!r}",
            lambda s=side, v=value: setattr(p, f"srcRect_{s}", v),
        )
        m.record(f"get {side}", getattr(p, f"srcRect_{side}"))
    for value in ("x", None, [1], 1j, float("nan"), float("inf"), "0.5"):
        m.attempt(f"set bad {value!r}", lambda v=value: setattr(p, "srcRect_b", v))
    m.record("xml", xml(p))
    for label, fill in (
        ("no blip", "<p:blipFill><a:stretch><a:fillRect/></a:stretch></p:blipFill>"),
        ("blip no embed", "<p:blipFill><a:blip/></p:blipFill>"),
        ("blip link", '<p:blipFill><a:blip r:link="rId3"/></p:blipFill>'),
        ("embed empty", '<p:blipFill><a:blip r:embed=""/></p:blipFill>'),
        (
            "srcRect only",
            '<p:blipFill><a:blip r:embed="rId2"/><a:srcRect l="12500" b="-3"/></p:blipFill>',
        ),
        (
            "srcRect junk",
            '<p:blipFill><a:blip r:embed="rId2"/><a:srcRect l="x"/></p:blipFill>',
        ),
    ):
        el = parse_xml(pic_xml(nsdecls, fill))
        m.attempt(f"{label} blip_rId", lambda e=el: e.blip_rId)
        for side in ("l", "t", "r", "b"):
            m.attempt(
                f"{label} srcRect_{side}",
                lambda e=el, s=side: getattr(e, f"srcRect_{s}"),
            )
    nb = parse_xml(f"<p:pic {nsdecls('p')}><p:nvPicPr/></p:pic>")
    m.attempt("no blipFill blip_rId", lambda: nb.blip_rId)
    m.attempt("no blipFill srcRect_l", lambda: nb.srcRect_l)
    m.attempt("no blipFill set", lambda: setattr(nb, "srcRect_l", 1.0))
    m.attempt("no spPr ln", lambda: nb.ln)
    m.attempt("no spPr get_or_add_ln", lambda: nb.get_or_add_ln())
    q = pic(m)
    m.record("ln absent", q.ln)
    ln = q.get_or_add_ln()
    m.record("ln added", [ln.tag, q.ln is ln, q.get_or_add_ln() is ln, xml(q)])
    m.attempt("get_or_add_ln arity", q.get_or_add_ln, 1)


@scenario
def scn_ct_picture_cropping(m, out):
    parse_xml, nsdecls, CT_Picture, _ = tools(m)
    cases = [
        ((400, 300), (300, 300)),
        ((300, 400), (300, 300)),
        ((300, 300), (300, 300)),
        ((1, 1), (2, 1)),
        ((0, 5), (3, 3)),
        ((5, 0), (3, 3)),
        ((5, 5), (0, 3)),
        ((5, 5), (3, 0)),
        ((5, 5), (None, 3)),
        ((3, 2), (3.0, 2.0)),
        ((10**30 + 1, 3), (7, 3)),
        ((1, 3), (10**30, 7)),
        ((150, 214), (5486400, 4114800)),
        ((150, 214), (1, 1)),
        ((-3, 4), (3, 4)),
        ((0, 5), (-3, 3)),
        ((-1, 1), (0, 5)),
        ((-1, 1), (0.0, -5)),
        ((5, 0), (-3, 3)),
        ((3, 4), (-3, 4)),
        ((float("nan"), 1), (1, 1)),
        ((float("inf"), 1), (1, 1)),
        ((1, 1), (float("inf"), 1)),
        ((3,), (3, 3)),
        ((3, 3, 3), (3, 3)),
        ((3, 3), (3,)),
        (3, (3, 3)),
        ((3, 3), None),
        ("ab", "cd"),
        ((True, 2), (3, False)),
        ((2**63, 2), (2**64, 3)),
    ]
    p = pic(m)
    for image_size, view_size in cases:
        m.attempt(
            f"_fill_cropping {image_size!r} {view_size!r}"[:90],
            lambda i=image_size, v=view_size: p._fill_cropping(i, v),
        )
    for image_size, view_size in cases:
        q = pic(m)
        m.attempt(
            f"crop_to_fit {image_size!r} {view_size!r}"[:90],
            lambda q=q, i=image_size, v=view_size: q.crop_to_fit(i, v),
        )
        m.record("  -> sides", [q.srcRect_l, q.srcRect_t, q.srcRect_r, q.srcRect_b])
        m.record("  -> xml", xml(q))
    m.attempt("_fill_cropping arity", p._fill_cropping, (1, 1))
    m.attempt("crop_to_fit arity", p.crop_to_fit)
    nb = parse_xml(f"<p:pic {nsdecls('p')}><p:nvPicPr/></p:pic>")
    m.attempt("crop_to_fit without blipFill", nb.crop_to_fit, (1, 1), (1, 1))


@scenario
def scn_ct_group_shape_add_pic(m, out):
    parse_xml, nsdecls, CT_Picture, _ = tools(m)
    tree = parse_xml(
        f'<p:spTree {nsdecls("a", "p")}><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        "<p:grpSpPr/><p:extLst/></p:spTree>"
    )
    added = tree.add_pic(2, "Picture 1", "a&b", "rId5", 1, 2, 3, 4)
    m.record("added", [added.tag, xml(added)])
    m.record("tree", xml(tree))
    m.attempt("bad desc", tree.add_pic, 3, "n", 5, "r", 1, 2, 3, 4)
    m.record("after bad", [c.tag for c in tree])
    m.attempt("arity", tree.add_pic, 3, "n", "d")
    m.attempt(
        "kwargs",
        lambda: xml(
            tree.add_pic(id_=4, name="n", desc="d", rId="r", x=1, y=2, cx=3, cy=4)
        ),
    )
    m.record("order", [c.tag for c in tree])
