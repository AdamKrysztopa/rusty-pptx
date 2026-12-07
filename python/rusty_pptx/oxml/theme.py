"""lxml custom element classes for theme-related XML elements."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_OfficeStyleSheet(BaseOxmlElement):
    """`a:theme` element, root of a theme part."""

    new_default = classmethod(_native._ct_office_style_sheet_new_default)


__all__ = ["CT_OfficeStyleSheet"]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_OfficeStyleSheet": CT_OfficeStyleSheet,
}
