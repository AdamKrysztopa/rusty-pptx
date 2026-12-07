"""Series-related oxml objects."""

from __future__ import annotations

from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_Marker(BaseOxmlElement):
    """
    `c:marker` custom element class, containing visual properties for a data
    point marker on line-type charts.
    """


class CT_MarkerSize(BaseOxmlElement):
    """
    `c:size` custom element class, specifying the size (in points) of a data
    point marker for a line, XY, or radar chart.
    """


class CT_MarkerStyle(BaseOxmlElement):
    """
    `c:symbol` custom element class, specifying the shape of a data point
    marker for a line, XY, or radar chart.
    """


__all__ = [
    "CT_Marker",
    "CT_MarkerSize",
    "CT_MarkerStyle",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Marker": CT_Marker,
    "CT_MarkerSize": CT_MarkerSize,
    "CT_MarkerStyle": CT_MarkerStyle,
}
