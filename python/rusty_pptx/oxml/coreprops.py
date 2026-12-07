"""lxml custom element classes for core properties-related XML elements."""

from __future__ import annotations

import re

from rusty_pptx import _native
from rusty_pptx.oxml.ns import nsdecls
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_CoreProperties(BaseOxmlElement):
    """`cp:coreProperties` element.

    The root element of the Core Properties part stored as `/docProps/core.xml`. Implements many
    of the Dublin Core document metadata elements. String elements resolve to an empty string ('')
    if the element is not present in the XML. String elements are limited in length to 255 unicode
    characters.
    """

    _coreProperties_tmpl = "<cp:coreProperties {}/>\n".format(
        nsdecls("cp", "dc", "dcterms")
    )
    new_coreProperties = staticmethod(_native._ct_core_properties_new)
    _offset_pattern = re.compile(r"([+-])(\d\d):(\d\d)")
    _offset_dt = classmethod(_native._ct_core_properties_offset_dt)
    _parse_W3CDTF_to_datetime = classmethod(_native._ct_core_properties_parse_w3cdtf)


__all__ = ["CT_CoreProperties"]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_CoreProperties": CT_CoreProperties,
}
