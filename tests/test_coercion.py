"""Compare production XML attribute setters over the coercion seed matrix."""

from __future__ import annotations

import fractions
import numbers
import subprocess
import sys
from importlib import import_module
from unittest.mock import MagicMock

import pytest
from pptx.oxml.xmlchemy import OxmlElement


class IndexOnly:
    def __index__(self):
        return 5


class RegisteredIntegral(IndexOnly):
    def __int__(self):
        return 5

    def __lt__(self, other):
        return 5 < other

    def __gt__(self, other):
        return 5 > other

    def __str__(self):
        return "five"


numbers.Integral.register(RegisteredIntegral)


class IntSub(int):
    def __str__(self):
        return "sub"


class FloatSub(float):
    def __float__(self):
        return 0.25


class SpacingMultiplier(float):
    def __mul__(self, other):
        assert other == 100000.0
        return 123


class ColumnWidth:
    def __lt__(self, other):
        return 10000 < other

    def __gt__(self, other):
        return 10000 > other

    def __str__(self):
        return "10000"


numbers.Integral.register(ColumnWidth)


class StrSub(str):
    pass


class EqTrue:
    def __eq__(self, other):
        return other is True

    __hash__ = object.__hash__


SEEDS = [
    ("None", None),
    ("True", True),
    ("False", False),
    ("0", 0),
    ("1", 1),
    ("-1", -1),
    ("255", 255),
    ("256", 256),
    ("2**31-1", 2**31 - 1),
    ("2**31", 2**31),
    ("-2**31-1", -(2**31) - 1),
    ("2**63-1", 2**63 - 1),
    ("2**63", 2**63),
    ("-2**63", -(2**63)),
    ("-2**63-1", -(2**63) - 1),
    ("10**30", 10**30),
    ("-10**30", -(10**30)),
    ("10**400", 10**400),
    ("1.5", 1.5),
    ("1.0", 1.0),
    ("-0.0", -0.0),
    ("0.5", 0.5),
    ("nan", float("nan")),
    ("inf", float("inf")),
    ("1e300", 1e300),
    ("'x'", "x"),
    ("''", ""),
    ("b'x'", b"x"),
    ("[]", []),
    ("()", ()),
    ("(5,)", (5,)),
    ("(1, 2)", (1, 2)),
    ("IndexOnly()", IndexOnly()),
    ("RegisteredIntegral()", RegisteredIntegral()),
    ("IntSub(7)", IntSub(7)),
    ("FloatSub(0.75)", FloatSub(0.75)),
    ("StrSub('y')", StrSub("y")),
    ("Fraction(1, 2)", fractions.Fraction(1, 2)),
    ("Fraction(0)", fractions.Fraction(0)),
    ("Fraction(1)", fractions.Fraction(1)),
    ("EqTrue()", EqTrue()),
]


def outcome(fn):
    try:
        return ("ok", fn())
    except Exception as exc:  # noqa: BLE001
        return (type(exc), str(exc))


# XML setters are selected for each coercion family used by the package.
# The unsigned byte and long types have no generated attribute declaration.
SETTERS = [
    ("a:tc", "gridSpan"),
    ("a:off", "x"),
    ("a:rPr", "sz"),
    ("p:sldSz", "cx"),
    ("c:crossesAt", "val"),
    ("a:gs", "pos"),
    ("a:lumMod", "val"),
    ("a:spcPct", "val"),
    ("a:pPr", "lvl"),
    ("a:hlinkClick", "action"),
    ("a:latin", "typeface"),
    ("c:date1904", "val"),
]


def set_and_read(element, attribute, value):
    # A default assignment removes the attribute. A refused assignment preserves it.
    element.set(attribute, "existing")
    result = outcome(lambda: setattr(element, attribute, value))
    return result, element.get(attribute)


@pytest.mark.parametrize("tag, attribute", SETTERS, ids=[tag for tag, _ in SETTERS])
@pytest.mark.parametrize(
    "value", [value for _, value in SEEDS], ids=[label for label, _ in SEEDS]
)
def test_coercion_matches_production_setter(tag, attribute, value):
    from rusty_pptx.oxml.xmlchemy import OxmlElement as NativeElement

    want = set_and_read(OxmlElement(tag), attribute, value)
    got = set_and_read(NativeElement(tag), attribute, value)
    assert got == want


