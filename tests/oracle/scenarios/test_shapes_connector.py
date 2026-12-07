"""`pptx.shapes.connector`: `Connector` begin and end points, connecting to shape sites, line
format, and `add_connector` on a slide and on a group."""

# ruff: noqa: B023
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

from tests.oracle.harness import scenario

PRS = "shp-connector-props.pptx"


def blank(m):
    prs = m.root.Presentation()
    return prs, prs.slides.add_slide(prs.slide_layouts[6])


def facts(c):
    return [
        type(c.begin_x),
        c.begin_x,
        c.begin_y,
        c.end_x,
        c.end_y,
        c.left,
        c.top,
        c.width,
        c.height,
        str(c.element.xml),
    ]


@scenario
def scn_connector_four_quadrants(m, out):
    MSO_CONNECTOR = m.imp("enum.shapes").MSO_CONNECTOR
    connector_mod = m.imp("shapes.connector")
    prs, slide = blank(m)
    shapes = slide.shapes
    quadrants = {
        "down-right": (100, 200, 400, 700),
        "down-left": (400, 200, 100, 700),
        "up-right": (100, 700, 400, 200),
        "up-left": (400, 700, 100, 200),
        "flat": (100, 200, 400, 200),
        "plumb": (100, 200, 100, 700),
        "point": (100, 200, 100, 200),
    }
    for kind in (MSO_CONNECTOR.STRAIGHT, MSO_CONNECTOR.ELBOW, MSO_CONNECTOR.CURVE):
        for name, args in quadrants.items():
            c = shapes.add_connector(kind, *args)
            m.record(f"{kind.name} {name}", [type(c), c.shape_type, *facts(c)])
            m.record(f"{kind.name} {name} line", [c.line is c.line, c.ln])
    c0 = shapes[0]
    m.record(
        "shape protocol",
        [
            isinstance(c0, connector_mod.Connector),
            c0.shape_id,
            c0.name,
            c0.is_placeholder,
            c0.has_text_frame,
            c0.has_chart,
            c0.has_table,
            c0.rotation,
            c0.element is c0._element,
            c0 == shapes[0],
            c0 != shapes[1],
            c0 == shapes[1],
        ],
    )
    m.attempt("hash", hash, c0)
    m.attempt("repr", lambda: repr(c0).split(" at ")[0])
    m.attempt("text frame", lambda: c0.text_frame)
    _odd_prs, odd_slide = blank(m)
    odd = odd_slide.shapes
    m.attempt("type id", lambda: odd.add_connector(MSO_CONNECTOR.MIXED, 1, 2, 3, 4))
    for label, args in {
        "floats": (1.5, 2.5, 30.7, 40.1),
        "bools": (True, False, False, True),
        "negative": (-100, -200, 300, 400),
        "big": (10**9, 10**9, -(10**9), -(10**9)),
        "huge": (10**20, 0, 0, 10**20),
        "strings": ("1", "2", "3", "4"),
        "none": (None, 2, 3, 4),
        "mixed": (1, 2.5, 3, "x"),
        "nan": (float("nan"), 1, 2, 3),
        "equal float": (2.0, 2, 2, 2.0),
    }.items():
        m.attempt(
            f"add {label}",
            lambda a=args: facts(odd.add_connector(MSO_CONNECTOR.STRAIGHT, *a)),
        )
    m.record("count after odd adds", len(odd))
    for label, call in {
        "none": lambda: odd.add_connector(),
        "few": lambda: odd.add_connector(MSO_CONNECTOR.STRAIGHT, 1, 2, 3),
        "many": lambda: odd.add_connector(MSO_CONNECTOR.STRAIGHT, 1, 2, 3, 4, 5),
        "keywords": lambda: facts(
            odd.add_connector(
                connector_type=MSO_CONNECTOR.ELBOW,
                begin_x=1,
                begin_y=2,
                end_x=30,
                end_y=40,
            )
        ),
        "typo": lambda: odd.add_connector(
            connector_type=MSO_CONNECTOR.ELBOW, begin_x=1, begin_y=2, end_x=3, end_z=4
        ),
        "dup": lambda: odd.add_connector(
            MSO_CONNECTOR.ELBOW, 1, 2, 3, 4, connector_type=MSO_CONNECTOR.ELBOW
        ),
        "type int": lambda: odd.add_connector(1, 1, 2, 3, 4),
        "type str": lambda: odd.add_connector("line", 1, 2, 3, 4),
        "type none": lambda: odd.add_connector(None, 1, 2, 3, 4),
        "type other enum": lambda: odd.add_connector(
            m.imp("enum.shapes").MSO_SHAPE.RECTANGLE, 1, 2, 3, 4
        ),
    }.items():
        m.attempt(f"add error {label}", call)
    m.record("count after errors", len(odd))
    m.record("ids", [s.shape_id for s in shapes])
    prs.save(f"{out}/quadrants.pptx")
    back = m.root.Presentation(f"{out}/quadrants.pptx")
    m.record(
        "reopened",
        [
            (type(s), s.begin_x, s.begin_y, s.end_x, s.end_y, s.shape_type)
            for s in back.slides[0].shapes
        ],
    )


