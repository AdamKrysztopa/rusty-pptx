"""A default the text signature cannot write: `FreeformBuilder.convert_to_shape(origin_x=Emu(0))`
shows `= 0` in its signature and holds an `Emu` object. A mixin function takes it from the row as an
object (`__defaults__`), not as source text."""

from __future__ import annotations

import inspect

from tests.binding_support import native


def upstream():
    from pptx.shapes.freeform import FreeformBuilder

    return FreeformBuilder.convert_to_shape


def parameters(function):
    return [
        (p.name, p.kind, p.default, type(p.default).__name__)
        for p in inspect.signature(function).parameters.values()
    ]


def test_the_signature_text_carries_upstreams_annotations():
    ours = vars(native()._KitFreeform)["convert_to_shape"]
    assert str(inspect.signature(ours)) == str(inspect.signature(upstream()))
    assert ours.__annotations__ == upstream().__annotations__


def test_a_kit_class_signature_carries_upstreams_annotations():
    from pptx.shapes.autoshape import Adjustment as Upstream
    from rusty_pptx.shapes.autoshape import Adjustment

    assert str(inspect.signature(Adjustment)) == str(inspect.signature(Upstream))


def test_convert_to_shape_signature():
    ours = vars(native()._KitFreeform)["convert_to_shape"]
    theirs = upstream()
    assert inspect.isfunction(ours)
    assert [(n, k, d) for n, k, d, _ in parameters(ours)] == [
        (n, k, d) for n, k, d, _ in parameters(theirs)
    ]
    assert [t for *_, t in parameters(ours)] == [t for *_, t in parameters(theirs)]
    assert [t for *_, t in parameters(ours)][1:] == ["Emu", "Emu"]
    assert all(p == 0 for p in ours.__defaults__)


def test_a_call_with_no_argument_hands_emu_objects_to_the_native_body():
    built = native()._KitFreeform.new("s", 1, 2, 3.0, 4.0)
    x, y = built.convert_to_shape()
    assert type(x).__name__ == type(y).__name__ == "Emu"
    assert x == 0 and y == 0
    assert x is vars(type(built))["convert_to_shape"].__defaults__[0]
    given = built.convert_to_shape(5, origin_y=7)
    assert given == (5, 7)
