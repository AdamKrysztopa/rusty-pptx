from __future__ import annotations

from rusty_pptx import _native

PlaceholderGraphicFrame = _native.PlaceholderGraphicFrame
_InheritsDimensions = _native._InheritsDimensions
_BaseSlidePlaceholder = _native._BaseSlidePlaceholder
BasePlaceholder = _native.BasePlaceholder
LayoutPlaceholder = _native.LayoutPlaceholder
NotesSlidePlaceholder = _native.NotesSlidePlaceholder
PicturePlaceholder = _native.PicturePlaceholder
ChartPlaceholder = _native.ChartPlaceholder
PlaceholderPicture = _native.PlaceholderPicture
TablePlaceholder = _native.TablePlaceholder


class MasterPlaceholder(BasePlaceholder):
    pass


class SlidePlaceholder(_BaseSlidePlaceholder):
    pass


__all__ = [
    "BasePlaceholder",
    "ChartPlaceholder",
    "LayoutPlaceholder",
    "MasterPlaceholder",
    "NotesSlidePlaceholder",
    "PicturePlaceholder",
    "PlaceholderGraphicFrame",
    "PlaceholderPicture",
    "SlidePlaceholder",
    "TablePlaceholder",
]

_native._apply_docstrings(__name__)
