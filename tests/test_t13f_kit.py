"""T13f: the DrawingML bindings on the binding kit. Characterization tests run each call on
python-pptx and on rusty_pptx and compare what happened; the structural tests pin the kit form
(native classes, no hand mechanism in the declaration modules)."""

from __future__ import annotations

import copy
import inspect
import pathlib
import subprocess
import sys
import textwrap
from collections.abc import Sequence
from importlib import import_module

import pytest
from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

ROOT = pathlib.Path(__file__).resolve().parent.parent

COLOR = [
    "ColorFormat",
    "_Color",
    "_HslColor",
    "_NoneColor",
    "_PrstColor",
    "_SchemeColor",
    "_ScRgbColor",
    "_SRgbColor",
    "_SysColor",
]
FILL = [
    "FillFormat",
    "_Fill",
    "_BlipFill",
    "_GradFill",
    "_GrpFill",
    "_NoFill",
    "_NoneFill",
    "_PattFill",
    "_SolidFill",
    "_GradientStops",
    "_GradientStop",
]
CLASSES = (
    [("dml.color", n) for n in COLOR]
    + [("dml.fill", n) for n in FILL]
    + [
        ("dml.line", "LineFormat"),
        ("dml.effect", "ShadowFormat"),
        ("slide", "_Background"),
    ]
)
IDS = [name for _, name in CLASSES]
ROOTS = {"_ColorBase", "_FillBase"}
SKIP = {
    "__module__",
    "__doc__",
    "__dict__",
    "__weakref__",
    "__firstlineno__",
    "__static_attributes__",
    "__abstractmethods__",
    "_abc_impl",
    "__parameters__",
    "__orig_bases__",
    "__annotations__",
}
ALLOWED_EXTRA = {
    "__new__",
    "__signature__",
    "__repr__",
    "__init__",
    "__text_signature__",
}


def pair(module: str, name: str):
    theirs = getattr(import_module("pptx." + module), name)
    ours = getattr(import_module("rusty_pptx." + module), name)
    return theirs, ours


def kind(cls, name: str) -> str:
    value = inspect.getattr_static(cls, name)
    if isinstance(value, property):
        return "property-rw" if value.fset else "property-ro"
    if isinstance(value, lazyproperty) or type(value).__name__ == "lazyproperty":
        return "lazyproperty"
    if (
        isinstance(value, classmethod)
        or type(value).__name__ == "classmethod_descriptor"
    ):
        return "classmethod"
    if isinstance(value, staticmethod):
        return "staticmethod"
    return "callable"


@pytest.mark.parametrize(("module", "name"), CLASSES, ids=IDS)
def test_surface_of_each_class_matches_upstream(module, name):
    theirs, ours = pair(module, name)
    wanted = set(vars(theirs)) - SKIP
    have = set(vars(ours)) - SKIP
    for member in sorted(wanted):
        assert hasattr(ours, member) or member in have, member
        assert kind(ours, member) == kind(theirs, member), member
    extra = {
        m
        for m in have - wanted
        if m not in ALLOWED_EXTRA and not m.startswith("__kit_")
    }
    assert not extra, extra
    names = [c.__name__ for c in ours.__mro__ if c.__name__ not in ROOTS]
    assert names == [c.__name__ for c in theirs.__mro__]


@pytest.mark.parametrize(("module", "name"), CLASSES, ids=IDS)
def test_class_signatures(module, name):
    theirs, ours = pair(module, name)
    assert str(inspect.signature(ours)) == str(inspect.signature(theirs))


def lib_elements(lib: str):
    parse = import_module(lib + ".oxml").parse_xml
    ns = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    srgb = parse(f'<a:srgbClr {ns} val="FF0000"/>')
    solid = parse(f'<a:solidFill {ns}><a:srgbClr val="FF0000"/></a:solidFill>')
    gs_lst = parse(
        f'<a:gsLst {ns}><a:gs pos="0"><a:srgbClr val="FF0000"/></a:gs>'
        f'<a:gs pos="100000"><a:srgbClr val="00FF00"/></a:gs></a:gsLst>'
    )
    return srgb, solid, gs_lst


def outcome(call):
    try:
        got = call()
    except BaseException as error:  # noqa: BLE001
        return ("raise", type(error).__name__, str(error))
    return ("ok", type(got).__name__)


