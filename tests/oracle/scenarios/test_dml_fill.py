"""`pptx.dml.fill`: `FillFormat` over every fill type and every transition between them, gradient
stops and angle, pattern fills, and the XML that formatting getters create."""

# ruff: noqa: B023, BLE001

import inspect

from tests.oracle.dml_kit import fresh, sp_pr, tag, xml
from tests.oracle.harness import scenario

GRAD_BODY = (
    '<a:gsLst><a:gs pos="0"><a:srgbClr val="FF0000"/></a:gs>'
    '<a:gs pos="50000"><a:schemeClr val="accent3"/></a:gs>'
    '<a:gs pos="100000"><a:srgbClr val="0000FF"/></a:gs></a:gsLst>'
)

STARTS = {
    "none": None,
    "solid": ("solidFill", '<a:srgbClr val="336699"/>', ""),
    "solid empty": ("solidFill", "", ""),
    "gradient": ("gradFill", GRAD_BODY + '<a:lin ang="5400000" scaled="0"/>', ""),
    "gradient path": (
        "gradFill",
        GRAD_BODY
        + '<a:path path="circle"><a:fillToRect l="50000" t="50000" r="50000" b="50000"/></a:path>',
        "",
    ),
    "gradient bare": ("gradFill", "", ""),
    "pattern": (
        "pattFill",
        '<a:fgClr><a:srgbClr val="FF0000"/></a:fgClr><a:bgClr><a:srgbClr val="00FF00"/></a:bgClr>',
        'prst="wave"',
    ),
    "pattern bare": ("pattFill", "", ""),
    "nofill": ("noFill", "", ""),
    "picture": ("blipFill", "<a:blip/><a:stretch><a:fillRect/></a:stretch>", ""),
    "group": ("grpFill", "", ""),
}

ACTIONS = ("solid", "gradient", "patterned", "background")

UNKNOWN = '<x:unknown xmlns:x="urn:rusty:test" k="1"/>'
TAIL = (
    '<a:ln w="9525"><a:solidFill><a:srgbClr val="000000"/></a:solidFill></a:ln>'
    "<a:effectLst/>"
    '<a:extLst><a:ext uri="{FFFFFFFF-0000-0000-0000-000000000000}"/></a:extLst>'
)


def shape_with(m, start):
    prs, slide, shape = fresh(m)
    pr = sp_pr(shape)
    if start is not None:
        name, body, attrs = start
        pr.append(tag(m, name, body, attrs))
    for xml_text in (UNKNOWN, TAIL):
        for piece in (
            m.imp("oxml").parse_xml(
                f"<a:holder {m.imp('oxml.ns').nsdecls('a', 'p')}>{xml_text}</a:holder>"
            ),
        ):
            for child in list(piece):
                pr.append(child)
    return prs, slide, shape


@scenario
def scn_fill_transitions_all_pairs(m, out):
    for start_label, start in STARTS.items():
        prs, _slide, shape = shape_with(m, start)
        m.record(f"{start_label} initial", [shape.fill.type, xml(sp_pr(shape))])
        for action in ACTIONS:
            prs, _slide, shape = shape_with(m, start)
            fill = shape.fill
            m.attempt(f"{start_label} -> {action}", getattr(fill, action))
            m.record(
                f"{start_label} -> {action} state",
                [fill.type, type(fill._fill).__name__, xml(sp_pr(shape))],
            )
            m.attempt(
                f"{start_label} -> {action} fore",
                lambda f=fill: type(f.fore_color).__name__,
            )
            m.attempt(
                f"{start_label} -> {action} back",
                lambda f=fill: type(f.back_color).__name__,
            )
            m.record(f"{start_label} -> {action} after reads", xml(sp_pr(shape)))
            for second in ACTIONS:
                m.attempt(
                    f"{start_label} -> {action} -> {second}", getattr(fill, second)
                )
                m.record(
                    f"{start_label} -> {action} -> {second} state",
                    [fill.type, xml(sp_pr(shape))],
                )
            prs.save(f"{out}/transition-{start_label}-{action}.pptx".replace(" ", "-"))
    prs, _slide, shape = shape_with(m, STARTS["solid"])
    fill = shape.fill
    m.record("repeat", [fill is shape.fill])
    fill.solid()
    first = fill.fore_color
    fill.solid()
    m.record("solid twice", [fill.fore_color is first, xml(sp_pr(shape))])
    fill.background()
    fill.background()
    m.record("background twice", [fill.type, xml(sp_pr(shape))])
    for name in ACTIONS:
        m.attempt(f"{name} extra arg", getattr(fill, name), 1)
        m.attempt(f"{name} keyword", lambda n=name: getattr(fill, n)(x=1))


