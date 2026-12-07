"""DIV-098: a lone surrogate in a value written into the connector or freeform element template, and the
cooperative `__init__` chain of the freeform classes.
Each test runs the same call on python-pptx 1.0.2 and on rusty_pptx."""

from __future__ import annotations

import importlib

import pptx
import pytest
import rusty_pptx

SURROGATE = chr(0xD800)


def outcome(lib, call):
    oxml = importlib.import_module(f"{lib.__name__}.oxml")
    connector = importlib.import_module(f"{lib.__name__}.oxml.shapes.connector")
    autoshape = importlib.import_module(f"{lib.__name__}.oxml.shapes.autoshape")
    ns = importlib.import_module(f"{lib.__name__}.oxml.ns")
    tree = oxml.parse_xml(
        f'<p:spTree {ns.nsdecls("a", "p")}><p:nvGrpSpPr><p:cNvPr id="1" name="G"/>'
        "<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree>"
    )
    try:
        call(connector.CT_Connector, autoshape.CT_Shape, tree)
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__, str(exc), len(tree.xpath("./*"))
    raise AssertionError("the surrogate was accepted")


def connector_name(connector, _shape, _tree):
    connector.new_cxnSp(7, SURROGATE, "line", 1, 2, 3, 4, False, False)


def connector_preset(connector, _shape, _tree):
    connector.new_cxnSp(7, "Connector 6", SURROGATE, 1, 2, 3, 4, False, False)


def freeform_name(_connector, shape, _tree):
    shape.new_freeform_sp(7, SURROGATE, 1, 2, 3, 4)


@pytest.mark.parametrize("call", [connector_name, connector_preset, freeform_name])
def test_div_098_a_lone_surrogate_is_a_unicode_error_not_an_xml_syntax_error(call):
    upstream = outcome(pptx, call)
    assert upstream[0] == "XMLSyntaxError"
    assert upstream[1].startswith("Invalid bytes in character encoding")
    ours = outcome(rusty_pptx, call)
    assert ours[0] == "UnicodeEncodeError"
    assert "surrogates not allowed" in ours[1]
    assert upstream[2] == ours[2] == 2


class Tail:
    def __init__(self):
        self.called = True


def cooperative(lib):
    freeform = importlib.import_module(f"{lib.__name__}.shapes.freeform")
    outcome = []
    for base, args in (
        (freeform.FreeformBuilder, (None, 0, 0, 1, 1)),
        (freeform._BaseDrawingOperation, (None, 0, 0)),
        (freeform._LineSegment, (None, 0, 0)),
        (freeform._MoveTo, (None, 0, 0)),
    ):

        class Child(base, Tail):
            pass

        outcome.append(Child(*args).called)
    return outcome


def test_freeform_init_calls_the_next_class_in_the_mro():
    # python-pptx 1.0.2, CPython 3.13.18: [True, True, True, True].
    assert cooperative(pptx) == [True] * 4
    assert cooperative(rusty_pptx) == [True] * 4
