from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.chart.chart import Chart  # noqa: F401 - the native code looks it up here
from rusty_pptx.parts.embeddedpackage import EmbeddedXlsxPart  # noqa: F401 - the native code looks it up here
from rusty_pptx.util import lazyproperty

ChartPart = _native.ChartPart
ChartWorkbook = _native.ChartWorkbook

ChartPart.partname_template = _native._CHART_PARTNAME_TEMPLATE
ChartPart.chart = lazyproperty(_native._chart_part_chart)
_chart_workbook_property = ChartPart.chart_workbook = lazyproperty(
    _native._chart_part_chart_workbook
)

_native._apply_docstrings(__name__)
