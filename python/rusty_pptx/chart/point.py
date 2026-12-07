# ruff: noqa: F401
from __future__ import annotations

from collections.abc import Sequence

from rusty_pptx import _native
from rusty_pptx.chart.datalabel import DataLabel
from rusty_pptx.chart.marker import Marker
from rusty_pptx.dml.chtfmt import ChartFormat
from rusty_pptx.util import lazyproperty

_BasePoints = _native._BasePoints
BubblePoints = _native.BubblePoints
CategoryPoints = _native.CategoryPoints
XyPoints = _native.XyPoints
Point = _native.Point

Point.data_label = lazyproperty(_native._point_data_label)
Point.format = lazyproperty(_native._point_format)
Point.marker = lazyproperty(_native._point_marker)


_native._apply_docstrings(__name__)
