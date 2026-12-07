"""`pptx.shapes.autoshape`: `Shape`, `Adjustment`, `AdjustmentCollection` and `AutoShapeType`,
and `pptx.spec`."""

# ruff: noqa: BLE001, PLR0124, UP031
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

import copy

from tests.oracle.harness import scenario

PRS = "shp-autoshape-adjustments.pptx"


def shape_facts(shape):
    return [
        type(shape),
        shape.name,
        shape.shape_id,
        shape.shape_type,
        shape.has_text_frame,
        shape.auto_shape_type,
        shape.left,
        shape.top,
        shape.width,
        shape.height,
        len(shape.adjustments),
        [shape.adjustments[i] for i in range(len(shape.adjustments))],
    ]


@scenario
def scn_add_every_autoshape_type(m, out):
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    autoshape = m.imp("shapes.autoshape")
    spec = m.imp("spec")
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    members = list(MSO_SHAPE)
    m.record("count", [len(members), len(spec.autoshape_types)])
    for i, member in enumerate(members):
        label = f"{member.name}"
        try:
            shape = slide.shapes.add_shape(member, 10 + i, 20 + i, 300, 400)
        except Exception as exc:
            m.record(f"{label} failed", [type(exc), str(exc)])
            continue
        m.record(f"{label} added", shape_facts(shape))
        m.record(f"{label} xml", str(shape.element.xml))
        kind = autoshape.AutoShapeType(member)
        m.record(
            f"{label} type",
            [
                kind.autoshape_type_id,
                kind.prst,
                kind.basename,
                kind.default_adjustment_values(member),
            ],
        )
    prs.save(f"{out}/every-autoshape.pptx")


@scenario
def scn_adjustments_rw(m, out):
    prs = m.root.Presentation(m.fixture(PRS))
    shape = prs.slides[0].shapes[0]
    adjustments = shape.adjustments
    m.record(
        "class", [type(adjustments), shape.adjustments is adjustments, len(adjustments)]
    )
    m.record("read", [adjustments[0], adjustments[-1], type(adjustments[0])])
    adjustments[0] = 0.15
    m.record("after set", [adjustments[0], str(shape.element.xml)])
    for value in (0, 1, -0.5, 2, 1e-7, 0.123456789, 1 / 3, True, 7, -7, 10**20):
        m.attempt(f"set {value!r}", adjustments.__setitem__, 0, value)
        m.record(
            f"set {value!r} read",
            [adjustments[0], [g.get("fmla") for g in shape.element.xpath(".//a:gd")]],
        )
    for value in (
        "0.5",
        None,
        [0.5],
        float("nan"),
        float("inf"),
        -float("inf"),
        1j,
        b"1",
        object(),
    ):
        m.attempt(f"bad {str(value)[:12]!r}", adjustments.__setitem__, 0, value)
        m.record(
            f"bad {str(value)[:12]!r} after",
            [adjustments[0], [g.get("fmla") for g in shape.element.xpath(".//a:gd")]],
        )
    for idx in (1, 2, -2, 10**6, "a", None, 0.5, slice(0, 1)):
        m.attempt(f"get {idx!r}", adjustments.__getitem__, idx)
        m.attempt(f"set {idx!r}", adjustments.__setitem__, idx, 0.3)
    m.record("len", len(adjustments))
    m.attempt("iterate", lambda: [a for a in adjustments])
    m.attempt("bool", bool, adjustments)
    m.attempt("hash", lambda: isinstance(hash(adjustments), int))
    m.attempt("repr", lambda: repr(adjustments).split(" at ")[0])
    m.record(
        "private",
        [
            type(adjustments._adjustments),
            len(adjustments._adjustments),
            type(adjustments._adjustments_),
        ],
    )
    prs.save(f"{out}/adjustments.pptx")


@scenario
def scn_adjustments_of_every_shape_kind(m, out):
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    for member in (
        MSO_SHAPE.RECTANGLE,
        MSO_SHAPE.ROUNDED_RECTANGLE,
        MSO_SHAPE.CHEVRON,
        MSO_SHAPE.LEFT_CIRCULAR_ARROW,
        MSO_SHAPE.LINE_CALLOUT_1_ACCENT_BAR,
        MSO_SHAPE.WAVE,
    ):
        shape = slide.shapes.add_shape(member, 0, 0, 1000, 1000)
        adjustments = shape.adjustments
        m.record(
            f"{member.name} initial",
            [len(adjustments), [adjustments[i] for i in range(len(adjustments))]],
        )
        for i in range(len(adjustments)):
            adjustments[i] = (i + 1) / 7
        m.record(
            f"{member.name} set",
            [
                [adjustments[i] for i in range(len(adjustments))],
                [
                    (g.get("name"), g.get("fmla"))
                    for g in shape.element.xpath(".//a:gd")
                ],
            ],
        )
    textbox = slide.shapes.add_textbox(0, 0, 10, 10)
    m.record("textbox", [len(textbox.adjustments)])
    m.attempt("textbox set", textbox.adjustments.__setitem__, 0, 0.5)
    m.attempt("textbox get", textbox.adjustments.__getitem__, 0)
    ph = prs.slides.add_slide(prs.slide_layouts[0])
    m.record("title ph adjustments", [len(ph.shapes[0].adjustments)])
    prs.save(f"{out}/adjustment-kinds.pptx")


