"""`pptx.dml.color`: `ColorFormat` over every colour choice, its brightness and its setters."""

# (the lambdas handed to `m.attempt` run inside the loop that makes them; the private
# attributes are upstream's, recorded so a stand-in object shows the same facts)

import inspect

from tests.oracle.dml_kit import fresh, solid, sp_pr, xml
from tests.oracle.harness import scenario

CHOICES = {
    "srgb": '<a:srgbClr val="FF8800"/>',
    "srgb lumMod": '<a:srgbClr val="FF8800"><a:lumMod val="75000"/></a:srgbClr>',
    "srgb lumOff": '<a:srgbClr val="FF8800"><a:lumOff val="25000"/></a:srgbClr>',
    "srgb lumMod lumOff": (
        '<a:srgbClr val="102030"><a:lumMod val="60000"/><a:lumOff val="40000"/></a:srgbClr>'
    ),
    "srgb alpha": '<a:srgbClr val="00FF00"><a:alpha val="50000"/></a:srgbClr>',
    "scheme": '<a:schemeClr val="accent2"/>',
    "scheme lumMod": '<a:schemeClr val="bg1"><a:lumMod val="50000"/></a:schemeClr>',
    "scheme lumOff": '<a:schemeClr val="tx1"><a:lumOff val="35000"/></a:schemeClr>',
    "hsl": '<a:hslClr hue="14400000" sat="100000" lum="50000"/>',
    "hsl lumMod": (
        '<a:hslClr hue="0" sat="0" lum="0"><a:lumMod val="20000"/></a:hslClr>'
    ),
    "prst": '<a:prstClr val="black"/>',
    "prst lumOff": '<a:prstClr val="white"><a:lumOff val="10000"/></a:prstClr>',
    "scrgb": '<a:scrgbClr r="100000" g="0" b="0"/>',
    "scrgb lumMod": (
        '<a:scrgbClr r="0" g="100000" b="0"><a:lumMod val="90000"/></a:scrgbClr>'
    ),
    "sys": '<a:sysClr val="windowText" lastClr="000000"/>',
    "sys lumOff": '<a:sysClr val="window" lastClr="FFFFFF"><a:lumOff val="5000"/></a:sysClr>',
    "none": "",
    "srgb bad val": '<a:srgbClr val="ZZZZZZ"/>',
    "srgb short val": '<a:srgbClr val="FF"/>',
    "lumMod bad": ('<a:srgbClr val="000000"><a:lumMod val="x"/></a:srgbClr>'),
    "lumMod no val": '<a:srgbClr val="000000"><a:lumMod/></a:srgbClr>',
}

NUMBERS = [
    -1,
    -1.0,
    -0.999,
    -0.5,
    -0.25,
    -1e-9,
    0,
    0.0,
    -0.0,
    1e-9,
    0.1,
    0.4,
    0.42,
    0.5,
    0.999,
    1,
    1.0,
    True,
    False,
    1.0000001,
    -1.0000001,
    2,
    -2,
    float("nan"),
    float("inf"),
    -float("inf"),
    10**30,
    "0.5",
    None,
    [0.5],
    1j,
    b"1",
]


class FloatLike(float):
    pass


class IntLike(int):
    pass


def fore_facts(shape):
    colour = shape.fill.fore_color
    return [colour.type, colour.brightness] if colour.type is not None else colour.type


def facts(c):
    return [
        type(c).__name__,
        type(c._color).__name__,
        c._xFill.tag if c._xFill is not None else None,
    ]


@scenario
def scn_color_each_choice_from_corpus(m, out):
    for label, choice in CHOICES.items():
        prs, _slide, shape = fresh(m)
        solid(m, shape, choice)
        colour = shape.fill.fore_color
        m.record(f"{label} facts", facts(colour))
        m.attempt(f"{label} type", lambda c=colour: c.type)
        m.attempt(f"{label} theme_color", lambda c=colour: c.theme_color)
        m.attempt(f"{label} rgb", lambda c=colour: c.rgb)
        m.attempt(f"{label} brightness", lambda c=colour: c.brightness)
        m.record(f"{label} xml", xml(sp_pr(shape)))
        prs.save(f"{out}/choice-{label.replace(' ', '-')}.pptx")
    for name in ("dml-fill.pptx", "dml-line.pptx", "dml-effect.pptx"):
        prs = m.root.Presentation(m.fixture(name))
        for si, slide in enumerate(prs.slides):
            for hi, shape in enumerate(slide.shapes):
                tag = f"{name} {si}:{hi}"
                m.attempt(
                    f"{tag} fill",
                    lambda s=shape: [s.fill.type, s.fill._fill.__class__.__name__],
                )
                m.attempt(
                    f"{tag} fore",
                    lambda s=shape: fore_facts(s),
                )
        for si, slide in enumerate(prs.slides):
            m.record(f"{name} {si} xml", xml(slide.element))


