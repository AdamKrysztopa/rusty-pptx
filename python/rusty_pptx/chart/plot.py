# ruff: noqa: F401
from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.chart.category import Categories
from rusty_pptx.chart.datalabel import DataLabels
from rusty_pptx.chart.series import SeriesCollection
from rusty_pptx.enum.chart import XL_CHART_TYPE as XL
from rusty_pptx.oxml.ns import qn
from rusty_pptx.oxml.simpletypes import ST_BarDir, ST_Grouping
from rusty_pptx.util import lazyproperty

_BasePlot = _native._BasePlot
AreaPlot = _native.AreaPlot
Area3DPlot = _native.Area3DPlot
BarPlot = _native.BarPlot
BubblePlot = _native.BubblePlot
DoughnutPlot = _native.DoughnutPlot
LinePlot = _native.LinePlot
PiePlot = _native.PiePlot
RadarPlot = _native.RadarPlot
XyPlot = _native.XyPlot
PlotTypeInspector = _native.PlotTypeInspector
PlotFactory = _native.PlotFactory

_BasePlot.categories = lazyproperty(_native._base_plot_categories)
_BasePlot.series = lazyproperty(_native._base_plot_series)


_native._apply_docstrings(__name__)
