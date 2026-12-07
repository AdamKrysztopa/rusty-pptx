"""A value rejected by a DrawingML setter has its `str()` and `repr()` taken where python-pptx takes
them. Each test runs the same call on python-pptx 1.0.2 and on rusty_pptx."""

from __future__ import annotations

from fractions import Fraction
from importlib import import_module

import pptx
import pytest
import rusty_pptx

DECK = "tests/corpus/upstream/dml-fill.pptx"


class Counted:
    str_calls = 0
    repr_calls = 0

    def __repr__(self):
        Counted.repr_calls += 1
        return "Counted()"

    def __str__(self):
        Counted.str_calls += 1
        return "Counted"


def attempt(lib, setter):
    Counted.str_calls = Counted.repr_calls = 0
    shape = lib.Presentation(DECK).slides[0].shapes[2]
    try:
        setter(shape)
    except (TypeError, ValueError):
        pass
    else:
        raise AssertionError("the value was accepted")
    return Counted.str_calls, Counted.repr_calls


def set_width(shape):
    shape.line.width = Counted()


def set_dash(shape):
    shape.line.dash_style = Counted()


def set_theme_color(shape):
    shape.fill.fore_color.theme_color = Counted()


def set_pattern(shape):
    shape.fill.patterned()
    shape.fill.pattern = Counted()


def test_a_rejected_length_has_its_str_and_repr_taken_where_upstream_takes_them():
    assert attempt(pptx, set_width) == (0, 0)
    assert attempt(rusty_pptx, set_width) == (0, 0)


def test_a_rejected_enum_value_has_its_str_and_repr_taken_where_upstream_takes_them():
    for setter in (set_dash, set_theme_color, set_pattern):
        assert attempt(pptx, setter) == (0, 1)
        assert attempt(rusty_pptx, setter) == (0, 1)


class CountedFraction(Fraction):
    str_calls = 0
    repr_calls = 0

    def __repr__(self):
        CountedFraction.repr_calls += 1
        return "CountedFraction()"

    def __str__(self):
        CountedFraction.str_calls += 1
        return "CountedFraction"


def attempt_luminance(lib, operation):
    CountedFraction.str_calls = CountedFraction.repr_calls = 0
    shape = lib.Presentation(DECK).slides[0].shapes[2]
    color = shape.fill.fore_color
    value = CountedFraction(1, 2)
    with pytest.raises(TypeError, match="value must be a number") as error:
        if operation == "brightness":
            color.brightness = value
        else:
            getattr(color._color._xClr, operation)(value)
    return (
        CountedFraction.str_calls,
        CountedFraction.repr_calls,
        str(error.value),
        str(shape.element.xml),
    )


@pytest.mark.parametrize("operation", ["brightness", "add_lumMod", "add_lumOff"])
def test_rejected_luminance_matches_python_pptx_without_repr_or_str(operation):
    upstream = attempt_luminance(pptx, operation)
    assert upstream[:2] == (0, 0)
    assert attempt_luminance(rusty_pptx, operation) == upstream


@pytest.mark.parametrize("operation", ["_shade", "_tint"])
def test_luminance_keeps_the_public_method_name_for_a_noncolor_element(operation):
    class UnusualNumber:
        def __abs__(self):
            return self

        def __rsub__(self, value):
            return CountedFraction(1, 2)

    class ColorSource:
        def __init__(self, element):
            self.element = element

        def clear_lum(self):
            return self.element

    errors = []
    for lib in (pptx, rusty_pptx):
        color_module = import_module(f"{lib.__name__}.dml.color")
        oxml = import_module(f"{lib.__name__}.oxml")
        namespace = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        color = color_module._Color(
            oxml.parse_xml(f'<a:srgbClr {namespace} val="FF0000"/>')
        )
        noncolor = oxml.parse_xml(f"<a:blip {namespace}/>")
        color._xClr = ColorSource(noncolor)
        with pytest.raises(AttributeError) as error:
            getattr(color, operation)(UnusualNumber())
        errors.append(str(error.value))
        assert len(noncolor) == 0
    assert errors[0].endswith("has no attribute 'add_lumMod'")
    assert errors[0] == errors[1]