@scenario
def scn_adjustment_values_from_xml(m, out):
    prs = m.root.Presentation(m.fixture(PRS))
    shape = prs.slides[0].shapes[0]
    shape.adjustments[0] = 0.5
    av = shape.element.xpath(".//a:avLst")[0]
    gd = shape.element.xpath(".//a:gd")[0]
    for fmla in (
        "val 12345",
        "val -5",
        "val 0",
        "val  7",
        "val+8",
        "xxxx9",
        "val 1_0",
        "val ",
        "val",
        "val abc",
        "val 1.5",
        "val 99999999999999999999999",
    ):
        gd.set("fmla", fmla)
        m.attempt(f"fmla {fmla!r}", lambda: shape.adjustments[0])
        m.attempt(f"fmla {fmla!r} len", lambda: len(shape.adjustments))
    gd.set("name", "other")
    gd.set("fmla", "val 5")
    m.record("unknown name", [shape.adjustments[0]])
    gd.set("fmla", "bogus")
    m.attempt("unknown name bad fmla", lambda: shape.adjustments[0])
    gd.set("name", "adj")
    twin = copy.deepcopy(gd)
    twin.set("fmla", "val 40000")
    av.append(twin)
    gd.set("fmla", "val 6")
    m.attempt("duplicate names", lambda: shape.adjustments[0])
    del gd.attrib["fmla"]
    m.attempt("missing fmla", lambda: shape.adjustments[0])


@scenario
def scn_adjustment_objects(m, out):
    autoshape = m.imp("shapes.autoshape")
    Adjustment = autoshape.Adjustment
    adj = Adjustment("adj1", 50000)
    m.record("fresh", [adj.name, adj.def_val, adj.actual, adj.effective_value, adj.val])
    adj.effective_value = 0.25
    m.record("set", [adj.actual, adj.effective_value, adj.val, type(adj.actual)])
    for value in (0, 1, 2.5, -1, True, 10**5, 1e-9, 0.00001, 123456.789):
        adj.effective_value = value
        m.record(f"value {value!r}", [adj.actual, adj.effective_value])
    for value in ("1", None, [1], float("nan"), float("inf")):
        m.attempt(f"bad {value!r}", setattr, adj, "effective_value", value)
        m.record(f"after bad {value!r}", [adj.actual])
    other = Adjustment("a", 7, 9)
    m.record("with actual", [other.actual, other.effective_value, other.val])
    other.actual = None
    other.def_val = -20833
    m.record("reset", [other.effective_value, other.val])
    other.def_val = "oops"
    m.attempt("string def_val", getattr, other, "effective_value")
    m.attempt("val string", getattr, other, "val")
    m.attempt("Adjustment()", Adjustment)
    m.attempt("Adjustment(1)", Adjustment, 1)
    m.attempt("Adjustment(1,2,3,4)", Adjustment, 1, 2, 3, 4)
    m.attempt("Adjustment kw", lambda: Adjustment(name="n", def_val=3, actual=4).val)
    m.attempt(
        "static",
        lambda: [
            Adjustment._denormalize(0.5),
            Adjustment._normalize(50000),
            Adjustment._denormalize(1e300 if False else 3),
        ],
    )
    m.attempt("static bad", Adjustment._denormalize, "x")
    m.attempt("normalize none", Adjustment._normalize, None)
    m.attempt("set val", setattr, adj, "val", 3)
    adj.extra = 1
    m.record("extra attribute", adj.extra)
    m.attempt("hash", lambda: isinstance(hash(adj), int))
    m.record("eq", [adj == adj, adj == Adjustment("x", 1)])