@pytest.mark.parametrize("tag, attribute", SETTERS, ids=[tag for tag, _ in SETTERS])
@pytest.mark.parametrize("name", ["Pt", "Emu", "MSO_ANCHOR"])
def test_setter_coercion_with_each_libraries_own_values(tag, attribute, name):
    def assign(library):
        if name == "MSO_ANCHOR":
            value = import_module(f"{library}.enum.text").MSO_ANCHOR.MIDDLE
        else:
            cls = getattr(import_module(f"{library}.util"), name)
            value = cls(1 if name == "Pt" else -5)
        element = import_module(f"{library}.oxml.xmlchemy").OxmlElement(tag)
        return set_and_read(element, attribute, value)

    assert assign("rusty_pptx") == assign("pptx")


@pytest.mark.parametrize(
    "case, expected",
    [("column_width", "10000"), ("line_spacing", "123"), ("level", None)],
)
def test_public_setters_preserve_python_operands(case, expected):
    def assign(library):
        presentation = import_module(library).Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        if case == "column_width":
            table = slide.shapes.add_table(1, 1, 0, 0, 20000, 20000).table
            column = table.columns[0]
            result = outcome(lambda: setattr(column, "width", ColumnWidth()))
            return result, column._gridCol.get("w")

        paragraph = slide.shapes.add_textbox(0, 0, 20000, 20000).text_frame.paragraphs[
            0
        ]
        paragraph.level = 2
        if case == "level":
            result = outcome(lambda: setattr(paragraph, "level", fractions.Fraction(0)))
            return result, paragraph._p.pPr.get("lvl")

        result = outcome(
            lambda: setattr(paragraph, "line_spacing", SpacingMultiplier(0.75))
        )
        return result, paragraph._p.pPr.lnSpc.spcPct.get("val")

    assert assign("pptx") == (("ok", None), expected)
    assert assign("rusty_pptx") == (("ok", None), expected)


def test_double_setter_accepts_float_proxy():
    def assign(library):
        value = MagicMock(spec=float)
        value.__float__.return_value = 1.5
        element = import_module(f"{library}.oxml.xmlchemy").OxmlElement("c:crossesAt")
        return set_and_read(element, "val", value)

    assert assign("pptx") == (("ok", None), "1.5")
    assert assign("rusty_pptx") == (("ok", None), "1.5")


def test_xml_setter_keeps_the_declared_simple_type(monkeypatch):
    def assign(library):
        simpletypes = import_module(f"{library}.oxml.simpletypes")
        element = import_module(f"{library}.oxml.xmlchemy").OxmlElement("a:tc")

        class IntValue(int):
            pass

        with monkeypatch.context() as patch:
            patch.setattr(simpletypes, "XsdInt", object)
            return set_and_read(element, "gridSpan", IntValue(3))

    assert assign("pptx") == (("ok", None), "3")
    assert assign("rusty_pptx") == (("ok", None), "3")


@pytest.mark.parametrize("limit", [321, 1000])
def test_optional_default_comparison_recursion_matches_upstream(limit):
    child = """
from importlib import import_module
import sys

element = import_module(sys.argv[1] + ".oxml.xmlchemy").OxmlElement("a:tc")
sys.setrecursionlimit(int(sys.argv[2]))

class Value:
    count = 0

    def __eq__(self, other):
        self.count += 1
        element.gridSpan = self
        return True

value = Value()
try:
    element.gridSpan = value
except RecursionError:
    print(value.count)
else:
    raise AssertionError("recursive setter returned")
"""
    counts = [
        int(
            subprocess.check_output(
                [sys.executable, "-I", "-c", child, root, str(limit)],
                text=True,
                timeout=10,
            )
        )
        for root in ("pptx", "rusty_pptx")
    ]
    assert 0 < counts[0] == counts[1]


@pytest.mark.parametrize("base", [float, int])
def test_shape_rotation_uses_the_live_numeric_subclass(base):
    class Rotation(base):
        def __mul__(self, increments):
            assert increments == 60000
            return 120000

    def observe(lib):
        prs = import_module(lib).Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        shape = slide.shapes.add_shape(1, 0, 0, 100, 100)
        shape.rotation = Rotation(1)
        return shape.rotation, list(shape.element.xpath("./p:spPr/a:xfrm/@rot"))

    assert observe("pptx") == (2.0, ["120000"])
    assert observe("rusty_pptx") == (2.0, ["120000"])