def factory_transcript(lib: str, which: str):
    color = import_module(lib + ".dml.color")
    fill = import_module(lib + ".dml.fill")
    srgb, solid, _ = lib_elements(lib)
    if which == "color":
        return [
            outcome(lambda: color._Color(None)),
            outcome(lambda: color._Color(srgb)),
            outcome(lambda: color._HslColor(srgb)),
            outcome(lambda: color._SRgbColor(None)),
            outcome(lambda: color._Color(1)),
            outcome(lambda: color._Color()),
            outcome(lambda: color._Color(xClr=None)),
            outcome(lambda: type("Sub", (color._Color,), {})(srgb)),
            outcome(lambda: vars(color._HslColor(srgb))),
            outcome(lambda: vars(color._SRgbColor(None))),
            outcome(lambda: copy.copy(color._Color(srgb))),
        ]
    return [
        outcome(lambda: fill._Fill(None)),
        outcome(lambda: fill._Fill(solid)),
        outcome(lambda: fill._Fill(1)),
        outcome(lambda: fill._Fill(1).type),
        outcome(lambda: fill._Fill(1).fore_color),
        outcome(lambda: fill._GradFill(solid)),
        outcome(lambda: fill._Fill()),
        outcome(lambda: vars(fill._GradFill(solid))),
    ]


@pytest.mark.parametrize("which", ["color", "fill"])
def test_factory_transcript(which):
    assert factory_transcript("rusty_pptx", which) == factory_transcript("pptx", which)


def gradient_transcript(lib: str):
    fill = import_module(lib + ".dml.fill")
    _, _, gl = lib_elements(lib)
    gs = fill._GradientStops(gl)
    rows = [
        isinstance(gs, Sequence),
        len(gs),
        type(gs[0]).__name__,
        gs[0] is gs[0],
        gs[0] == gs[0],
        gs[-1].position,
        gs.index(gs[0]),
        gs.count(gs[0]),
        [s.position for s in reversed(gs)],
        [s.position for s in gs],
        gs[0] in gs,
        list(vars(gs)),
        fill._GradientStops.__abstractmethods__,
        fill._GradientStops.__len__(self=gs),
        hasattr(gs, "__dict__"),
        hasattr(gs, "__weakref__"),
    ]
    for bad in (2, "a"):
        rows.append(outcome(lambda bad=bad: gs[bad]))
    rows.append(type(gs[0:1]).__name__)
    text = repr(gs)
    rows.append(text.split(" object at ")[0].replace("rusty_pptx", "pptx"))
    return rows


def test_gradient_stops_transcript():
    assert gradient_transcript("rusty_pptx") == gradient_transcript("pptx")


def test_gradient_stops_has_upstream_bases_exactly():
    theirs, ours = pair("dml.fill", "_GradientStops")
    assert [c.__name__ for c in ours.__mro__] == [c.__name__ for c in theirs.__mro__]
    assert ours.__bases__ == (Sequence,)


def deck(lib: str):
    mod = import_module(lib)
    shapes = import_module(lib + ".enum.shapes")
    color = import_module(lib + ".dml.color")
    prs = mod.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    made = {}
    shape = slide.shapes.add_shape(shapes.MSO_SHAPE.RECTANGLE, 0, 0, 100, 100)
    made["FillFormat"] = shape.fill
    shape.fill.solid()
    made["_SolidFill"] = shape.fill._fill
    made["ColorFormat"] = shape.fill.fore_color
    made["_NoneColor"] = shape.fill.fore_color._color
    shape.fill.fore_color.rgb = color.RGBColor(1, 2, 3)
    made["_SRgbColor"] = shape.fill.fore_color._color
    shape.fill.fore_color.theme_color = import_module(
        lib + ".enum.dml"
    ).MSO_THEME_COLOR.ACCENT_1
    made["_SchemeColor"] = shape.fill.fore_color._color
    other = slide.shapes.add_shape(shapes.MSO_SHAPE.RECTANGLE, 0, 0, 100, 100)
    other.fill.gradient()
    made["_GradFill"] = other.fill._fill
    made["_GradientStops"] = other.fill.gradient_stops
    made["_GradientStop"] = other.fill.gradient_stops[0]
    third = slide.shapes.add_shape(shapes.MSO_SHAPE.RECTANGLE, 0, 0, 100, 100)
    third.fill.patterned()
    made["_PattFill"] = third.fill._fill
    third.fill.background()
    made["_NoFill"] = third.fill._fill
    made["_NoneFill"] = import_module(lib + ".dml.fill")._Fill(None)
    made["LineFormat"] = shape.line
    made["ShadowFormat"] = shape.shadow
    made["_Background"] = slide.background
    return made


