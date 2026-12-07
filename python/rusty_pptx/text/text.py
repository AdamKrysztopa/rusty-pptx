from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.dml.fill import FillFormat  # noqa: F401
from rusty_pptx.enum.dml import MSO_FILL  # noqa: F401
from rusty_pptx.enum.lang import MSO_LANGUAGE_ID  # noqa: F401
from rusty_pptx.enum.text import (  # noqa: F401
    MSO_AUTO_SIZE,
    MSO_UNDERLINE,
    MSO_VERTICAL_ANCHOR,
)
from rusty_pptx.opc.constants import RELATIONSHIP_TYPE as RT  # noqa: F401
from rusty_pptx.shapes import Subshape  # noqa: F401
from rusty_pptx.text.fonts import FontFiles  # noqa: F401
from rusty_pptx.text.layout import TextFitter  # noqa: F401
from rusty_pptx.util import Centipoints, Emu, Length, Pt, lazyproperty  # noqa: F401

TextFrame = _native.TextFrame
Font = _native.Font
_Hyperlink = _native._Hyperlink
_Paragraph = _native._Paragraph
_Run = _native._Run

Font.color = lazyproperty(_native._font_color)
Font.fill = lazyproperty(_native._font_fill)
_Run.hyperlink = lazyproperty(_native._run_hyperlink)

_native._apply_docstrings(__name__)
