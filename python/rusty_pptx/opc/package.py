from __future__ import annotations

from typing import Mapping  # noqa: UP035

from rusty_pptx import _native
from rusty_pptx._native import (
    OpcPackage,
    Part,
    XmlPart,
    _ContentTypeMap,
    _PackageLoader,
    _RelatableMixin,
    _Relationship,
)

PartFactory = _native._PartFactory
PartFactory.part_type_for = {}
PartFactory.__annotations__ = {"part_type_for": "dict[str, type[Part]]"}


from rusty_pptx.util import lazyproperty

_RelatableMixin._rels = lazyproperty(_native._relatable_mixin_rels)
OpcPackage._rels = lazyproperty(_native._opc_package_rels)
Part.content_type = lazyproperty(_native._part_content_type)
Part.package = lazyproperty(_native._part_package)
Part.rels = lazyproperty(_native._part_rels)
Part._rels = lazyproperty(_native._part_rels_private)
_Relationship.is_external = lazyproperty(_native._relationship_is_external)
_Relationship.reltype = lazyproperty(_native._relationship_reltype)
_Relationship.rId = lazyproperty(_native._relationship_rid)
_Relationship.target_part = lazyproperty(_native._relationship_target_part)
_Relationship.target_partname = lazyproperty(_native._relationship_target_partname)
_Relationship.target_ref = lazyproperty(_native._relationship_target_ref)

_PackageLoader._package_reader = lazyproperty(_native._package_loader_package_reader)
_PackageLoader._content_types = lazyproperty(_native._package_loader_content_types)
_PackageLoader._xml_rels = lazyproperty(_native._package_loader_xml_rels)
_PackageLoader._parts = lazyproperty(_native._package_loader_parts)

_Relationships = _native._Relationships
# upstream's base is `Mapping[str, "_Relationship"]`, which the extension cannot name while it loads.
_Relationships.__orig_bases__ = (Mapping[str, "_Relationship"],)
_Relationships._rels = lazyproperty(_native._relationships_rels)


__all__ = [
    "OpcPackage",
    "Part",
    "PartFactory",
    "XmlPart",
    "_ContentTypeMap",
    "_PackageLoader",
    "_RelatableMixin",
    "_Relationship",
    "_Relationships",
]

_native._apply_docstrings(__name__)
