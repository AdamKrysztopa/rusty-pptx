from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

GroupShape = _native.GroupShape

GroupShape.click_action = lazyproperty(_native._group_shape_click_action)
GroupShape.shadow = lazyproperty(_native._group_shape_shadow)
if not isinstance(GroupShape.shapes, lazyproperty):
    GroupShape.shapes = lazyproperty(GroupShape.shapes)

_native._apply_docstrings(__name__)