@scenario
def scn_connector_set_points(m, out):
    MSO_CONNECTOR = m.imp("enum.shapes").MSO_CONNECTOR
    prs, slide = blank(m)
    shapes = slide.shapes
    quadrants = {
        "down-right": (1000, 2000, 4000, 7000),
        "down-left": (4000, 2000, 1000, 7000),
        "up-right": (1000, 7000, 4000, 2000),
        "up-left": (4000, 7000, 1000, 2000),
        "point": (1000, 2000, 1000, 2000),
    }
    values = (
        -50,
        0,
        999,
        1000,
        1001,
        2500,
        3999,
        4000,
        4001,
        9000,
        1000.9,
        True,
        "1500",
    )
    for qname, q in quadrants.items():
        for prop in ("begin_x", "begin_y", "end_x", "end_y"):
            for value in values:
                c = shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *q)
                label = f"{qname} {prop} {value!r}"
                m.attempt(label, lambda: setattr(c, prop, value))
                m.record(
                    f"{label} after",
                    facts(c)[:5]
                    + [
                        c.element.xpath("//a:xfrm")[-1].get("flipH"),
                        c.element.xpath("//a:xfrm")[-1].get("flipV"),
                    ],
                )
    c = shapes.add_connector(MSO_CONNECTOR.STRAIGHT, 1000, 2000, 4000, 7000)
    for prop in ("begin_x", "begin_y", "end_x", "end_y"):
        for label, value in {
            "none": None,
            "list": [1],
            "object": object(),
            "nan": float("nan"),
            "inf": float("inf"),
            "huge up": 10**20,
            "huge down": -(10**20),
            "range edge": 27273042316900,
            "range over": 27273042316901,
            "range low": -27273042329600,
            "range under": -27273042329601,
            "bad str": "x",
        }.items():
            m.attempt(f"{prop} {label}", lambda: setattr(c, prop, value))
            m.record(f"{prop} {label} after", facts(c))
    for prop in ("begin_x", "begin_y", "end_x", "end_y"):
        m.attempt(f"del {prop}", lambda: delattr(c, prop))
    m.attempt("set Emu", lambda: setattr(c, "begin_x", m.imp("util").Emu(1234)))
    m.record("after Emu", facts(c)[:5])
    prs.save(f"{out}/set-points.pptx")


@scenario
def scn_connector_from_corpus(m, out):
    prs = m.root.Presentation(m.fixture(PRS))
    shapes_of = [s for slide in prs.slides for s in slide.shapes]
    for i, shape in enumerate(shapes_of):
        m.record(
            f"shape {i}",
            [
                type(shape),
                shape.shape_id,
                shape.name,
                shape.left,
                shape.top,
                shape.width,
                shape.height,
            ],
        )
        if type(shape).__name__ == "Connector":
            m.record(f"connector {i}", facts(shape))
            m.record(
                f"connector {i} line", [type(shape.line), shape.line is shape.line]
            )
            shape.begin_x = shape.begin_x + 914400
            shape.end_y = shape.end_y + 914400
            m.record(f"connector {i} moved", facts(shape))
    prs.save(f"{out}/corpus-moved.pptx")


