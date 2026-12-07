# ruff: noqa: F401
from __future__ import annotations

from collections.abc import Sequence

from rusty_pptx import _native
from rusty_pptx.chart.axis import CategoryAxis, DateAxis, ValueAxis
from rusty_pptx.chart.legend import Legend
from rusty_pptx.chart.plot import PlotFactory, PlotTypeInspector
from rusty_pptx.chart.series import SeriesCollection
from rusty_pptx.chart.xmlwriter import SeriesXmlRewriterFactory
from rusty_pptx.dml.chtfmt import ChartFormat
from rusty_pptx.shared import ElementProxy, PartElementProxy
from rusty_pptx.text.text import Font, TextFrame
from rusty_pptx.util import lazyproperty

Chart = _native.Chart
ChartTitle = _native.ChartTitle
_Plots = _native._Plots

Chart.font = lazyproperty(_native._chart_font)
Chart.plots = lazyproperty(_native._chart_plots)
Chart.series = lazyproperty(_native._chart_series)
ChartTitle.format = lazyproperty(_native._chart_title_format)


_native._apply_docstrings(__name__)
