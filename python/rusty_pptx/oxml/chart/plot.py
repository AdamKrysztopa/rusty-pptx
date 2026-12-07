"""Plot-related oxml objects."""

from __future__ import annotations

from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class BaseChartElement(BaseOxmlElement):
    """Base class for barChart, lineChart, and other plot elements."""


class CT_Area3DChart(BaseChartElement):
    """``<c:area3DChart>`` element."""


class CT_AreaChart(BaseChartElement):
    """``<c:areaChart>`` element."""


class CT_BarChart(BaseChartElement):
    """``<c:barChart>`` element."""


class CT_BarDir(BaseOxmlElement):
    """
    ``<c:barDir>`` child of a barChart element, specifying the orientation of
    the bars, 'bar' if they are horizontal and 'col' if they are vertical.
    """


class CT_BubbleChart(BaseChartElement):
    """``<c:bubbleChart>`` custom element class"""


class CT_BubbleScale(BaseChartElement):
    """``<c:bubbleScale>`` custom element class"""


class CT_DoughnutChart(BaseChartElement):
    """``<c:doughnutChart>`` element."""


class CT_GapAmount(BaseOxmlElement):
    """
    ``<c:gapWidth>`` child of ``<c:barChart>`` element, also used for other
    purposes like error bars.
    """


class CT_Grouping(BaseOxmlElement):
    """
    ``<c:grouping>`` child of an xChart element, specifying a value like
    'clustered' or 'stacked'. Also used for variants with the same tag name
    like CT_BarGrouping.
    """


class CT_LineChart(BaseChartElement):
    """``<c:lineChart>`` custom element class"""


class CT_Overlap(BaseOxmlElement):
    """
    ``<c:overlap>`` element specifying bar overlap as an integer percentage
    of bar width, in range -100 to 100.
    """


class CT_PieChart(BaseChartElement):
    """``<c:pieChart>`` custom element class"""


class CT_RadarChart(BaseChartElement):
    """``<c:radarChart>`` custom element class"""


class CT_ScatterChart(BaseChartElement):
    """``<c:scatterChart>`` custom element class"""


__all__ = [
    "BaseChartElement",
    "CT_Area3DChart",
    "CT_AreaChart",
    "CT_BarChart",
    "CT_BarDir",
    "CT_BubbleChart",
    "CT_BubbleScale",
    "CT_DoughnutChart",
    "CT_GapAmount",
    "CT_Grouping",
    "CT_LineChart",
    "CT_Overlap",
    "CT_PieChart",
    "CT_RadarChart",
    "CT_ScatterChart",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Area3DChart": CT_Area3DChart,
    "CT_AreaChart": CT_AreaChart,
    "CT_BarChart": CT_BarChart,
    "CT_BarDir": CT_BarDir,
    "CT_BubbleChart": CT_BubbleChart,
    "CT_BubbleScale": CT_BubbleScale,
    "CT_DoughnutChart": CT_DoughnutChart,
    "CT_GapAmount": CT_GapAmount,
    "CT_Grouping": CT_Grouping,
    "CT_LineChart": CT_LineChart,
    "CT_Overlap": CT_Overlap,
    "CT_PieChart": CT_PieChart,
    "CT_RadarChart": CT_RadarChart,
    "CT_ScatterChart": CT_ScatterChart,
}
