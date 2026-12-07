# ruff: noqa: F401
from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.dml.chtfmt import ChartFormat
from rusty_pptx.shared import ElementProxy
from rusty_pptx.util import lazyproperty

Marker = _native.Marker

Marker.format = lazyproperty(_native._marker_format)


_native._apply_docstrings(__name__)
