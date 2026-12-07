from __future__ import annotations

from rusty_pptx import _native

TextFitter = _native.TextFitter
_BinarySearchTree = _native._BinarySearchTree
_LineSource = _native._LineSource
_Line = _native._Line
_Fonts = _native._Fonts
_Fonts.fonts = {}
_rendered_size = _native._rendered_size

_native._apply_docstrings(__name__)
