"""Chart data-label related oxml objects."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement

CT_DLbl = _native.CT_DLbl


class CT_DLblPos(BaseOxmlElement):
    """
    ``<c:dLblPos>`` element specifying the positioning of a data label with
    respect to its data point.
    """


CT_DLbls = _native.CT_DLbls

__all__ = [
    "CT_DLbl",
    "CT_DLblPos",
    "CT_DLbls",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_DLbl": CT_DLbl,
    "CT_DLblPos": CT_DLblPos,
    "CT_DLbls": CT_DLbls,
}
