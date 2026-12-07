"""Custom element classes for package-related XML such as `[Content_Types].xml`."""

from __future__ import annotations

from rusty_pptx._native import serialize_part_xml
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_Default(BaseOxmlElement):
    """`<Default>` element, specifying the default content type to be applied to a part."""


class CT_Override(BaseOxmlElement):
    """`<Override>` element, specifying the content type to be applied for a part."""


class CT_Relationship(BaseOxmlElement):
    """`<Relationship>` element, representing a single relationship."""


class CT_Relationships(BaseOxmlElement):
    """`<Relationships>` element, the root element in a .rels file."""


class CT_Types(BaseOxmlElement):
    """`<Types>` element, the container element for Default and Override elements."""


__all__ = [
    "CT_Default",
    "CT_Override",
    "CT_Relationship",
    "CT_Relationships",
    "CT_Types",
    "serialize_part_xml",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Default": CT_Default,
    "CT_Override": CT_Override,
    "CT_Relationship": CT_Relationship,
    "CT_Relationships": CT_Relationships,
    "CT_Types": CT_Types,
}
