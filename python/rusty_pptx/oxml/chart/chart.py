"""Custom element classes for top-level chart-related XML elements."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_Chart(BaseOxmlElement):
    """`c:chart` custom element class."""

    new_chart = staticmethod(_native._ct_chart_new_chart)


class CT_ChartSpace(BaseOxmlElement):
    """`c:chartSpace` root element of a chart part."""


class CT_ExternalData(BaseOxmlElement):
    """
    `<c:externalData>` element, defining link to embedded Excel package part
    containing the chart data.
    """


class CT_PlotArea(BaseOxmlElement):
    """``<c:plotArea>`` element."""


class CT_Style(BaseOxmlElement):
    """``<c:style>`` element; defines the chart style."""


__all__ = [
    "CT_Chart",
    "CT_ChartSpace",
    "CT_ExternalData",
    "CT_PlotArea",
    "CT_Style",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Chart": CT_Chart,
    "CT_ChartSpace": CT_ChartSpace,
    "CT_ExternalData": CT_ExternalData,
    "CT_PlotArea": CT_PlotArea,
    "CT_Style": CT_Style,
}
