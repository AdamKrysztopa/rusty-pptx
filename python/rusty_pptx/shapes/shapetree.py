from __future__ import annotations

from rusty_pptx import _native

_BaseShapes = _native._BaseShapes
_BaseGroupShapes = _native._BaseGroupShapes
BasePlaceholders = _native.BasePlaceholders
GroupShapes = _native.GroupShapes
LayoutPlaceholders = _native.LayoutPlaceholders
LayoutShapes = _native.LayoutShapes
MasterPlaceholders = _native.MasterPlaceholders
NotesSlidePlaceholders = _native.NotesSlidePlaceholders
NotesSlideShapes = _native.NotesSlideShapes
MasterShapes = _native.MasterShapes
SlidePlaceholders = _native.SlidePlaceholders
SlideShapes = _native.SlideShapes
BaseShapeFactory = _native.BaseShapeFactory
SlideShapeFactory = _native.SlideShapeFactory
_LayoutShapeFactory = _native._LayoutShapeFactory
_MasterShapeFactory = _native._MasterShapeFactory
_NotesSlideShapeFactory = _native._NotesSlideShapeFactory
_SlidePlaceholderFactory = _native._SlidePlaceholderFactory

__all__ = [
    "BasePlaceholders",
    "GroupShapes",
    "LayoutPlaceholders",
    "LayoutShapes",
    "MasterPlaceholders",
    "MasterShapes",
    "NotesSlidePlaceholders",
    "NotesSlideShapes",
    "SlidePlaceholders",
    "SlideShapes",
]

_native._apply_docstrings(__name__)
