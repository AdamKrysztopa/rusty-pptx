"""lxml custom element classes for DrawingML-related XML elements."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_Blip(BaseOxmlElement):
    """<a:blip> element"""


class CT_BlipFillProperties(BaseOxmlElement):
    """Custom element class for <a:blipFill> element."""


class CT_GradientFillProperties(BaseOxmlElement):
    """`a:gradFill` custom element class."""

    new_gradFill = classmethod(_native._ct_gradient_fill_properties_new_grad_fill)


class CT_GradientStop(BaseOxmlElement):
    """`a:gs` custom element class."""


class CT_GradientStopList(BaseOxmlElement):
    """`a:gsLst` custom element class."""

    new_gsLst = classmethod(_native._ct_gradient_stop_list_new_gs_lst)


class CT_GroupFillProperties(BaseOxmlElement):
    """`a:grpFill` custom element class"""


class CT_LinearShadeProperties(BaseOxmlElement):
    """`a:lin` custom element class"""


class CT_NoFillProperties(BaseOxmlElement):
    """`a:noFill` custom element class"""


class CT_PatternFillProperties(BaseOxmlElement):
    """`a:pattFill` custom element class"""


class CT_RelativeRect(BaseOxmlElement):
    """`a:srcRect` element and perhaps others."""


class CT_SolidColorFillProperties(BaseOxmlElement):
    """`a:solidFill` custom element class."""


# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Blip": CT_Blip,
    "CT_BlipFillProperties": CT_BlipFillProperties,
    "CT_GradientFillProperties": CT_GradientFillProperties,
    "CT_GradientStop": CT_GradientStop,
    "CT_GradientStopList": CT_GradientStopList,
    "CT_GroupFillProperties": CT_GroupFillProperties,
    "CT_LinearShadeProperties": CT_LinearShadeProperties,
    "CT_NoFillProperties": CT_NoFillProperties,
    "CT_PatternFillProperties": CT_PatternFillProperties,
    "CT_RelativeRect": CT_RelativeRect,
    "CT_SolidColorFillProperties": CT_SolidColorFillProperties,
}
