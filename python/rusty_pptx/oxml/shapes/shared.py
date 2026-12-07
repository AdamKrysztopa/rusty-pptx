"""Common shape-related oxml objects."""

from __future__ import annotations

from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class BaseShapeElement(BaseOxmlElement):
    """Provides common behavior for shape element classes like CT_Shape, CT_Picture, etc."""


__all__ = ["BaseShapeElement"]


class CT_ApplicationNonVisualDrawingProps(BaseOxmlElement):
    """XML element class for CT_ApplicationNonVisualDrawingProps."""


class CT_LineProperties(BaseOxmlElement):
    """XML element class for CT_LineProperties."""


class CT_NonVisualDrawingProps(BaseOxmlElement):
    """XML element class for CT_NonVisualDrawingProps."""


class CT_Placeholder(BaseOxmlElement):
    """XML element class for CT_Placeholder."""


class CT_Point2D(BaseOxmlElement):
    """XML element class for CT_Point2D."""


class CT_PositiveSize2D(BaseOxmlElement):
    """XML element class for CT_PositiveSize2D."""


class CT_ShapeProperties(BaseOxmlElement):
    """XML element class for CT_ShapeProperties."""


class CT_Transform2D(BaseOxmlElement):
    """XML element class for CT_Transform2D."""


__all__.extend(
    [
        "CT_ApplicationNonVisualDrawingProps",
        "CT_LineProperties",
        "CT_NonVisualDrawingProps",
        "CT_Placeholder",
        "CT_Point2D",
        "CT_PositiveSize2D",
        "CT_ShapeProperties",
        "CT_Transform2D",
    ]
)

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_ApplicationNonVisualDrawingProps": CT_ApplicationNonVisualDrawingProps,
    "CT_LineProperties": CT_LineProperties,
    "CT_NonVisualDrawingProps": CT_NonVisualDrawingProps,
    "CT_Placeholder": CT_Placeholder,
    "CT_Point2D": CT_Point2D,
    "CT_PositiveSize2D": CT_PositiveSize2D,
    "CT_ShapeProperties": CT_ShapeProperties,
    "CT_Transform2D": CT_Transform2D,
}
