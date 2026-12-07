"""Slide-related custom element classes, including those for masters."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class _BaseSlideElement(BaseOxmlElement):
    """Common base for slide, layout and master elements."""


class CT_Slide(_BaseSlideElement):
    """`p:sld` element, root element of a slide part (XML document)."""

    new = classmethod(_native._ct_slide_new)
    _sld_xml = staticmethod(_native._ct_slide_sld_xml)
    _childTnLst_timing_xml = staticmethod(_native._ct_slide_child_tn_lst_timing_xml)


class CT_NotesMaster(_BaseSlideElement):
    """`p:notesMaster` element, root of a notes master part."""

    new_default = classmethod(_native._ct_notes_master_new_default)


class CT_NotesSlide(_BaseSlideElement):
    """`p:notes` element, root of a notes slide part."""

    new = classmethod(_native._ct_notes_slide_new)


class CT_Background(BaseOxmlElement):
    """`p:bg` element."""


class CT_BackgroundProperties(BaseOxmlElement):
    """`p:bgPr` element."""


__all__ = [
    "CT_Background",
    "CT_BackgroundProperties",
    "CT_NotesMaster",
    "CT_NotesSlide",
    "CT_Slide",
]


class CT_CommonSlideData(BaseOxmlElement):
    """XML element class for CT_CommonSlideData."""


class CT_SlideLayout(_BaseSlideElement):
    """XML element class for CT_SlideLayout."""


class CT_SlideLayoutIdList(BaseOxmlElement):
    """XML element class for CT_SlideLayoutIdList."""


class CT_SlideLayoutIdListEntry(BaseOxmlElement):
    """XML element class for CT_SlideLayoutIdListEntry."""


class CT_SlideMaster(_BaseSlideElement):
    """XML element class for CT_SlideMaster."""


class CT_SlideTiming(BaseOxmlElement):
    """XML element class for CT_SlideTiming."""


class CT_TLMediaNodeVideo(BaseOxmlElement):
    """XML element class for CT_TLMediaNodeVideo."""


class CT_TimeNodeList(BaseOxmlElement):
    """XML element class for CT_TimeNodeList."""


__all__.extend(
    [
        "CT_CommonSlideData",
        "CT_SlideLayout",
        "CT_SlideLayoutIdList",
        "CT_SlideLayoutIdListEntry",
        "CT_SlideMaster",
        "CT_SlideTiming",
        "CT_TLMediaNodeVideo",
        "CT_TimeNodeList",
    ]
)

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Background": CT_Background,
    "CT_BackgroundProperties": CT_BackgroundProperties,
    "CT_CommonSlideData": CT_CommonSlideData,
    "CT_NotesMaster": CT_NotesMaster,
    "CT_NotesSlide": CT_NotesSlide,
    "CT_Slide": CT_Slide,
    "CT_SlideLayout": CT_SlideLayout,
    "CT_SlideLayoutIdList": CT_SlideLayoutIdList,
    "CT_SlideLayoutIdListEntry": CT_SlideLayoutIdListEntry,
    "CT_SlideMaster": CT_SlideMaster,
    "CT_SlideTiming": CT_SlideTiming,
    "CT_TLMediaNodeVideo": CT_TLMediaNodeVideo,
    "CT_TimeNodeList": CT_TimeNodeList,
}
