"""lxml custom element classes for DrawingML line-related XML elements."""

from __future__ import annotations

from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_PresetLineDashProperties(BaseOxmlElement):
    """`a:prstDash` custom element class"""


# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_PresetLineDashProperties": CT_PresetLineDashProperties,
}
