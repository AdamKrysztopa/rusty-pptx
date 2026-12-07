"""lxml custom element classes for legend-related XML elements."""

from __future__ import annotations

from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_Legend(BaseOxmlElement):
    """``<c:legend>`` custom element class"""


class CT_LegendPos(BaseOxmlElement):
    """
    ``<c:legendPos>`` element specifying position of legend with respect to
    chart as a member of ST_LegendPos.
    """


__all__ = [
    "CT_Legend",
    "CT_LegendPos",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Legend": CT_Legend,
    "CT_LegendPos": CT_LegendPos,
}
