# ruff: noqa: F401
from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.dml.chtfmt import ChartFormat
from rusty_pptx.enum.chart import (
    XL_AXIS_CROSSES,
    XL_CATEGORY_TYPE,
    XL_TICK_LABEL_POSITION,
    XL_TICK_MARK,
)
from rusty_pptx.oxml.chart.axis import ST_Orientation
from rusty_pptx.oxml.ns import qn
from rusty_pptx.shared import ElementProxy
from rusty_pptx.text.text import Font, TextFrame
from rusty_pptx.util import lazyproperty

_native._capture_axis_enums(
    XL_TICK_MARK, XL_TICK_LABEL_POSITION, XL_AXIS_CROSSES, ST_Orientation
)

_BaseAxis = _native._BaseAxis
CategoryAxis = _native.CategoryAxis
DateAxis = _native.DateAxis
ValueAxis = _native.ValueAxis
AxisTitle = _native.AxisTitle
MajorGridlines = _native.MajorGridlines
TickLabels = _native.TickLabels

_BaseAxis.format = lazyproperty(_native._base_axis_format)
_BaseAxis.major_gridlines = lazyproperty(_native._base_axis_major_gridlines)
_BaseAxis.tick_labels = lazyproperty(_native._base_axis_tick_labels)
AxisTitle.format = lazyproperty(_native._axis_title_format)
MajorGridlines.format = lazyproperty(_native._major_gridlines_format)
TickLabels.font = lazyproperty(_native._tick_labels_font)


_native._apply_docstrings(__name__)
