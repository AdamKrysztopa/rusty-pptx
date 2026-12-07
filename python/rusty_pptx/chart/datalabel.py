# ruff: noqa: F401
from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.text.text import Font, TextFrame
from rusty_pptx.util import lazyproperty

DataLabel = _native.DataLabel
DataLabels = _native.DataLabels
DataLabel.font = lazyproperty(_native._data_label_font)
DataLabels.font = lazyproperty(_native._data_labels_font)


_native._apply_docstrings(__name__)