@scenario
def scn_gradient_stops_and_angle(m, out):
    for start_label in (
        "gradient",
        "gradient path",
        "gradient bare",
        "solid",
        "none",
        "nofill",
        "picture",
        "pattern",
    ):
        prs, _slide, shape = shape_with(m, STARTS[start_label])
        fill = shape.fill
        m.attempt(f"{start_label} angle", lambda f=fill: f.gradient_angle)
        m.attempt(f"{start_label} stops", lambda f=fill: len(f.gradient_stops))
        m.record(f"{start_label} xml", xml(sp_pr(shape)))
        for value in (
            0,
            0.0,
            45,
            90.5,
            180,
            270,
            360,
            359.9999,
            -10,
            400,
            -360,
            True,
            None,
            "x",
            "45",
            [1],
            float("nan"),
            float("inf"),
            10**20,
        ):
            m.attempt(
                f"{start_label} set angle {value!r}"[:60],
                setattr,
                fill,
                "gradient_angle",
                value,
            )
            m.attempt(
                f"{start_label} angle after {value!r}"[:60],
                lambda f=fill: f.gradient_angle,
            )
            m.record(f"{start_label} xml after {value!r}"[:60], xml(sp_pr(shape)))
    prs, _slide, shape = fresh(m)
    fill = shape.fill
    fill.gradient()
    m.record("default", [fill.type, xml(sp_pr(shape))])
    m.attempt("default angle", lambda: fill.gradient_angle)
    fill.gradient_angle = 90
    m.record("angle 90", [fill.gradient_angle, xml(sp_pr(shape))])
    stops = fill.gradient_stops
    m.record(
        "stops",
        [
            type(stops).__name__,
            [c.__name__ for c in type(stops).__bases__],
            [c.__name__ for c in type(stops).__mro__],
            type(stops).__len__(self=stops),
            len(stops),
            stops is fill.gradient_stops,
            fill.gradient_stops is fill._fill.gradient_stops,
        ],
    )
    m.attempt("stops hash", lambda: isinstance(hash(stops), int))
    m.attempt(
        "stops signature", lambda: list(inspect.signature(type(stops)).parameters)
    )
    m.attempt(
        "stops init signature",
        lambda: list(inspect.signature(type(stops).__init__).parameters),
    )
    m.attempt(
        "stop signature", lambda: list(inspect.signature(type(stops[0])).parameters)
    )
    for idx in (
        0,
        1,
        -1,
        -2,
        2,
        -3,
        100,
        True,
        False,
        slice(0, 1),
        slice(None),
        slice(None, None, -1),
        "a",
        None,
        1.0,
        1.5,
    ):
        m.attempt(f"index {idx!r}", lambda i=idx: type(stops[i]).__name__)
        m.attempt(f"position {idx!r}", lambda i=idx: stops[i].position)
    m.attempt("iterate", lambda: [s.position for s in stops])
    m.attempt("reversed", lambda: [s.position for s in reversed(stops)])
    m.attempt("contains", lambda: [stops[0] in stops, 1 in stops])
    m.attempt("index method", lambda: stops.index(stops[1]))
    m.attempt("count", lambda: stops.count(stops[0]))
    m.attempt("bool", lambda: bool(stops))
    m.attempt("len call", lambda: len(stops))
    first = stops[0]
    m.record(
        "stop identity",
        [
            stops[0] is stops[0],
            stops[0] == stops[0],
            stops[0] != stops[1],
            stops[0] == 1,
            first.color is first.color,
            first.color.theme_color,
            type(first).__name__,
            [c.__name__ for c in type(first).__mro__][:2],
            first.element is first._element is first._gs,
        ],
    )
    m.attempt("stop hash", lambda: isinstance(hash(first), int))
    m.record("stop repr", repr(first).split(" at ")[0])
    for value in (
        0,
        0.25,
        1,
        1.0,
        0.5,
        "0.75",
        True,
        -0.5,
        1.5,
        None,
        "x",
        [],
        float("nan"),
        float("inf"),
        10**30,
        b"1",
        (1,),
    ):
        m.attempt(f"position set {value!r}"[:60], setattr, first, "position", value)
        m.attempt(f"position get {value!r}"[:60], lambda: first.position)
        m.record(f"position xml {value!r}"[:60], xml(sp_pr(shape)))
    first.color.rgb = m.imp("dml.color").RGBColor(1, 2, 3)
    m.record("stop colour", [first.color.type, first.color.rgb, xml(sp_pr(shape))])
    prs2, _slide, shape2 = shape_with(m, STARTS["gradient"])
    fill2 = shape2.fill
    stops2 = fill2.gradient_stops
    m.record(
        "three stops",
        [len(stops2), [s.position for s in stops2], [s.color.type for s in stops2]],
    )
    m.record("angle of 90deg", fill2.gradient_angle)
    fill2.gradient()
    m.record(
        "regradient",
        [fill2.gradient_stops is stops2, len(fill2.gradient_stops), xml(sp_pr(shape2))],
    )
    prs.save(f"{out}/gradient.pptx")
    prs2.save(f"{out}/gradient-three.pptx")
    for label in ("fore_color", "back_color"):
        _prs3, _slide, shape3 = fresh(m)
        shape3.fill.gradient()
        m.attempt(f"gradient {label}", lambda l=label: getattr(shape3.fill, l))
    prs4, _slide, shape4 = fresh(m)
    shape4.fill.gradient()
    shape4.fill.gradient_stops[0].color.theme_color = m.imp(
        "enum.dml"
    ).MSO_THEME_COLOR.ACCENT_4
    shape4.fill.gradient_stops[1].color.brightness = -0.5
    m.record("stop colours xml", xml(sp_pr(shape4)))
    prs4.save(f"{out}/gradient-colours.pptx")


