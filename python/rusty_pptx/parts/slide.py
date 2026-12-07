from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.opc.package import XmlPart
from rusty_pptx.oxml.slide import (  # noqa: F401 - native template constructors resolve these names
    CT_NotesMaster,
    CT_NotesSlide,
)
from rusty_pptx.oxml.theme import CT_OfficeStyleSheet  # noqa: F401
from rusty_pptx.parts.chart import ChartPart  # noqa: F401 - the native code looks it up here
from rusty_pptx.shapes import shapetree  # noqa: F401
from rusty_pptx.slide import Slide  # noqa: F401
from rusty_pptx.util import lazyproperty

BaseSlidePart = _native.BaseSlidePart
NotesMasterPart = _native.NotesMasterPart
NotesSlidePart = _native.NotesSlidePart
SlidePart = _native.SlidePart
SlideLayoutPart = _native.SlideLayoutPart
SlideMasterPart = _native.SlideMasterPart

SlidePart.notes_slide = lazyproperty(_native._slide_part_notes_slide)

NotesMasterPart.notes_master = lazyproperty(_native._notes_master_part_notes_master)
NotesSlidePart.notes_master = lazyproperty(_native._notes_slide_part_notes_master)
NotesSlidePart.notes_slide = lazyproperty(_native._notes_slide_part_notes_slide)
SlidePart.slide = lazyproperty(_native._part_slide)
SlideLayoutPart.slide_layout = lazyproperty(_native._part_slide_layout)
SlideMasterPart.slide_master = lazyproperty(_native._part_slide_master)

__all__ = [
    "BaseSlidePart",
    "NotesMasterPart",
    "NotesSlidePart",
    "SlideLayoutPart",
    "SlideMasterPart",
    "SlidePart",
    "XmlPart",
]

_native._apply_docstrings(__name__)