def test_a_cycle_through_the_instance_dict_is_collected():
    code = textwrap.dedent(
        """
        import gc, sys, weakref
        sys.path.insert(0, sys.argv[1])
        from tests.test_t13f_kit import deck
        dead = []
        for name in list(deck("rusty_pptx")):
            objs = deck("rusty_pptx")
            obj = objs.pop(name)
            objs.clear()
            del objs
            obj.me = obj
            ref = weakref.ref(obj)
            del obj
            gc.collect()
            dead.append((name, ref() is None))
        print(dead)
        """
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(ROOT)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=True,
    )
    rows = eval(done.stdout.splitlines()[-1])
    assert rows
    assert [name for name, gone in rows if not gone] == []


@pytest.mark.parametrize(
    "name",
    [
        "FillFormat",
        "_SolidFill",
        "ColorFormat",
        "_NoneColor",
        "_SRgbColor",
        "_SchemeColor",
        "_GradFill",
        "_GradientStops",
        "_GradientStop",
        "_PattFill",
        "_NoFill",
        "_NoneFill",
        "LineFormat",
        "ShadowFormat",
        "_Background",
    ],
)
def test_copy_outcomes_match_upstream(name):
    theirs, ours = deck("pptx"), deck("rusty_pptx")
    assert outcome(lambda: copy.copy(ours[name])) == outcome(
        lambda: copy.copy(theirs[name])
    )


@pytest.mark.parametrize(("module", "name"), CLASSES, ids=IDS)
def test_class_object_is_the_native_one(module, name):
    assert getattr(import_module("rusty_pptx." + module), name) is getattr(
        _native, name
    )


@pytest.mark.parametrize("module", ["color", "fill", "line", "effect"])
def test_declaration_modules_hold_no_hand_mechanism(module):
    text = (ROOT / "python" / "rusty_pptx" / "dml" / f"{module}.py").read_text()
    for banned in ("_NativeMethod", "__signature__", "inspect", "._init", "property("):
        if banned == "property(" and "lazyproperty(" in text:
            text = text.replace("lazyproperty(", "")
        assert banned not in text, banned
    classes = [line for line in text.splitlines() if line.startswith("class ")]
    assert classes == (["class RGBColor(tuple):"] if module == "color" else [])


RETIRED = [
    "_color_new",
    "_fill_new",
    "_gradient_stops_init",
    "_gradient_stops_getitem",
    "_gradient_stops_len",
    "_gradient_stops_repr",
    *[
        f"_{n}_color_type"
        for n in ("hsl", "prst", "scheme", "scrgb", "srgb", "sys", "none")
    ],
    *[
        f"_{n}_fill_type"
        for n in ("blip", "grad", "grp", "no", "none", "patt", "solid")
    ],
    "_none_color_theme_color",
    "_scheme_color_theme_color",
    "_scheme_color_set_theme_color",
    "_srgb_color_rgb",
    "_srgb_color_set_rgb",
    "_grad_fill_gradient_angle",
    "_grad_fill_set_gradient_angle",
    "_patt_fill_pattern",
    "_patt_fill_set_pattern",
]


@pytest.mark.parametrize("name", RETIRED)
def test_retired_native_names_are_gone(name):
    assert not hasattr(_native, name)


@pytest.mark.parametrize("which", ["color", "fill"])
def test_a_subclass_inherits_the_factory(which):
    module = import_module("rusty_pptx.dml." + which)
    base = getattr(module, "_Color" if which == "color" else "_Fill")
    assert isinstance(vars(base)["__new__"], staticmethod)
    subs = [
        getattr(module, n)
        for n in (COLOR if which == "color" else FILL)
        if n
        not in {
            "ColorFormat",
            "FillFormat",
            "_Color",
            "_Fill",
            "_GradientStops",
            "_GradientStop",
        }
    ]
    assert subs
    for sub in subs:
        assert "__new__" not in vars(sub), sub.__name__
