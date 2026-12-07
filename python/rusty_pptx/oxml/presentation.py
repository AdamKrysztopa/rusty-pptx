"""Presentation XML element classes."""

from rusty_pptx.oxml.xmlchemy import BaseOxmlElement

__all__ = []


class CT_Presentation(BaseOxmlElement):
    """XML element class for CT_Presentation."""


class CT_SlideId(BaseOxmlElement):
    """XML element class for CT_SlideId."""


class CT_SlideIdList(BaseOxmlElement):
    """XML element class for CT_SlideIdList."""


class CT_SlideMasterIdList(BaseOxmlElement):
    """XML element class for CT_SlideMasterIdList."""


class CT_SlideMasterIdListEntry(BaseOxmlElement):
    """XML element class for CT_SlideMasterIdListEntry."""


class CT_SlideSize(BaseOxmlElement):
    """XML element class for CT_SlideSize."""


__all__.extend(
    [
        "CT_Presentation",
        "CT_SlideId",
        "CT_SlideIdList",
        "CT_SlideMasterIdList",
        "CT_SlideMasterIdListEntry",
        "CT_SlideSize",
    ]
)

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Presentation": CT_Presentation,
    "CT_SlideId": CT_SlideId,
    "CT_SlideIdList": CT_SlideIdList,
    "CT_SlideMasterIdList": CT_SlideMasterIdList,
    "CT_SlideMasterIdListEntry": CT_SlideMasterIdListEntry,
    "CT_SlideSize": CT_SlideSize,
}
