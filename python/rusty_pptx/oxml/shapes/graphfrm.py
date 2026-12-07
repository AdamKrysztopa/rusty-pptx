"""Custom element classes for graphic-frame-related XML elements"""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.shapes.shared import BaseShapeElement
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_GraphicalObject(BaseOxmlElement):
    """`a:graphic` element."""


class CT_GraphicalObjectData(BaseShapeElement):
    """`p:graphicData` element."""


class CT_GraphicalObjectFrame(BaseShapeElement):
    """`p:graphicFrame` element."""

    new_chart_graphicFrame = classmethod(
        _native._ct_graphical_object_frame_new_chart_graphic_frame
    )
    new_graphicFrame = classmethod(_native._ct_graphical_object_frame_new_graphic_frame)
    new_ole_object_graphicFrame = classmethod(
        _native._ct_graphical_object_frame_new_ole_object_graphic_frame
    )
    new_table_graphicFrame = classmethod(
        _native._ct_graphical_object_frame_new_table_graphic_frame
    )


class CT_GraphicalObjectFrameNonVisual(BaseOxmlElement):
    """`p:nvGraphicFramePr` element."""


class CT_OleObject(BaseOxmlElement):
    """`p:oleObj` element, container for an OLE object (e.g. Excel file)."""


__all__ = [
    "CT_GraphicalObject",
    "CT_GraphicalObjectData",
    "CT_GraphicalObjectFrame",
    "CT_GraphicalObjectFrameNonVisual",
    "CT_OleObject",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_GraphicalObject": CT_GraphicalObject,
    "CT_GraphicalObjectData": CT_GraphicalObjectData,
    "CT_GraphicalObjectFrame": CT_GraphicalObjectFrame,
    "CT_GraphicalObjectFrameNonVisual": CT_GraphicalObjectFrameNonVisual,
    "CT_OleObject": CT_OleObject,
}
