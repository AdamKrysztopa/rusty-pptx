from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

_Background = _native._Background
_BaseSlide = _native._BaseSlide
_BaseMaster = _native._BaseMaster
Slide = _native.Slide
Slides = _native.Slides
SlideLayout = _native.SlideLayout
SlideLayouts = _native.SlideLayouts
SlideMaster = _native.SlideMaster
SlideMasters = _native.SlideMasters
NotesMaster = _native.NotesMaster
NotesSlide = _native.NotesSlide

_Background.fill = lazyproperty(_native._background_fill)

_BaseSlide.background = lazyproperty(_native._base_slide_background)
_BaseMaster.placeholders = lazyproperty(_native._master_placeholders)
_BaseMaster.shapes = lazyproperty(_native._master_shapes)
Slide.placeholders = lazyproperty(_native._slide_placeholders)
Slide.shapes = lazyproperty(_native._slide_shapes)
SlideLayout.placeholders = lazyproperty(_native._layout_placeholders)
SlideLayout.shapes = lazyproperty(_native._layout_shapes)
SlideMaster.slide_layouts = lazyproperty(_native._master_slide_layouts)
NotesSlide.placeholders = lazyproperty(_native._notes_slide_placeholders)
NotesSlide.shapes = lazyproperty(_native._notes_slide_shapes)

__all__ = [
    "NotesMaster",
    "NotesSlide",
    "Slide",
    "SlideLayout",
    "SlideLayouts",
    "SlideMaster",
    "SlideMasters",
    "Slides",
]

_native._apply_docstrings(__name__)