@scenario
def scn_pattern_colors(m, out):
    MSO_PATTERN = m.imp("enum.dml").MSO_PATTERN
    RGBColor = m.imp("dml.color").RGBColor
    prs, _slide, shape = fresh(m)
    fill = shape.fill
    m.attempt("pattern before", lambda: fill.pattern)
    m.attempt("back before", lambda: fill.back_color)
    m.attempt("set before", setattr, fill, "pattern", MSO_PATTERN.CROSS)
    fill.patterned()
    m.record("patterned", [fill.type, fill.pattern, xml(sp_pr(shape))])
    m.record("colours", [fill.fore_color.rgb, fill.back_color.rgb, xml(sp_pr(shape))])
    m.record(
        "identity",
        [
            fill.fore_color is fill.fore_color,
            fill.back_color is fill.back_color,
            fill.fore_color is not fill.back_color,
        ],
    )
    m.record(
        "types",
        [fill.fore_color.type, fill.back_color.type, type(fill.fore_color).__name__],
    )
    for member in list(MSO_PATTERN):
        _prs_m, _slide, shape_m = fresh(m)
        shape_m.fill.patterned()
        m.attempt(f"pattern {member.name}", setattr, shape_m.fill, "pattern", member)
        m.record(
            f"pattern {member.name} state", [shape_m.fill.pattern, xml(sp_pr(shape_m))]
        )
    for label, value in (
        ("None", None),
        ("str", "wave"),
        ("int", 5),
        ("float", 1.5),
        ("object", object()),
        ("tuple", (1,)),
    ):
        fill.pattern = MSO_PATTERN.DIVOT
        m.attempt(f"pattern {label}", setattr, fill, "pattern", value)
        m.record(f"pattern {label} state", [fill.pattern, xml(sp_pr(shape))])
    fill.fore_color.rgb = RGBColor(1, 2, 3)
    fill.back_color.theme_color = m.imp("enum.dml").MSO_THEME_COLOR.ACCENT_2
    fill.back_color.brightness = 0.3
    m.record(
        "colours set",
        [
            fill.fore_color.rgb,
            fill.back_color.theme_color,
            fill.back_color.brightness,
            xml(sp_pr(shape)),
        ],
    )
    for label in ("solid", "gradient", "background"):
        _prs_n, _slide, shape_n = fresh(m)
        getattr(shape_n.fill, label)()
        m.attempt(f"{label} pattern", lambda: shape_n.fill.pattern)
        m.attempt(f"{label} back_color", lambda: shape_n.fill.back_color)
        m.attempt(f"{label} fore_color", lambda: type(shape_n.fill.fore_color).__name__)
        m.attempt(
            f"{label} set pattern", setattr, shape_n.fill, "pattern", MSO_PATTERN.CROSS
        )
    prs_p, _slide, shape_p = shape_with(m, STARTS["pattern"])
    fp = shape_p.fill
    m.record(
        "corpus pattern",
        [
            fp.type,
            fp.pattern,
            fp.fore_color.rgb,
            fp.back_color.rgb,
            xml(sp_pr(shape_p)),
        ],
    )
    _prs_q, _slide, shape_q = shape_with(m, STARTS["pattern bare"])
    fq = shape_q.fill
    m.record("bare pattern", [fq.type, fq.pattern, xml(sp_pr(shape_q))])
    m.record(
        "bare colours", [fq.fore_color.rgb, fq.back_color.rgb, xml(sp_pr(shape_q))]
    )
    prs.save(f"{out}/pattern.pptx")
    prs_p.save(f"{out}/pattern-corpus.pptx")
    fixture = m.root.Presentation(m.fixture("dml-fill.pptx"))
    for si, slide in enumerate(fixture.slides):
        for hi, one in enumerate(slide.shapes):
            m.attempt(
                f"fixture {si}:{hi}",
                lambda s=one: [
                    s.fill.type,
                    s.fill.pattern if s.fill.type == MSO_FILL_PATTERNED else None,
                ],
            )


