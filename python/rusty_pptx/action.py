from __future__ import annotations

from typing import TYPE_CHECKING, cast  # noqa: F401

from rusty_pptx import _native
from rusty_pptx.enum.action import PP_ACTION  # noqa: F401
from rusty_pptx.opc.constants import RELATIONSHIP_TYPE as RT  # noqa: F401
from rusty_pptx.shapes import Subshape  # noqa: F401
from rusty_pptx.util import lazyproperty

ActionSetting = _native.ActionSetting
Hyperlink = _native.Hyperlink

ActionSetting.hyperlink = lazyproperty(_native._action_setting_hyperlink)
ActionSetting._slide = lazyproperty(_native._action_setting_slide)
ActionSetting._slide_index = lazyproperty(_native._action_setting_slide_index)
ActionSetting._slides = lazyproperty(_native._action_setting_slides)


_native._apply_docstrings(__name__)
