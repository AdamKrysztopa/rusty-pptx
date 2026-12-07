from __future__ import annotations

import datetime  # noqa: F401
from collections.abc import Sequence  # noqa: F401
from numbers import Number  # noqa: F401

from rusty_pptx import _native
from rusty_pptx.chart.xlsx import (  # noqa: F401 - the native code looks these names up here
    BubbleWorkbookWriter,
    CategoryWorkbookWriter,
    XyWorkbookWriter,
)
from rusty_pptx.chart.xmlwriter import ChartXmlWriter  # noqa: F401 - the native code looks it up here
from rusty_pptx.util import lazyproperty

_BaseChartData = _native._BaseChartData
_BaseSeriesData = _native._BaseSeriesData
_BaseDataPoint = _native._BaseDataPoint
CategoryChartData = _native.CategoryChartData
Categories = _native.Categories
Category = _native.Category
CategorySeriesData = _native.CategorySeriesData
XyChartData = _native.XyChartData
BubbleChartData = _native.BubbleChartData
XySeriesData = _native.XySeriesData
BubbleSeriesData = _native.BubbleSeriesData
CategoryDataPoint = _native.CategoryDataPoint
XyDataPoint = _native.XyDataPoint
BubbleDataPoint = _native.BubbleDataPoint

CategoryChartData._workbook_writer = lazyproperty(
    _native._category_chart_data_workbook_writer
)
XyChartData._workbook_writer = lazyproperty(_native._xy_chart_data_workbook_writer)
BubbleChartData._workbook_writer = lazyproperty(
    _native._bubble_chart_data_workbook_writer
)


class ChartData(CategoryChartData):
    pass


_native._apply_docstrings(__name__)
