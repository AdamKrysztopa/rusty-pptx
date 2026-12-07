"""serialize(parse(x)) for every registered XML part of every corpus deck must equal what
python-pptx writes for the same part, and the rebuilt package must compare equal (T05 rules)."""

from __future__ import annotations

import io
import zipfile

import pytest
from lxml import etree
from oracle.canon import compare
from oracle.canon.compare import PARSED_CONTENT_TYPES
from xmlsupport import (
    content_types,
    corpus_decks,
    member_content_type,
    native,
    oxml_parser,
    read_zip,
)

pytestmark = pytest.mark.hooks


def serialize_part_xml(data: bytes) -> bytes:
    """`pptx.opc.oxml.serialize_part_xml(parse_xml(data))`."""
    return etree.tostring(
        etree.fromstring(data, oxml_parser()), encoding="UTF-8", standalone=True
    )


@pytest.mark.parametrize("deck", corpus_decks(), ids=lambda p: p.name)
def test_round_trip_corpus(deck):
    hooks = native()
    original = deck.read_bytes()
    out = io.BytesIO()
    parsed = 0
    with read_zip(deck) as z, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as w:
        defaults, overrides = content_types(z)
        for info in z.infolist():
            data = z.read(info)
            if (
                member_content_type(info.filename, defaults, overrides)
                in PARSED_CONTENT_TYPES
            ):
                ours = hooks._xml_roundtrip(data)
                assert ours == serialize_part_xml(data), info.filename
                data = ours
                parsed += 1
            w.writestr(info.filename, data)
    assert parsed > 0
    assert compare(original, out.getvalue()) == []