@scenario
def scn_adjustment_collection_construction(m, out):
    autoshape = m.imp("shapes.autoshape")
    prs = m.root.Presentation(m.fixture(PRS))
    shape = prs.slides[0].shapes[0]
    prstGeom = shape.element.xpath(".//a:prstGeom")[0]
    coll = autoshape.AdjustmentCollection(prstGeom)
    m.record("direct", [len(coll), coll[0]])
    empty = autoshape.AdjustmentCollection(None)
    m.record("none", [len(empty)])
    m.attempt("none set", empty.__setitem__, 0, 0.1)
    m.attempt("none get", empty.__getitem__, 0)
    m.attempt("no args", autoshape.AdjustmentCollection)
    m.attempt("two args", autoshape.AdjustmentCollection, prstGeom, prstGeom)
    m.attempt("kw", lambda: len(autoshape.AdjustmentCollection(prstGeom=prstGeom)))
    m.attempt("bad geom", autoshape.AdjustmentCollection, 5)
    m.attempt("bad geom str", autoshape.AdjustmentCollection, "x")
    m.attempt("rewrite on none geometry", lambda: empty._rewrite_guides())
    prstGeom.set("prst", "notAShape")
    m.attempt("unknown prst", autoshape.AdjustmentCollection, prstGeom)
    del prstGeom.attrib["prst"]
    m.attempt("missing prst", autoshape.AdjustmentCollection, prstGeom)
    fresh = m.root.Presentation(m.fixture(PRS)).slides[0].shapes[0]
    held = fresh.adjustments
    held._adjustments_[0].actual = (12345,)
    m.attempt(
        "tuple actual rewrite",
        lambda: [
            held._rewrite_guides(),
            [str(gd.get("fmla")) for gd in fresh.element.xpath(".//a:gd")],
        ],
    )


@scenario
def scn_autoshape_type(m, out):
    autoshape = m.imp("shapes.autoshape")
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    spec = m.imp("spec")
    AutoShapeType = autoshape.AutoShapeType
    a = AutoShapeType(MSO_SHAPE.ROUNDED_RECTANGLE)
    b = AutoShapeType(MSO_SHAPE.ROUNDED_RECTANGLE)
    m.record("cached", [a is b, a.autoshape_type_id, a.prst, a.basename, type(a)])
    no = AutoShapeType(MSO_SHAPE.NO_SYMBOL)
    m.record(
        "escaped",
        [no.basename, no.prst, spec.autoshape_types[MSO_SHAPE.NO_SYMBOL]["basename"]],
    )
    m.record(
        "by value",
        [AutoShapeType(1) is AutoShapeType(MSO_SHAPE.RECTANGLE), AutoShapeType(1).prst],
    )
    m.record(
        "instances", [len(AutoShapeType._instances), type(AutoShapeType._instances)]
    )
    m.record(
        "defaults",
        [
            AutoShapeType.default_adjustment_values(MSO_SHAPE.CHEVRON),
            AutoShapeType.default_adjustment_values(MSO_SHAPE.RECTANGLE),
            AutoShapeType.default_adjustment_values(1),
        ],
    )
    m.attempt("defaults bad", AutoShapeType.default_adjustment_values, 99999)
    m.attempt("defaults none", AutoShapeType.default_adjustment_values, None)
    m.attempt("defaults unhashable", AutoShapeType.default_adjustment_values, [])
    m.record(
        "id_from_prst",
        [
            AutoShapeType.id_from_prst("rect"),
            AutoShapeType.id_from_prst("roundRect"),
            AutoShapeType.id_from_prst("noSmoking"),
        ],
    )
    m.attempt("id_from_prst bad", AutoShapeType.id_from_prst, "badPrst")
    m.attempt("id_from_prst none", AutoShapeType.id_from_prst, None)
    m.attempt("id_from_prst int", AutoShapeType.id_from_prst, 5)
    # Rejected IDs are intentionally not retained by the bounded candidate cache.
    m.attempt("bad id", AutoShapeType, 9999)
    m.attempt("bad id again", AutoShapeType, 9999)
    m.attempt("bad id none", AutoShapeType, None)
    m.attempt("bad id str", AutoShapeType, "x")
    m.attempt("unhashable id", AutoShapeType, [])
    m.attempt("tuple id", AutoShapeType, (3, 4))
    m.attempt("empty tuple id", AutoShapeType, ())
    prs = m.root.Presentation()
    blank = prs.slides.add_slide(prs.slide_layouts[6]).shapes
    m.attempt("add_shape tuple id", blank.add_shape, (3, 4), 0, 0, 1, 1)
    m.record("shapes after tuple id", [len(blank)])
    m.attempt("no args", AutoShapeType)
    m.attempt("two args", AutoShapeType, 1, 2)
    m.attempt("kw", lambda: AutoShapeType(autoshape_type_id=MSO_SHAPE.OVAL).prst)
    m.attempt("bad kw", lambda: AutoShapeType(autoshape=MSO_SHAPE.OVAL))
    m.attempt("set prst", setattr, a, "prst", "x")
    m.attempt("set basename", setattr, a, "basename", "x")
    m.attempt("set id", setattr, a, "autoshape_type_id", 1)
    m.record("every id", [[AutoShapeType(i).prst for i in list(MSO_SHAPE)[:10]]])
    c = AutoShapeType.__new__(AutoShapeType, MSO_SHAPE.OVAL)
    m.record("new directly", [c is AutoShapeType(MSO_SHAPE.OVAL)])
    m.attempt("repr", lambda: repr(a).split(" at ")[0])