MSO_FILL_PATTERNED = 2


@scenario
def scn_fill_format_construction(m, out):
    FillFormat = m.imp("dml.fill").FillFormat
    fill_mod = m.imp("dml.fill")
    m.record("signature", str(inspect.signature(FillFormat)))
    m.record("init signature", str(inspect.signature(FillFormat.__init__)))
    m.record(
        "from_fill_parent signature",
        str(inspect.signature(FillFormat.from_fill_parent)),
    )
    m.record(
        "fill classes signatures",
        [
            str(inspect.signature(getattr(fill_mod, n)))
            for n in (
                "_Fill",
                "_GradFill",
                "_PattFill",
                "_SolidFill",
                "_GradientStops",
                "_GradientStop",
            )
        ],
    )
    m.record("repr stops", repr(fill_mod._GradientStops([])).split(" at ")[0])
    m.record("mro", [c.__name__ for c in FillFormat.__mro__])
    m.attempt("no args", FillFormat)
    m.attempt("one arg", FillFormat, 1)
    m.attempt("direct", lambda: sorted(vars(FillFormat(1, 2))))
    m.attempt("from none", FillFormat.from_fill_parent)
    m.attempt("from None", FillFormat.from_fill_parent, None)
    m.attempt("from object", FillFormat.from_fill_parent, object())

    class Parent:
        def __init__(self, fill):
            self.eg_fillProperties = fill

    m.attempt(
        "stand-in none",
        lambda: type(FillFormat.from_fill_parent(Parent(None))._fill).__name__,
    )
    m.attempt(
        "stand-in object",
        lambda: type(FillFormat.from_fill_parent(Parent(object()))._fill).__name__,
    )
    m.attempt(
        "kw",
        lambda: (
            type(
                FillFormat.from_fill_parent(eg_fillProperties_parent=Parent(None))._fill
            ).__name__
        ),
    )
    m.attempt("extra", FillFormat.from_fill_parent, Parent(None), 2)
    _Fill = fill_mod._Fill
    for label, arg in (("None", None), ("object", object()), ("int", 3)):
        m.attempt(f"_Fill {label}", lambda a=arg: type(_Fill(a)).__name__)
    m.attempt("_Fill none arg", _Fill)
    m.attempt("none fill type", lambda: _Fill(None).type)
    m.attempt("base fill type", lambda: _Fill(object()).type)
    m.attempt("base fill back", lambda: _Fill(object()).back_color)
    m.attempt("base fill fore", lambda: _Fill(object()).fore_color)
    m.attempt("base fill pattern", lambda: _Fill(object()).pattern)
    for cls in (
        "_BlipFill",
        "_GradFill",
        "_GrpFill",
        "_NoFill",
        "_NoneFill",
        "_PattFill",
        "_SolidFill",
    ):
        klass = getattr(fill_mod, cls)
        m.record(f"{cls} bases", [c.__name__ for c in klass.__mro__][:2])
    for label in ("_GradFill", "_PattFill", "_SolidFill"):
        m.attempt(f"{label} init arg count", lambda n=label: getattr(fill_mod, n)())
    m.attempt("stops init", fill_mod._GradientStops)
    m.attempt("stops init arg", lambda: len(fill_mod._GradientStops([1, 2, 3])))
    m.attempt("stops init two", fill_mod._GradientStops, 1, 2)
    m.attempt("stop init", fill_mod._GradientStop)
    m.attempt("stops item", lambda: fill_mod._GradientStops([1, 2, 3])[0])
    m.attempt("stops bad item", lambda: fill_mod._GradientStops([])[0])
    m.attempt("stop of int", lambda: fill_mod._GradientStop(3).position)
    _prs, _slide, shape = fresh(m)
    m.record("repr", repr(shape.fill).split(" at ")[0])
    m.record("lazy", [shape.fill is shape.fill, "fill" in vars(shape)])


