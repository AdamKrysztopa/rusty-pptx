"""The TypeError of a non-str attribute name reads as the running interpreter's getattr words it.

CPython 3.9 and 3.10 say "getattr(): attribute name must be string"; from 3.11 the type is named.
Each case runs on python-pptx 1.0.2 and on rusty_pptx in this interpreter, so the test holds on
every supported version without a pinned text for the other side.
"""

from __future__ import annotations

import sys

import pptx
import pytest
import rusty_pptx

PIC = (
    '<p:pic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    '<p:nvPicPr><p:cNvPr id="3" name="P"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
    '<p:blipFill><a:srcRect l="1000"/></p:blipFill><p:spPr/></p:pic>'
)


def message(call, *args):
    try:
        call(*args)
    except TypeError as exc:
        return str(exc)
    return "no error"


def cases(lib):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    title = slide.shapes.title
    connector = slide.shapes.add_connector(1, 0, 0, 10, 10)._element
    picture = lib.oxml.parse_xml(PIC)
    return {
        "placeholder _effective_value": message(title._effective_value, 1),
        "placeholder _inherited_value": message(title._inherited_value, None),
        "shape element _get_xfrm_attr": message(connector._get_xfrm_attr, 5),
        "picture element _srcRect_x": message(picture._srcRect_x, 5),
    }


def expected(type_name):
    if sys.version_info < (3, 11):
        return "getattr(): attribute name must be string"
    return f"attribute name must be string, not '{type_name}'"


@pytest.mark.parametrize("lib", [pptx, rusty_pptx], ids=["pptx", "rusty_pptx"])
def test_a_non_str_attribute_name_is_worded_as_this_interpreters_getattr(lib):
    found = cases(lib)
    assert found == {
        "placeholder _effective_value": expected("int"),
        "placeholder _inherited_value": expected("NoneType"),
        "shape element _get_xfrm_attr": expected("int"),
        "picture element _srcRect_x": expected("int"),
    }