@scenario
def scn_connect_to_shape_sites(m, out):
    MSO_CONNECTOR = m.imp("enum.shapes").MSO_CONNECTOR
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    prs = m.root.Presentation(m.fixture(PRS))
    slide = prs.slides[1]
    picture = slide.shapes[0]
    connector = slide.shapes[1]
    m.record("picture", [type(picture), picture.left, picture.top, picture.width])
    connector.begin_connect(picture, 3)
    m.record("begin_connect picture 3", facts(connector))
    connector.end_connect(picture, 1)
    m.record("end_connect picture 1", facts(connector))
    m.record(
        "connections",
        [
            [
                (e.tag, e.get("id"), e.get("idx"))
                for e in connector.element.xpath("//a:stCxn | //a:endCxn")
            ]
        ],
    )
    prs2, slide2 = blank(m)
    shapes = slide2.shapes
    boxes = {
        "odd": shapes.add_shape(MSO_SHAPE.RECTANGLE, 1001, 2003, 3005, 4007),
        "even": shapes.add_shape(MSO_SHAPE.OVAL, 1000, 2000, 3000, 4000),
        "textbox": shapes.add_textbox(5, 7, 9, 11),
        "negative": shapes.add_shape(MSO_SHAPE.RECTANGLE, -500, -700, 1100, 1300),
        "zero": shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 0, 0),
        "big": shapes.add_shape(
            MSO_SHAPE.RECTANGLE, 10**9, 10**9, 10**9 + 1, 10**9 + 3
        ),
    }
    for bname, box in boxes.items():
        for idx in range(4):
            for which in ("begin", "end"):
                c = shapes.add_connector(MSO_CONNECTOR.STRAIGHT, 17, 19, 23, 29)
                label = f"{bname} {which} {idx}"
                m.attempt(label, getattr(c, f"{which}_connect"), box, idx)
                m.record(
                    f"{label} state",
                    [
                        *facts(c),
                        [
                            (e.tag, e.get("id"), e.get("idx"))
                            for e in c.element.xpath("//a:stCxn | //a:endCxn")
                        ],
                    ],
                )
    c = shapes.add_connector(MSO_CONNECTOR.ELBOW, 17, 19, 23, 29)
    box = boxes["odd"]
    c.begin_connect(box, 0)
    c.begin_connect(boxes["even"], 2)
    c.end_connect(box, 3)
    c.end_connect(boxes["textbox"], 1)
    m.record(
        "reconnect",
        [
            facts(c),
            [
                (e.tag, e.get("id"), e.get("idx"))
                for e in c.element.xpath("//a:stCxn | //a:endCxn")
            ],
        ],
    )
    for which in ("begin", "end"):
        fn = getattr(c, f"{which}_connect")
        for label, idx in {
            "four": 4,
            "minus one": -1,
            "float whole": 1.0,
            "float frac": 1.5,
            "true": True,
            "false": False,
            "str": "1",
            "none": None,
            "list": [1],
            "huge": 10**30,
            "nan": float("nan"),
        }.items():
            m.attempt(f"{which} idx {label}", fn, box, idx)
            m.record(
                f"{which} idx {label} state",
                [
                    facts(c)[:5],
                    [
                        (e.tag, e.get("id"), e.get("idx"))
                        for e in c.element.xpath("//a:stCxn | //a:endCxn")
                    ],
                ],
            )
        for label, shape in {
            "none": None,
            "object": object(),
            "int": 5,
            "connector": c,
            "group": shapes.add_group_shape(),
        }.items():
            m.attempt(f"{which} shape {label}", fn, shape, 0)
            m.record(
                f"{which} shape {label} state",
                [
                    facts(c)[:5],
                    [
                        (e.tag, e.get("id"), e.get("idx"))
                        for e in c.element.xpath("//a:stCxn | //a:endCxn")
                    ],
                ],
            )
        m.attempt(f"{which} no args", fn)
        m.attempt(f"{which} one arg", fn, box)
        m.attempt(f"{which} three args", fn, box, 1, 2)
        m.attempt(f"{which} keywords", fn, shape=box, cxn_pt_idx=2)
        m.attempt(f"{which} typo", fn, shape=box, cxn_idx=2)
    huge = shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 10**400, 5)
    m.attempt("huge width connect", c.begin_connect, huge, 0)
    m.record(
        "huge width state",
        [
            facts(c)[:5],
            [
                (e.tag, e.get("id"), e.get("idx"))
                for e in c.element.xpath("//a:stCxn | //a:endCxn")
            ],
        ],
    )
    prs2.save(f"{out}/connected.pptx")
    back = m.root.Presentation(f"{out}/connected.pptx")
    m.record(
        "reopened",
        [
            [
                (e.tag, e.get("id"), e.get("idx"))
                for e in s.element.xpath("//a:stCxn | //a:endCxn")
            ]
            for s in back.slides[0].shapes
            if type(s).__name__ == "Connector"
        ],
    )


