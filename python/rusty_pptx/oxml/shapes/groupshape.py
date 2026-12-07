"""Custom element classes related to group shapes."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.shapes.shared import BaseShapeElement
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_GroupShape(BaseShapeElement):
    """Used for shape tree (`p:spTree`) as well as the group shape (`p:grpSp`) elements."""

    new_grpSp = classmethod(_native._ct_group_shape_new_grpsp)


__all__ = ["CT_GroupShape"]


class CT_GroupShapeNonVisual(BaseShapeElement):
    """XML element class for CT_GroupShapeNonVisual."""


class CT_GroupShapeProperties(BaseOxmlElement):
    """XML element class for CT_GroupShapeProperties."""


__all__.extend(["CT_GroupShapeNonVisual", "CT_GroupShapeProperties"])

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_GroupShape": CT_GroupShape,
    "CT_GroupShapeNonVisual": CT_GroupShapeNonVisual,
    "CT_GroupShapeProperties": CT_GroupShapeProperties,
}
