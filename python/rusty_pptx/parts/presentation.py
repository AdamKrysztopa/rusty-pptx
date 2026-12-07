from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.parts.slide import NotesMasterPart  # noqa: F401 - native lookup
from rusty_pptx.presentation import Presentation  # noqa: F401
from rusty_pptx.util import lazyproperty

PresentationPart = _native.PresentationPart
PresentationPart.notes_master = lazyproperty(_native._presentation_part_notes_master)
PresentationPart.notes_master_part = lazyproperty(
    _native._presentation_part_notes_master_part
)
PresentationPart.presentation = lazyproperty(_native._presentation_part_presentation)

__all__ = ["PresentationPart"]

_native._apply_docstrings(__name__)
