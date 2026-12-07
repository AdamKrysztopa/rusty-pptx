"""Base and meta classes enabling declarative definition of custom element classes."""

from __future__ import annotations

import re

from rusty_pptx import _native
from rusty_pptx._native import BaseOxmlElement, OxmlElement


class XmlString(str):
    """Provides string comparison override suitable for serialized XML; useful for tests."""

    # '    <w:xyz xmlns:a="http://ns/decl/a" attr_name="val">text</w:xyz>'
    # |          |                                          ||           |
    # +----------+------------------------------------------++-----------+
    #  front      attrs                                     | text
    #                                                     close

    _xml_elm_line_patt = re.compile(r"( *</?[\w:]+)(.*?)(/?>)([^<]*</[\w:]+>)?")

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, str):
            return False
        lines = self.splitlines()
        lines_other = other.splitlines()
        if len(lines) != len(lines_other):
            return False
        for line, line_other in zip(lines, lines_other):
            if not self._eq_elm_strs(line, line_other):
                return False
        return True

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)

    def _attr_seq(self, attrs: str) -> list[str]:
        """Return a sequence of attribute strings parsed from *attrs*.

        Each attribute string is stripped of whitespace on both ends.
        """
        attrs = attrs.strip()
        attr_lst = attrs.split()
        return sorted(attr_lst)

    def _eq_elm_strs(self, line: str, line_2: str) -> bool:
        """True if the element in `line_2` is XML-equivalent to the element in `line`.

        In particular, the order of attributes in XML is not significant.
        """
        front, attrs, close, text = self._parse_line(line)
        front_2, attrs_2, close_2, text_2 = self._parse_line(line_2)
        if front != front_2:
            return False
        if self._attr_seq(attrs) != self._attr_seq(attrs_2):
            return False
        if close != close_2:
            return False
        if text != text_2:
            return False
        return True

    def _parse_line(self, line: str):
        """Return front, attrs, close, text 4-tuple result of parsing XML element string `line`."""
        match = self._xml_elm_line_patt.match(line)
        if match is None:
            raise ValueError("`line` does not match pattern for an XML element")
        front, attrs, close, text = [match.group(n) for n in range(1, 5)]
        return front, attrs, close, text


class _ElementUnicodeResult(str):
    __module__ = "lxml.etree"
    __slots__ = ("_state",)
    __new__ = _native._smart_new
    getparent = _native._SmartParentDescriptor()
    is_attribute = property(_native._smart_is_attribute)
    is_text = property(_native._smart_is_text)
    is_tail = property(_native._smart_is_tail)
    attrname = property(_native._smart_attrname)
    __reduce_ex__ = _native._SmartMethodDescriptor("reduce_ex")
    __getattr__ = _native._SmartMethodDescriptor("getattr")
    __setattr__ = _native._SmartMethodDescriptor("setattr")
    __delattr__ = _native._SmartMethodDescriptor("delattr")


_native._smart_seal(_ElementUnicodeResult)

__all__ = ["BaseOxmlElement", "OxmlElement", "XmlString"]

_native._apply_docstrings(__name__)
