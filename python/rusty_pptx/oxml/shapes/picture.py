"""lxml custom element classes for picture-related XML elements."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.shapes.shared import BaseShapeElement
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_Picture(BaseShapeElement):
    """`p:pic` element.

    Represents a picture shape (an image placement on a slide).
    """

    new_ph_pic = classmethod(_native._ct_picture_new_ph_pic)
    new_pic = classmethod(_native._ct_picture_new_pic)
    new_video_pic = classmethod(_native._ct_picture_new_video_pic)
    _pic_ph_tmpl = classmethod(_native._ct_picture_pic_ph_tmpl)
    _pic_tmpl = classmethod(_native._ct_picture_pic_tmpl)
    _pic_video_tmpl = classmethod(_native._ct_picture_pic_video_tmpl)


class CT_PictureNonVisual(BaseOxmlElement):
    """``<p:nvPicPr>`` element, containing non-visual properties for a picture shape."""


__all__ = ["CT_Picture", "CT_PictureNonVisual"]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Picture": CT_Picture,
    "CT_PictureNonVisual": CT_PictureNonVisual,
}
