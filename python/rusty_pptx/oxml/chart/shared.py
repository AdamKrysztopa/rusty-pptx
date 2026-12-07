"""Shared oxml objects for charts."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_Boolean(BaseOxmlElement):
    """Common complex type used for elements having a True/False value."""


class CT_Boolean_Explicit(BaseOxmlElement):
    """
    Always spells out the `val` attribute, e.g. `val=1`.

    At least one boolean element is improperly interpreted by one or more
    versions of PowerPoint. The `c:overlay` element is interpreted as |False|
    when no `val` attribute is present, contrary to the behavior described in
    the schema. A remedy for this is to interpret a missing `val` attribute
    as |True| (consistent with the spec), but always write the attribute
    whenever there is occasion for changing the element.
    """


class CT_Double(BaseOxmlElement):
    """Used for floating point values."""


class CT_Layout(BaseOxmlElement):
    """``<c:layout>`` custom element class"""


class CT_LayoutMode(BaseOxmlElement):
    """
    Used for ``<c:xMode>``, ``<c:yMode>``, ``<c:wMode>``, and ``<c:hMode>``
    child elements of CT_ManualLayout.
    """


class CT_ManualLayout(BaseOxmlElement):
    """``<c:manualLayout>`` custom element class"""


class CT_NumFmt(BaseOxmlElement):
    """
    ``<c:numFmt>`` element specifying the formatting for number labels on a
    tick mark or data point.
    """


class CT_Title(BaseOxmlElement):
    """`c:title` custom element class."""

    new_title = staticmethod(_native._ct_title_new_title)


class CT_Tx(BaseOxmlElement):
    """
    ``<c:tx>`` element containing the text for a label on a data point or
    other chart item.
    """


class CT_UnsignedInt(BaseOxmlElement):
    """``<c:idx>`` element and others."""


__all__ = [
    "CT_Boolean",
    "CT_Boolean_Explicit",
    "CT_Double",
    "CT_Layout",
    "CT_LayoutMode",
    "CT_ManualLayout",
    "CT_NumFmt",
    "CT_Title",
    "CT_Tx",
    "CT_UnsignedInt",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Boolean": CT_Boolean,
    "CT_Boolean_Explicit": CT_Boolean_Explicit,
    "CT_Double": CT_Double,
    "CT_Layout": CT_Layout,
    "CT_LayoutMode": CT_LayoutMode,
    "CT_ManualLayout": CT_ManualLayout,
    "CT_NumFmt": CT_NumFmt,
    "CT_Title": CT_Title,
    "CT_Tx": CT_Tx,
    "CT_UnsignedInt": CT_UnsignedInt,
}
