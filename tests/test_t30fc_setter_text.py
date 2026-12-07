"""a value given to an element attribute setter has its `repr` and `str` taken only where
python-pptx takes them. Each case counts the calls on python-pptx 1.0.2 and on rusty_pptx."""

import importlib
from typing import ClassVar

import pptx
import pytest
import rusty_pptx

DECK = "tests/corpus/upstream/shp-shapes.pptx"


class Plain:
    def __init__(self):
        self.calls = []

    def __repr__(self):
        self.calls.append("repr")
        return "Plain"

    def __str__(self):
        self.calls.append("str")
        return "Plain"


class Loud(int):
    calls: ClassVar[list[str]] = []

    def __repr__(self):
        Loud.calls.append("repr")
        return int.__repr__(self)

    def __str__(self):
        Loud.calls.append("str")
        return int.__str__(self)


def shape(lib):
    return lib.Presentation(DECK).slides[1].shapes[2]


def slide_id(lib):
    return lib.Presentation(DECK).slides._sldIdLst[0]


def cases():
    yield "left", lambda lib, value: setattr(shape(lib), "left", value)
    yield "name", lambda lib, value: setattr(shape(lib), "name", value)
    yield "rotation", lambda lib, value: setattr(shape(lib), "rotation", value)
    yield "rId", lambda lib, value: setattr(slide_id(lib), "rId", value)
    yield "id", lambda lib, value: setattr(slide_id(lib), "id", value)


def attempt(call, lib, value):
    try:
        call(lib, value)
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__, str(exc)
    return "ok", ""


@pytest.mark.parametrize(("label", "call"), list(cases()), ids=[c[0] for c in cases()])
def test_an_object_has_its_text_taken_where_upstream_takes_it(label, call):
    outcomes = []
    for lib in (pptx, rusty_pptx):
        value = Plain()
        outcomes.append((attempt(call, lib, value), value.calls))
    assert outcomes[0] == outcomes[1], label


@pytest.mark.parametrize(("label", "call"), list(cases()), ids=[c[0] for c in cases()])
def test_an_int_subclass_has_its_text_taken_where_upstream_takes_it(label, call):
    outcomes = []
    for lib in (pptx, rusty_pptx):
        Loud.calls = []
        outcomes.append((attempt(call, lib, Loud(5)), list(Loud.calls)))
    assert outcomes[0] == outcomes[1], label


def test_an_int_subclass_out_of_range_has_no_text_taken():
    outcomes = []
    for lib in (pptx, rusty_pptx):
        Loud.calls = []
        result = attempt(lambda lib, v: setattr(slide_id(lib), "id", v), lib, Loud(1))
        outcomes.append((result, list(Loud.calls)))
    assert outcomes[0] == outcomes[1]


def test_a_value_that_raises_from_repr_raises_it_where_upstream_does():
    class Raising:
        def __repr__(self):
            raise KeyError("repr")

        def __str__(self):
            raise KeyError("str")

    outcomes = []
    for lib in (pptx, rusty_pptx):
        outcomes.append(
            attempt(lambda lib, v: setattr(shape(lib), "left", v), lib, Raising())
        )
    assert outcomes[0] == outcomes[1]


def test_an_adder_that_rejects_its_value_leaves_what_upstream_leaves():
    results = []
    for lib in (pptx, rusty_pptx):
        oxml = importlib.import_module(f"{lib.__name__}.oxml")
        clr = oxml.parse_xml(
            '<a:srgbClr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'val="FF0000"/>'
        )
        Loud.calls = []
        try:
            clr.add_lumMod(Loud(30000))
            outcome = "ok"
        except ValueError as exc:
            outcome = str(exc)
        results.append((outcome, len(clr)))
    assert results[0] == results[1]