def number_label(value):
    return f"{type(value).__name__} {value!r}"[:48]


@scenario
def scn_brightness_bounds(m, out):
    starts = (
        "srgb",
        "scheme",
        "hsl",
        "prst",
        "scrgb",
        "sys",
        "none",
        "srgb lumMod lumOff",
    )
    for start in starts:
        for value in NUMBERS + [FloatLike(0.3), IntLike(1), FloatLike(-0.3)]:
            prs, _slide, shape = fresh(m)
            solid(m, shape, CHOICES[start])
            colour = shape.fill.fore_color
            label = f"{start} set {number_label(value)}"
            m.attempt(label, setattr, colour, "brightness", value)
            m.attempt(f"{label} get", lambda c=colour: c.brightness)
            m.record(f"{label} xml", xml(sp_pr(shape)))
    prs, _slide, shape = fresh(m)
    solid(m, shape, CHOICES["srgb"])
    colour = shape.fill.fore_color
    for value in (0.5, -0.5, 0.25, 0, -1, 1, 0.3):
        colour.brightness = value
        m.record(f"sequence {value}", [colour.brightness, xml(sp_pr(shape))])
    m.attempt("validate", colour._validate_brightness_value, 2)
    m.attempt("validate ok", colour._validate_brightness_value, 0.5)
    m.attempt("validate none arg", colour._validate_brightness_value)
    prs.save(f"{out}/brightness.pptx")


@scenario
def scn_color_setters_and_transitions(m, out):
    RGBColor = m.imp("dml.color").RGBColor
    THEME = m.imp("enum.dml").MSO_THEME_COLOR
    for start, choice in CHOICES.items():
        prs, _slide, shape = fresh(m)
        solid(m, shape, choice)
        colour = shape.fill.fore_color
        m.attempt(f"{start} -> rgb", setattr, colour, "rgb", RGBColor(12, 34, 56))
        m.record(f"{start} -> rgb facts", [facts(colour), xml(sp_pr(shape))])
        m.attempt(f"{start} rgb read", lambda c=colour: c.rgb)
        m.attempt(f"{start} -> theme", setattr, colour, "theme_color", THEME.ACCENT_6)
        m.record(f"{start} -> theme facts", [facts(colour), xml(sp_pr(shape))])
        m.attempt(f"{start} theme read", lambda c=colour: c.theme_color)
        m.attempt(f"{start} -> brightness", setattr, colour, "brightness", 0.2)
        m.attempt(f"{start} -> rgb again", setattr, colour, "rgb", RGBColor(255, 0, 1))
        m.record(f"{start} again xml", xml(sp_pr(shape)))
    for member in list(THEME):
        prs, _slide, shape = fresh(m)
        solid(m, shape, CHOICES["srgb lumMod"])
        colour = shape.fill.fore_color
        m.attempt(f"theme {member.name}", setattr, colour, "theme_color", member)
        m.record(f"theme {member.name} xml", xml(sp_pr(shape)))

    class Sub(RGBColor):
        def __str__(self):
            return "ABCDEF"

    for label, value in (
        ("tuple", (1, 2, 3)),
        ("str", "FF0000"),
        ("None", None),
        ("int", 0xFF0000),
        ("list", [1, 2, 3]),
        ("RGBColor", RGBColor(0, 0, 0)),
        ("RGBColor max", RGBColor(255, 255, 255)),
        ("sub", Sub(1, 2, 3)),
        ("object", object()),
    ):
        prs, _slide, shape = fresh(m)
        solid(m, shape, CHOICES["scheme lumMod"])
        colour = shape.fill.fore_color
        m.attempt(f"rgb {label}", setattr, colour, "rgb", value)
        m.record(f"rgb {label} xml", xml(sp_pr(shape)))
    for label, value in (
        ("str", "accent1"),
        ("int", 5),
        ("None", None),
        ("float", 1.5),
        ("bool", True),
        ("tuple", (1,)),
        ("object", object()),
    ):
        prs, _slide, shape = fresh(m)
        solid(m, shape, CHOICES["srgb lumMod"])
        colour = shape.fill.fore_color
        m.attempt(f"theme {label}", setattr, colour, "theme_color", value)
        m.record(f"theme {label} xml", xml(sp_pr(shape)))
    prs.save(f"{out}/setters.pptx")