@scenario
def scn_getter_creates_xml_trace(m, out):
    prs, slide, shape = fresh(m)
    trace = []

    def step(label, fn):
        try:
            value = fn()
            shown = (
                value
                if isinstance(value, (int, float, str, bool, type(None)))
                else getattr(value, "tag", type(value).__name__)
            )
        except Exception as exc:
            shown = f"{type(exc).__name__}: {exc}"
        trace.append(label)
        m.record(f"{label}", [shown, xml(shape.element), xml(slide.element)])

    step("fill", lambda: shape.fill)
    step("fill.type", lambda: shape.fill.type)
    step("fill.fore_color", lambda: shape.fill.fore_color)
    step("line", lambda: shape.line)
    step("line.width", lambda: shape.line.width)
    step("line.dash_style", lambda: shape.line.dash_style)
    step("ln", lambda: shape.ln)
    step("line.fill", lambda: shape.line.fill)
    step("line.fill.type", lambda: shape.line.fill.type)
    step("line.color", lambda: shape.line.color)
    step("line.color.type", lambda: shape.line.color.type)
    step("shadow", lambda: shape.shadow)
    step("shadow.inherit", lambda: shape.shadow.inherit)
    step("follow_master_background", lambda: slide.follow_master_background)
    step("background", lambda: slide.background)
    step("background.fill", lambda: slide.background.fill)
    step("background.fill.type", lambda: slide.background.fill.type)
    step("follow_master_background after", lambda: slide.follow_master_background)
    step("get_or_add_ln", lambda: shape.get_or_add_ln())
    step("fill.gradient_angle", lambda: shape.fill.gradient_angle)
    step("fill.gradient", lambda: shape.fill.gradient())
    step("fill.gradient_stops", lambda: shape.fill.gradient_stops)
    step("fill.gradient_angle after", lambda: shape.fill.gradient_angle)
    step("fill.patterned", lambda: shape.fill.patterned())
    step("fill.pattern", lambda: shape.fill.pattern)
    step("fill.back_color", lambda: shape.fill.back_color)
    step("fill.fore_color p", lambda: shape.fill.fore_color)
    step("fill.background", lambda: shape.fill.background())
    step("fill.fore_color b", lambda: shape.fill.fore_color)
    m.trace("end")
    prs.save(f"{out}/getter-trace.pptx")
    for name in ("dml-fill.pptx", "dml-line.pptx", "dml-effect.pptx"):
        deck = m.root.Presentation(m.fixture(name))
        for si, sld in enumerate(deck.slides):
            for hi, one in enumerate(sld.shapes):
                _ = one.shadow.inherit
                _ = one.line.width
                _ = one.line.dash_style
                _ = one.fill.type
            m.record(f"{name} {si} after reads", xml(sld.element))


