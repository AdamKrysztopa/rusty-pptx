"""Series-related oxml objects."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_AxDataSource(BaseOxmlElement):
    """
    ``<c:cat>`` custom element class used in category charts to specify
    category labels and hierarchy.
    """


CT_DPt = _native.CT_DPt


class CT_Lvl(BaseOxmlElement):
    """
    ``<c:lvl>`` custom element class used in multi-level categories to
    specify a level of hierarchy.
    """


class CT_NumDataSource(BaseOxmlElement):
    """
    ``<c:yVal>`` custom element class used in XY and bubble charts, and
    perhaps others.
    """


class CT_SeriesComposite(BaseOxmlElement):
    """
    ``<c:ser>`` custom element class. Note there are several different series
    element types in the schema, such as ``CT_LineSer`` and ``CT_BarSer``,
    but they all share the same tag name. This class acts as a composite and
    depends on the caller not to do anything invalid for a series belonging
    to a particular plot type.
    """


class CT_StrVal_NumVal_Composite(BaseOxmlElement):
    """
    ``<c:pt>`` element, can be either CT_StrVal or CT_NumVal complex type.
    Using this class for both, differentiating as needed.
    """


__all__ = [
    "CT_AxDataSource",
    "CT_DPt",
    "CT_Lvl",
    "CT_NumDataSource",
    "CT_SeriesComposite",
    "CT_StrVal_NumVal_Composite",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_AxDataSource": CT_AxDataSource,
    "CT_DPt": CT_DPt,
    "CT_Lvl": CT_Lvl,
    "CT_NumDataSource": CT_NumDataSource,
    "CT_SeriesComposite": CT_SeriesComposite,
    "CT_StrVal_NumVal_Composite": CT_StrVal_NumVal_Composite,
}
