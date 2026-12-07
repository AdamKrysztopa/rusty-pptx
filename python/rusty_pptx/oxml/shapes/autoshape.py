"""Custom element classes for auto-shape-related elements like `<a:prstGeom>`."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.shapes.shared import BaseShapeElement
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_Shape(BaseShapeElement):
    """`p:sp` custom element class."""

    new_autoshape_sp = staticmethod(_native._ct_shape_new_autoshape_sp)
    new_freeform_sp = staticmethod(_native._ct_shape_new_freeform_sp)
    new_placeholder_sp = staticmethod(_native._ct_shape_new_placeholder_sp)
    new_textbox_sp = staticmethod(_native._ct_shape_new_textbox_sp)
    _textbox_sp_tmpl = staticmethod(_native._ct_shape_textbox_sp_tmpl)


class CT_PresetGeometry2D(BaseOxmlElement):
    """`a:prstGeom` custom element class."""


__all__ = ["CT_PresetGeometry2D", "CT_Shape"]


class CT_AdjPoint2D(BaseOxmlElement):
    """XML element class for CT_AdjPoint2D."""


class CT_CustomGeometry2D(BaseOxmlElement):
    """XML element class for CT_CustomGeometry2D."""


class CT_GeomGuide(BaseOxmlElement):
    """XML element class for CT_GeomGuide."""


class CT_GeomGuideList(BaseOxmlElement):
    """XML element class for CT_GeomGuideList."""


class CT_NonVisualDrawingShapeProps(BaseShapeElement):
    """XML element class for CT_NonVisualDrawingShapeProps."""


class CT_Path2D(BaseOxmlElement):
    """XML element class for CT_Path2D."""


class CT_Path2DClose(BaseOxmlElement):
    """XML element class for CT_Path2DClose."""


class CT_Path2DLineTo(BaseOxmlElement):
    """XML element class for CT_Path2DLineTo."""


class CT_Path2DList(BaseOxmlElement):
    """XML element class for CT_Path2DList."""


class CT_Path2DMoveTo(BaseOxmlElement):
    """XML element class for CT_Path2DMoveTo."""


class CT_ShapeNonVisual(BaseShapeElement):
    """XML element class for CT_ShapeNonVisual."""


__all__.extend(
    [
        "CT_AdjPoint2D",
        "CT_CustomGeometry2D",
        "CT_GeomGuide",
        "CT_GeomGuideList",
        "CT_NonVisualDrawingShapeProps",
        "CT_Path2D",
        "CT_Path2DClose",
        "CT_Path2DLineTo",
        "CT_Path2DList",
        "CT_Path2DMoveTo",
        "CT_ShapeNonVisual",
    ]
)

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_AdjPoint2D": CT_AdjPoint2D,
    "CT_CustomGeometry2D": CT_CustomGeometry2D,
    "CT_GeomGuide": CT_GeomGuide,
    "CT_GeomGuideList": CT_GeomGuideList,
    "CT_NonVisualDrawingShapeProps": CT_NonVisualDrawingShapeProps,
    "CT_Path2D": CT_Path2D,
    "CT_Path2DClose": CT_Path2DClose,
    "CT_Path2DLineTo": CT_Path2DLineTo,
    "CT_Path2DList": CT_Path2DList,
    "CT_Path2DMoveTo": CT_Path2DMoveTo,
    "CT_PresetGeometry2D": CT_PresetGeometry2D,
    "CT_Shape": CT_Shape,
    "CT_ShapeNonVisual": CT_ShapeNonVisual,
}
