# ruff: noqa: F401
from __future__ import annotations

from collections.abc import Sequence

from rusty_pptx import _native
from rusty_pptx.chart.datalabel import DataLabels
from rusty_pptx.chart.marker import Marker
from rusty_pptx.chart.point import BubblePoints, CategoryPoints, XyPoints
from rusty_pptx.dml.chtfmt import ChartFormat
from rusty_pptx.oxml.ns import qn
from rusty_pptx.util import lazyproperty

_MarkerMixin = _native._MarkerMixin
_BaseSeries = _native._BaseSeries
_BaseCategorySeries = _native._BaseCategorySeries
SeriesCollection = _native.SeriesCollection
AreaSeries = _native.AreaSeries
BarSeries = _native.BarSeries
PieSeries = _native.PieSeries
_SeriesFactory = _native._SeriesFactory

_MarkerMixin.marker = lazyproperty(_native._marker_mixin_marker)
_BaseSeries.format = lazyproperty(_native._base_series_format)
_BaseCategorySeries.data_labels = lazyproperty(
    _native._base_category_series_data_labels
)
_BaseCategorySeries.points = lazyproperty(_native._base_category_series_points)


LineSeries = _native.LineSeries
RadarSeries = _native.RadarSeries
XySeries = _native.XySeries
BubbleSeries = _native.BubbleSeries

XySeries.points = lazyproperty(_native._xy_series_points)
BubbleSeries.points = lazyproperty(_native._bubble_series_points)


_native._apply_docstrings(__name__)