@scenario
def scn_read_only_members(m, out):
    fill_mod = m.imp("dml.fill")
    color_mod = m.imp("dml.color")
    _prs, slide, shape = fresh(m)
    shape.fill.solid()
    shape.fill.gradient()
    fill = shape.fill
    color = fill.gradient_stops[0].color
    stop = fill.gradient_stops[0]
    line = shape.line
    shadow = shape.shadow
    targets = {
        "shape": (shape, ("fill", "line", "ln", "shadow", "get_or_add_ln")),
        "slide": (slide, ("background", "follow_master_background")),
        "background": (slide.background, ("fill",)),
        "fill": (fill, ("type", "fore_color", "back_color", "gradient_stops", "_xPr")),
        "inner fill": (
            fill._fill,
            (
                "type",
                "gradient_stops",
                "fore_color",
                "back_color",
                "pattern",
                "gradient_angle",
            ),
        ),
        "color": (color, ("type",)),
        "inner colour": (
            color._color,
            ("color_type", "theme_color", "rgb", "brightness"),
        ),
        "stop": (stop, ("color", "position")),
        "line": (line, ("color", "fill", "width", "dash_style")),
        "shadow": (shadow, ("inherit",)),
    }
    for label, (obj, names) in targets.items():
        for name in names:
            m.attempt(f"{label} set {name}", setattr, obj, name, None)
            m.attempt(f"{label} del {name}", delattr, obj, name)
    m.attempt("class fill", lambda: type(shape).fill.__class__.__name__)
    m.attempt("class line", lambda: type(shape).line.__class__.__name__)
    m.attempt("class shadow", lambda: type(shape).shadow.__class__.__name__)
    m.attempt("class background", lambda: type(slide).background.__class__.__name__)
    m.attempt(
        "class follow", lambda: type(slide).follow_master_background.__class__.__name__
    )
    m.attempt("class fill.type", lambda: type(fill).type.__class__.__name__)
    m.attempt("class color.rgb", lambda: type(color).rgb.__class__.__name__)
    m.attempt(
        "class color.brightness", lambda: type(color).brightness.__class__.__name__
    )
    m.attempt("class line.width", lambda: type(line).width.__class__.__name__)
    m.attempt("class line.color", lambda: type(line).color.__class__.__name__)
    m.attempt("class stop.color", lambda: type(stop).color.__class__.__name__)
    m.attempt("class stop.position", lambda: type(stop).position.__class__.__name__)
    m.record(
        "rgbcolor",
        [
            color_mod.RGBColor(1, 2, 3),
            fill_mod.FillFormat.__name__,
            type(shadow).__name__,
            type(line).__name__,
        ],
    )
