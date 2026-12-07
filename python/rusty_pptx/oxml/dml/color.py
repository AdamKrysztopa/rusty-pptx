"""lxml custom element classes for DrawingML-related XML elements."""

from __future__ import annotations

from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class _BaseColorElement(BaseOxmlElement):
    """Base class for <a:srgbClr> and <a:schemeClr> elements."""


class CT_Color(BaseOxmlElement):
    """Custom element class for `a:fgClr`, `a:bgClr` and perhaps others."""


class CT_HslColor(_BaseColorElement):
    """Custom element class for <a:hslClr> element."""


class CT_Percentage(BaseOxmlElement):
    """Custom element class for <a:lumMod> and <a:lumOff> elements."""


class CT_PresetColor(_BaseColorElement):
    """Custom element class for <a:prstClr> element."""


class CT_SchemeColor(_BaseColorElement):
    """Custom element class for <a:schemeClr> element."""


class CT_ScRgbColor(_BaseColorElement):
    """Custom element class for <a:scrgbClr> element."""


class CT_SRgbColor(_BaseColorElement):
    """Custom element class for <a:srgbClr> element."""


class CT_SystemColor(_BaseColorElement):
    """Custom element class for <a:sysClr> element."""


# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Color": CT_Color,
    "CT_HslColor": CT_HslColor,
    "CT_Percentage": CT_Percentage,
    "CT_PresetColor": CT_PresetColor,
    "CT_SRgbColor": CT_SRgbColor,
    "CT_ScRgbColor": CT_ScRgbColor,
    "CT_SchemeColor": CT_SchemeColor,
    "CT_SystemColor": CT_SystemColor,
}
