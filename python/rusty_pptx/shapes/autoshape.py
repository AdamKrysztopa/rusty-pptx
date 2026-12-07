from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.text.text import TextFrame  # noqa: F401
from rusty_pptx.util import lazyproperty

Adjustment = _native.Adjustment
AdjustmentCollection = _native.AdjustmentCollection
AutoShapeType = _native.AutoShapeType
Shape = _native.Shape

if not isinstance(Shape.adjustments, lazyproperty):
    Shape.adjustments = lazyproperty(Shape.adjustments)
Shape.fill = lazyproperty(_native._shape_fill)
Shape.line = lazyproperty(_native._shape_line)

_native._apply_docstrings(__name__)