@scenario
def scn_connector_line_format(m, out):
    MSO_CONNECTOR = m.imp("enum.shapes").MSO_CONNECTOR
    prs, slide = blank(m)
    c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, 10, 20, 300, 400)
    line = c.line
    m.record(
        "line", [type(line), line is c.line, c.ln, c.element.xpath("./p:spPr/a:ln")]
    )
    ln = c.get_or_add_ln()
    m.record("get_or_add_ln", [ln.tag, ln is c.ln, c.get_or_add_ln() is ln])
    line.width = 12700
    line.color.rgb = m.imp("dml.color").RGBColor(1, 2, 3)
    line.dash_style = m.imp("enum.dml").MSO_LINE.DASH
    m.record("styled", [line.width, line.dash_style, str(c.element.xml)])
    c2 = slide.shapes.add_connector(MSO_CONNECTOR.ELBOW, 10, 20, 300, 400)
    m.record("ln before", c2.ln)
    m.record("fill read", [type(c2.line.fill), c2.line.fill.type, c2.ln is None])
    m.record("xml after read", str(c2.element.xml))
    m.attempt("get_or_add_ln args", lambda: c2.get_or_add_ln(1))
    m.attempt("ln set", lambda: setattr(c2, "ln", 1))
    m.attempt("line set", lambda: setattr(c2, "line", 1))
    m.attempt("line del", lambda: delattr(c2, "line"))
    m.record("dict line", [("line" in vars(c2)), ("line" in vars(c))])
    prs.save(f"{out}/connector-line.pptx")


@scenario
def scn_connector_in_group(m, out):
    MSO_CONNECTOR = m.imp("enum.shapes").MSO_CONNECTOR
    prs, slide = blank(m)
    group = slide.shapes.add_group_shape()
    inner = group.shapes
    first = inner.add_connector(MSO_CONNECTOR.STRAIGHT, 100, 200, 300, 400)
    m.record("first", [type(first), *facts(first)])
    m.record("group extents", [group.left, group.top, group.width, group.height])
    second = inner.add_connector(MSO_CONNECTOR.CURVE, 500, 50, 20, 900)
    m.record("second", facts(second))
    m.record("group extents 2", [group.left, group.top, group.width, group.height])
    m.record("ids", [s.shape_id for s in slide.shapes] + [s.shape_id for s in inner])
    m.record("group xml", str(group.element.xml))
    third = slide.shapes.add_connector(MSO_CONNECTOR.ELBOW, 7, 8, 9, 10)
    m.record("third", [third.shape_id, third.name])
    prs.save(f"{out}/connector-group.pptx")
    back = m.root.Presentation(f"{out}/connector-group.pptx")
    m.record(
        "reopened",
        [
            [type(s) for s in back.slides[0].shapes],
            [type(s) for s in back.slides[0].shapes[0].shapes],
        ],
    )


@scenario
def scn_connector_construction(m, out):
    connector_mod = m.imp("shapes.connector")
    Connector = connector_mod.Connector
    base = m.imp("shapes.base")
    m.record(
        "class",
        [
            Connector.__mro__,
            Connector.__module__.split(".", 1)[1],
            Connector.__qualname__,
            Connector.__hash__,
            Connector.__eq__ is base.BaseShape.__eq__,
            Connector.__init__ is base.BaseShape.__init__,
        ],
    )
    m.attempt("no args", Connector)
    m.attempt("one arg", Connector, 1)
    m.attempt("three args", Connector, 1, 2, 3)
    m.attempt("keywords", lambda: Connector(shape_elm="e", parent="p")._element)
    m.attempt("typo", Connector, shape_elm=1, parnt=2)
    m.attempt("positional", lambda: Connector("e", "p")._parent)
    c = Connector("e", "p")
    for name in ("begin_x", "begin_y", "end_x", "end_y", "ln", "shape_type", "line"):
        m.attempt(f"read {name}", lambda: getattr(c, name))
    for name in ("begin_connect", "end_connect"):
        m.attempt(f"call {name}", lambda: getattr(c, name)(c, 0))
    m.attempt("get_or_add_ln", lambda: c.get_or_add_ln())
    m.record(
        "descriptors",
        [
            type(Connector.__dict__.get("begin_x")),
            type(Connector.__dict__.get("end_y")),
            type(Connector.__dict__.get("shape_type")),
            type(Connector.__dict__.get("ln")),
            type(Connector.__dict__.get("line")),
            Connector.begin_x.fset is not None,
            Connector.shape_type.fset is None,
            Connector.ln.fset is None,
        ],
    )
    m.record(
        "inspect",
        [
            str(__import__("inspect").signature(Connector.begin_connect)),
            str(__import__("inspect").signature(Connector.end_connect)),
            str(__import__("inspect").signature(Connector.get_or_add_ln)),
        ],
    )
