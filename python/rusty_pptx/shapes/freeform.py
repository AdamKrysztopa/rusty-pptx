from __future__ import annotations

from typing import Sequence  # noqa: UP035

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

CT_DrawingOperation = "CT_Path2DClose | CT_Path2DLineTo | CT_Path2DMoveTo"
DrawingOperation = "_LineSegment | _MoveTo | _Close"

_members = vars(_native._FreeformBuilderMembers)


class FreeformBuilder(Sequence[DrawingOperation]):
    __init__ = _members["__init__"]
    __getitem__ = _members["__getitem__"]
    __iter__ = _members["__iter__"]
    __len__ = _members["__len__"]
    new = _members["new"]
    add_line_segments = _members["add_line_segments"]
    convert_to_shape = _members["convert_to_shape"]
    move_to = _members["move_to"]
    shape_offset_x = _members["shape_offset_x"]
    shape_offset_y = _members["shape_offset_y"]
    _add_close = _members["_add_close"]
    _add_freeform_sp = _members["_add_freeform_sp"]
    _add_line_segment = _members["_add_line_segment"]
    _drawing_operations = lazyproperty(_native._freeform_builder_drawing_operations)
    _dx = _members["_dx"]
    _dy = _members["_dy"]
    _height = _members["_height"]
    _left = _members["_left"]
    _local_to_shape = _members["_local_to_shape"]
    _start_path = _members["_start_path"]
    _top = _members["_top"]
    _width = _members["_width"]


_BaseDrawingOperation = _native._BaseDrawingOperation
_Close = _native._Close
_LineSegment = _native._LineSegment
_MoveTo = _native._MoveTo
del _members

_native._apply_docstrings(__name__)
