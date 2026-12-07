from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

BaseShape = _native.BaseShape
_PlaceholderFormat = _native._PlaceholderFormat
BaseShape.click_action = lazyproperty(_native._base_shape_click_action)
BaseShape.shadow = lazyproperty(_native._base_shape_shadow)

_native._apply_docstrings(__name__)
