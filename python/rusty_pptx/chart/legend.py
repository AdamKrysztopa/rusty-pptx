# ruff: noqa: F401
from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.enum.chart import XL_LEGEND_POSITION
from rusty_pptx.text.text import Font
from rusty_pptx.util import lazyproperty

Legend = _native.Legend
Legend.font = lazyproperty(_native._legend_font)


_native._apply_docstrings(__name__)
