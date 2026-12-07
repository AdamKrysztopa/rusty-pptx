# ruff: noqa: F401
from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.dml.fill import FillFormat
from rusty_pptx.dml.line import LineFormat
from rusty_pptx.shared import ElementProxy
from rusty_pptx.util import lazyproperty

ChartFormat = _native.ChartFormat

ChartFormat.fill = lazyproperty(_native._chart_format_fill)
ChartFormat.line = lazyproperty(_native._chart_format_line)


_native._apply_docstrings(__name__)