@scenario
def scn_spec_module(m, out):
    spec = m.imp("spec")
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    m.record(
        "constants",
        [
            spec.GRAPHIC_DATA_URI_CHART,
            spec.GRAPHIC_DATA_URI_OLEOBJ,
            spec.GRAPHIC_DATA_URI_TABLE,
        ],
    )
    m.record("annotations", [spec.AdjustmentValue, type(spec.ShapeSpec).__name__])
    m.record("table", [len(spec.autoshape_types), type(spec.autoshape_types)])
    m.record("keys", [[k.name for k in spec.autoshape_types]])
    m.record(
        "avLst of all",
        [
            [
                (
                    k.name,
                    spec.autoshape_types[k]["basename"],
                    spec.autoshape_types[k]["avLst"],
                )
                for k in spec.autoshape_types
            ]
        ],
    )
    m.record(
        "members without a spec",
        [[k.name for k in MSO_SHAPE if k not in spec.autoshape_types]],
    )
    m.record("shape spec keys", [sorted(spec.ShapeSpec.__annotations__)])


@scenario
def scn_shape_types_and_text_frame(m, out):
    autoshape = m.imp("shapes.autoshape")
    oxml = m.imp("oxml")
    nsd = m.imp("oxml.ns").nsdecls
    prs = m.root.Presentation(m.fixture("shp-common-props.pptx"))
    slide = prs.slides[0]
    first = slide.shapes[0]
    textbox = slide.shapes[5]
    m.record(
        "autoshape", [first.shape_type, first.has_text_frame, first.auto_shape_type]
    )
    m.record("textbox", [textbox.shape_type, textbox.has_text_frame])
    m.attempt("textbox auto_shape_type", getattr, textbox, "auto_shape_type")
    xml = (
        '<p:sp %s><p:nvSpPr><p:cNvPr id="9" name="X"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr>%%s</p:spPr></p:sp>'
        % nsd("a", "p")
    )
    cases = {
        "no geometry": "",
        "custom geometry": "<a:custGeom><a:pathLst/></a:custGeom>",
        "preset": '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>',
        "bad preset": '<a:prstGeom prst="nope"><a:avLst/></a:prstGeom>',
        "both": '<a:custGeom><a:pathLst/></a:custGeom><a:prstGeom prst="rect"/>',
    }
    for label, body in cases.items():
        sp = oxml.parse_xml(xml % body)
        shape = autoshape.Shape(sp, slide.shapes)
        m.attempt(f"{label} shape_type", getattr, shape, "shape_type")
        m.attempt(f"{label} auto_shape_type", getattr, shape, "auto_shape_type")
        m.attempt(f"{label} adjustments", lambda s=shape: len(s.adjustments))
        m.record(f"{label} has_text_frame", shape.has_text_frame)
        m.record(f"{label} sp", shape._sp is sp)
    ph_xml = (
        xml.replace("<p:nvPr/>", '<p:nvPr><p:ph type="title"/></p:nvPr>')
        % '<a:prstGeom prst="rect"/>'
    )
    shape = autoshape.Shape(oxml.parse_xml(ph_xml), slide.shapes)
    m.attempt("placeholder shape_type", getattr, shape, "shape_type")
    tx_xml = (
        xml.replace("<p:cNvSpPr/>", '<p:cNvSpPr txBox="1"/>')
        % '<a:prstGeom prst="rect"/>'
    )
    shape = autoshape.Shape(oxml.parse_xml(tx_xml), slide.shapes)
    m.attempt("txBox shape_type", getattr, shape, "shape_type")
    m.attempt("txBox auto_shape_type", getattr, shape, "auto_shape_type")
    m.attempt(
        "Shape(None,None).shape_type", lambda: autoshape.Shape(None, None).shape_type
    )
    m.attempt(
        "Shape(None,None).auto_shape_type",
        lambda: autoshape.Shape(None, None).auto_shape_type,
    )
    m.attempt(
        "Shape(None,None).adjustments", lambda: autoshape.Shape(None, None).adjustments
    )
    m.attempt("lazy adjustments cached", lambda: first.adjustments is first.adjustments)
    m.attempt("set adjustments", setattr, first, "adjustments", 1)
    m.attempt("set auto_shape_type", setattr, first, "auto_shape_type", 1)
