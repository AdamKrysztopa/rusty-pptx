from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.dml.fill import FillFormat  # noqa: F401
from rusty_pptx.enum.dml import MSO_FILL  # noqa: F401
from rusty_pptx.util import (
    Emu,  # noqa: F401
    lazyproperty,
)

LineFormat = _native.LineFormat

LineFormat.color = lazyproperty(_native._line_format_color)
LineFormat.fill = lazyproperty(_native._line_format_fill)

_native._apply_docstrings(__name__)
