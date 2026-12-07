from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

Presentation = _native.Presentation
Presentation.slide_masters = lazyproperty(_native._presentation_slide_masters)
Presentation.slides = lazyproperty(_native._presentation_slides)

__all__ = ["Presentation"]

_native._apply_docstrings(__name__)
