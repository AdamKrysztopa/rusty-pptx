"""lxml custom element classes for action-related XML elements."""

from __future__ import annotations

from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_Hyperlink(BaseOxmlElement):
    """Custom element class for <a:hlinkClick> elements."""


__all__ = ["CT_Hyperlink"]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Hyperlink": CT_Hyperlink,
}
