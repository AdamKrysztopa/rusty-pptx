from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.enum.shapes import MSO_SHAPE_TYPE  # noqa: F401 - looked up by the binding
from rusty_pptx.util import lazyproperty

GraphicFrame = _native.GraphicFrame
_OleFormat = _native._OleFormat

GraphicFrame.shadow = lazyproperty(_native._graphic_frame_shadow)
__all__ = ["GraphicFrame"]

_native._apply_docstrings(__name__)
