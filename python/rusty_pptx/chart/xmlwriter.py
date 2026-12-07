from __future__ import annotations

from copy import deepcopy  # noqa: F401 - the native code looks it up here
from xml.sax.saxutils import escape  # noqa: F401 - the native code looks it up here

from rusty_pptx import _native
from rusty_pptx.enum.chart import XL_CHART_TYPE  # noqa: F401 - the native code looks it up here
from rusty_pptx.oxml import parse_xml  # noqa: F401 - the native code looks it up here
from rusty_pptx.oxml.ns import nsdecls  # noqa: F401 - the native code looks it up here

ChartXmlWriter = _native._chart_xml_writer
SeriesXmlRewriterFactory = _native._series_xml_rewriter_factory

_BaseChartXmlWriter = _native._BaseChartXmlWriter
_AreaChartXmlWriter = _native._AreaChartXmlWriter
_BarChartXmlWriter = _native._BarChartXmlWriter
_DoughnutChartXmlWriter = _native._DoughnutChartXmlWriter
_LineChartXmlWriter = _native._LineChartXmlWriter
_PieChartXmlWriter = _native._PieChartXmlWriter
_RadarChartXmlWriter = _native._RadarChartXmlWriter
_XyChartXmlWriter = _native._XyChartXmlWriter
_BubbleChartXmlWriter = _native._BubbleChartXmlWriter

_BaseSeriesXmlWriter = _native._BaseSeriesXmlWriter
_CategorySeriesXmlWriter = _native._CategorySeriesXmlWriter
_XySeriesXmlWriter = _native._XySeriesXmlWriter
_BubbleSeriesXmlWriter = _native._BubbleSeriesXmlWriter

_BaseSeriesXmlRewriter = _native._BaseSeriesXmlRewriter
_BubbleSeriesXmlRewriter = _native._BubbleSeriesXmlRewriter
_CategorySeriesXmlRewriter = _native._CategorySeriesXmlRewriter
_XySeriesXmlRewriter = _native._XySeriesXmlRewriter

_native._apply_docstrings(__name__)
