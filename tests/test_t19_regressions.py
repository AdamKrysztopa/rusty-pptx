"""T19 fix round 1: each test runs the same call on python-pptx 1.0.2 and on rusty_pptx."""

from __future__ import annotations

import importlib
import inspect
import subprocess
import textwrap

import pptx
import pytest
import rusty_pptx

from tests.probe_stack import argv

LIBS = (pptx, rusty_pptx)

RECURSION = """
import sys
from {lib}.shapes.freeform import FreeformBuilder
from {lib}.shapes.connector import Connector

class R(FreeformBuilder):
    x = FreeformBuilder.shape_offset_x

class C(Connector):
    x = Connector.begin_x
    _element = property(lambda self: self, lambda self, value: None)

def probe(call):
    try:
        call()
    except RecursionError:
        return "RecursionError"
    return "returned"

b = R(None, 0, 0, 1, 1)
b._drawing_operations.append(b)
sys.setrecursionlimit({limit})
print(probe(lambda: b.shape_offset_x))
print(probe(lambda: b._dx))
print(probe(lambda: C("e", "p").begin_x))
c = C("e", "p")
print(probe(lambda: setattr(c, "begin_x", 5)))
"""


def run_recursion(lib, limit):
    done = subprocess.run(
        argv(
            textwrap.dedent(RECURSION).format(lib=lib.__name__, limit=limit),
            isolated=False,
        ),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.returncode, done.stdout.split()


@pytest.mark.parametrize("limit", [60, 1000, 5000, 10000])
def test_reentrant_native_properties_raise_recursionerror(limit):
    expected = (0, ["RecursionError"] * 4)
    assert run_recursion(pptx, limit) == expected
    assert run_recursion(rusty_pptx, limit) == expected


def message(call):
    try:
        call()
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__, str(exc)
    return "ok", ""


def shapes_of(lib):
    prs = lib.Presentation()
    return prs.slides.add_slide(prs.slide_layouts[6]).shapes


def duplicate_self_calls(lib):
    connector = importlib_connector(lib)
    shapes = shapes_of(lib)
    ctype = importlib_enum(lib)
    return {
        "begin_connect": lambda: connector("e", "p").begin_connect("s", 0, self=0),
        "end_connect": lambda: connector("e", "p").end_connect("s", 0, self=0),
        "get_or_add_ln": lambda: connector("e", "p").get_or_add_ln(self=0),
        "add_connector": lambda: shapes.add_connector(ctype, 1, 2, 3, 4, self=0),
        "build_freeform": lambda: shapes.build_freeform(1, self=0),
    }


def importlib_connector(lib):
    return importlib.import_module(f"{lib.__name__}.shapes.connector").Connector


def importlib_enum(lib):
    return importlib.import_module(f"{lib.__name__}.enum.shapes").MSO_CONNECTOR.STRAIGHT


@pytest.mark.parametrize(
    "name",
    [
        "begin_connect",
        "end_connect",
        "get_or_add_ln",
        "add_connector",
        "build_freeform",
    ],
)
def test_bound_methods_reject_duplicate_self(name):
    want = message(duplicate_self_calls(pptx)[name])
    assert want[1].endswith("got multiple values for argument 'self'")
    assert message(duplicate_self_calls(rusty_pptx)[name]) == want


def parameters(function):
    return [
        (p.name, p.kind.name, p.default if p.default is not p.empty else "-")
        for p in inspect.signature(function).parameters.values()
    ]


def test_oxml_factory_signatures():
    for lib in LIBS:
        connector = importlib.import_module(
            f"{lib.__name__}.oxml.shapes.connector"
        ).CT_Connector
        shape = importlib.import_module(
            f"{lib.__name__}.oxml.shapes.autoshape"
        ).CT_Shape
        got = (parameters(connector.new_cxnSp), parameters(shape.new_freeform_sp))
        if lib is pptx:
            want = got
    assert got == want


VERTICES = {
    "enum member": lambda lib: (
        importlib.import_module(f"{lib.__name__}.enum.shapes").MSO_SHAPE.RECTANGLE
    ),
    "metaclass iter": None,
    "triple tuple": lambda lib: (1, 2, 3),
    "triple list": lambda lib: [1, 2, 3],
    "pair of one": lambda lib: (1,),
    "dict of three": lambda lib: {1: 0, 2: 0, 3: 0},
    "set of three": lambda lib: {1, 2, 3},
    "string": lambda lib: "abc",
    "iterator": lambda lib: iter([1, 2, 3]),
    "int": lambda lib: 5,
    "none": lambda lib: None,
    "empty": lambda lib: (),
}


class Meta(type):
    def __iter__(cls):
        return iter(())

    def __getitem__(cls, item):
        raise KeyError(item)


class Plain(metaclass=Meta):
    pass


@pytest.mark.parametrize("name", sorted(VERTICES))
def test_vertex_unpacking_is_cpythons(name):
    def vertex(lib):
        return Plain() if name == "metaclass iter" else VERTICES[name](lib)

    def attempt(lib):
        item = vertex(lib)
        return message(
            lambda: shapes_of(lib).build_freeform().add_line_segments([item])
        )

    want = attempt(pptx)
    assert attempt(rusty_pptx) == want


@pytest.mark.parametrize(
    "name", ["triple tuple", "triple list", "pair of one", "dict of three"]
)
def test_scale_unpacking_is_cpythons(name):
    def attempt(lib):
        item = VERTICES[name](lib)
        return message(lambda: shapes_of(lib).build_freeform(scale=item))

    want = attempt(pptx)
    assert attempt(rusty_pptx) == want


def test_connector_docstring_is_upstreams():
    assert inspect.cleandoc(
        rusty_pptx.shapes.connector.Connector.__doc__
    ) == inspect.cleandoc(pptx.shapes.connector.Connector.__doc__)