class Parent:
    """A stand-in for an element holding a colour choice."""

    def __init__(self, choice):
        self.eg_colorChoice = choice


@scenario
def scn_color_format_construction(m, out):
    ColorFormat = m.imp("dml.color").ColorFormat
    _Color = m.imp("dml.color")._Color
    m.record("signature", str(inspect.signature(ColorFormat)))
    m.record("init signature", str(inspect.signature(ColorFormat.__init__)))
    m.record(
        "colour classes signatures",
        [
            str(inspect.signature(getattr(m.imp("dml.color"), n)))
            for n in (
                "_Color",
                "_HslColor",
                "_NoneColor",
                "_PrstColor",
                "_SchemeColor",
                "_ScRgbColor",
                "_SRgbColor",
                "_SysColor",
            )
        ],
    )
    m.record(
        "hash", [ColorFormat.__hash__ is not None, ColorFormat.__eq__ is object.__eq__]
    )
    m.record("bases", [c.__name__ for c in ColorFormat.__mro__])
    for name in ("_SRgbColor", "_SchemeColor", "_HslColor", "_NoneColor"):
        klass = getattr(m.imp("dml.color"), name)
        m.record(f"{name} chain", [klass.__name__, klass.__mro__[1].__name__])
    m.record("color bases", [_Color.__name__, issubclass(_Color, object)])
    m.attempt("no args", ColorFormat)
    m.attempt("one arg", ColorFormat, 1)
    m.attempt("three args", ColorFormat, 1, 2, 3)
    m.attempt(
        "keywords", lambda: type(ColorFormat(eg_colorChoice_parent=1, color=2)).__name__
    )
    m.attempt("bad keyword", lambda: ColorFormat(eg_colorChoice_parent=1, colour=2))
    m.attempt("direct", lambda: ColorFormat(1, 2)._color)
    m.attempt("from none", ColorFormat.from_colorchoice_parent)
    m.attempt("from None arg", ColorFormat.from_colorchoice_parent, None)
    m.attempt("from object", ColorFormat.from_colorchoice_parent, object())
    m.attempt(
        "from stand-in none",
        lambda: facts(ColorFormat.from_colorchoice_parent(Parent(None))),
    )
    m.attempt(
        "from stand-in object", ColorFormat.from_colorchoice_parent, Parent(object())
    )
    m.attempt("from stand-in int", ColorFormat.from_colorchoice_parent, Parent(3))
    m.attempt(
        "kw",
        lambda: facts(
            ColorFormat.from_colorchoice_parent(eg_colorChoice_parent=Parent(None))
        ),
    )
    m.attempt("extra", ColorFormat.from_colorchoice_parent, Parent(None), 1)

    class Sub(ColorFormat):
        pass

    m.attempt(
        "subclass", lambda: type(Sub.from_colorchoice_parent(Parent(None))).__name__
    )
    c = _Color(None)
    m.record("none colour", [type(c).__name__, c.color_type])
    m.attempt("none theme", lambda: c.theme_color)
    m.attempt("none rgb", lambda: c.rgb)
    m.attempt("none brightness", lambda: c.brightness)
    m.attempt("none set brightness", setattr, c, "brightness", 0.5)
    m.attempt("none clr", lambda: c._xClr)
    m.attempt("color no arg", _Color)
    m.attempt("color two args", _Color, 1, 2)
    m.attempt("color int", _Color, 1)
    m.attempt("color kw", lambda: type(_Color(xClr=None)).__name__)
    m.attempt("repr", lambda: repr(ColorFormat(1, 2)).split(" at ")[0])
    prs, _slide, shape = fresh(m)
    solid(m, shape, CHOICES["srgb"])
    colour = shape.fill.fore_color
    m.record(
        "same element", [shape.fill.fore_color is colour, shape.fill is shape.fill]
    )
    m.record("equal", [colour == shape.fill.fore_color, colour != 1])
    m.attempt("hashable", lambda: isinstance(hash(colour), int))
    m.attempt("attrs", lambda: sorted(k for k in vars(colour)))
    prs.save(f"{out}/construct.pptx")
