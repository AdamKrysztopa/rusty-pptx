"""Invalid sequences beyond the first piece of a converted document.

libxml2 reads memory input 4000 bytes at a time and converts each piece only when the parser
gets within 250 bytes of the end of what it has. An invalid sequence in a later piece is an
error at that moment, not at the encoding switch, and no error at all if the parser stops
before it: after an earlier error, trailing content is not read.
"""

from __future__ import annotations

import pytest
from test_charset_tails import CLEAN, ERRED, _lxml, _native
from xmlsupport import native

pytestmark = pytest.mark.hooks

# label (None: autodetected), codec of the document, BOM, an invalid sequence, a wide character
SPECS = [
    ("BIG5", "big5", b"", b"\x81\x20", "中"),
    ("CP1252", "cp1252", b"", b"\x81", "é"),
    ("SHIFT_JIS", "shift_jis", b"", b"\xeb\x20", "日"),
    ("ISO-2022-JP", "ascii", b"", b"\x80", "x"),
    ("EUC-JP", "euc_jp", b"", b"\x8f\x20", "日"),
    ("EUC-KR", "euc_kr", b"", b"\xb0\xa1\xa0", "한"),
    ("JOHAB", "johab", b"", b"\x80", "한"),
    ("HZ", "hz", b"", b"~x", "中"),
    ("UTF-7", "utf_7", b"", b"\x80", "é"),
    ("ISO-2022-JP-2", "iso2022_jp_2", b"", b"\x80", "日"),
    ("GB18030", "gb18030", b"", b"\x81\x30\xff", "\U00020000"),
    ("UTF-16LE", "utf-16-le", b"", b"\x00\xdc", "\U0001f600"),
    ("UTF-16BE", "utf-16-be", b"", b"\xdc\x00", "é"),
    ("UTF-16", "utf-16-le", b"\xff\xfe", b"\x00\xdc", "中"),
    (None, "utf-16-le", b"\xff\xfe", b"\x00\xdc", "中"),
    (None, "utf-16-be", b"\xfe\xff", b"\xdc\x00", "é"),
    (None, "utf-16-le", b"", b"\x00\xdc", "é"),
    ("UCS-4LE", "utf-32-le", b"", b"\xff\xff\xff\xff", "é"),
    ("UTF-32BE", "utf-32-be", b"", b"\xff\xff\xff\xff", "中"),
    (None, "utf-32-be", b"", b"\xff\xff\xff\xff", "中"),
]
IDS = [f"{s[0] or 'auto'}-{s[1]}" for s in SPECS]

# what comes before the filler, the filler, and what follows the invalid sequence
SHAPES = [
    (ERRED + "x", " ", ""),
    (ERRED, " ", ""),
    (CLEAN, " ", ""),
    (CLEAN + "x", " ", ""),
    ("<r>", "t", "</r>"),
    ("<r>", " ", "</r>"),
    ("<r/><!--", "c", "-->"),
    ("<r a='", "v", "'/>"),
    ("<r><?p ", "d", "?></r>"),
    ("<r>", "t", ""),
    ("<r><p:s/>", "t", ""),
]


def _head(label):
    return f"<?xml version='1.0' encoding='{label}'?>" if label else ""


def _sized(spec, pre, fill, post, total):
    label, codec, bom, bad, _ = spec
    width = len("a".encode(codec))
    fixed = bom + (_head(label) + pre).encode(codec) + bad + post.encode(codec)
    n = (total - len(fixed)) // width
    text = _head(label) + pre + fill * max(n, 0)
    return bom + text.encode(codec) + bad + post.encode(codec)


def _differences(cases):
    check = native()._xml_roundtrip
    return [
        (len(data), theirs, ours)
        for data in cases
        if (ours := _native(check, data)) != (theirs := _lxml(data))
    ]


@pytest.mark.parametrize("spec", SPECS, ids=IDS)
def test_invalid_sequence_around_a_piece_boundary(spec):
    cases = [
        _sized(spec, pre, fill, post, total)
        for boundary in (4000, 8000, 12000)
        for total in range(boundary - 5, boundary + 8)
        for pre, fill, post in SHAPES
    ]
    assert not _differences(cases)


@pytest.mark.parametrize("spec", SPECS, ids=IDS)
def test_trailing_content_near_the_converted_end(spec):
    label, codec, bom, bad, _ = spec
    width = len("a".encode(codec))
    cases = []
    for distance in [1, 2, 100, *range(244, 257), 600]:
        for pre in (ERRED, CLEAN):
            fixed = bom + (_head(label) + pre).encode(codec)
            n = (4000 - distance * width - len(fixed)) // width
            body = pre + " " * n + "x" + " " * (distance + 40)
            cases.append(bom + (_head(label) + body).encode(codec) + bad)
    assert not _differences(cases)


@pytest.mark.parametrize("spec", SPECS, ids=IDS)
def test_output_larger_than_the_switch_converts(spec):
    label, codec, bom, bad, wide = spec
    cases = []
    for count in [*range(1325, 1340), *range(1990, 2000), 2667, 3990]:
        for pre, post in [
            ("<r>", "</r>"),
            (ERRED + "x", ""),
            (ERRED, ""),
            ("<r/><!--", "-->"),
        ]:
            for gap in ("", " " * 300):
                text = _head(label) + pre + wide * count + gap
                cases.append(bom + text.encode(codec) + bad + post.encode(codec))
    assert not _differences(cases)


def test_declaration_longer_than_a_piece():
    cases = []
    for blanks in (4100, 8100):
        head = "<?xml version='1.0'" + " " * blanks + "encoding='BIG5'?>"
        for gap in (10, 5000, 9000):
            cases.append((head + ERRED + "x" + " " * gap).encode() + b"\x81\x20")
            cases.append((head + "<r>" + " " * gap).encode() + b"\x81\x20</r>")
    assert not _differences(cases)


BIG5 = b"<?xml version='1.0' encoding='BIG5'?>"
INVALID = "Invalid bytes in character encoding"


def test_error_at_the_point_where_more_is_converted():
    blanks = b" " * 3696
    data = BIG5 + b"<r>" + blanks + b"<x:y xmlns:x=''/>" + b" " * 300 + b"\x81\x20</r>"
    theirs = _lxml(data)
    assert theirs == ("xmlns:x: Empty XML namespace is not allowed", 1, 3752)
    assert _native(native()._xml_roundtrip, data) == theirs


@pytest.mark.parametrize(
    "body",
    [
        b"<r><!--" + b"-x" * 1977 + b"-->" + b" " * 3000,
        b"<r><!--" + b"c" * 3745 + b"-->" + b" " * 3000,
        b"<r><![CDATA[" + b"d" * 3745 + b"]]>" + b" " * 3000,
        b"<r><![CDATA[" + b"]" * 3700 + b"]]>" + b" " * 3000,
        b"<r><?p " + b"d" * 3800 + b"?>" + b" " * 3000,
    ],
    ids=["hyphens", "comment", "cdata", "brackets", "pi"],
)
def test_long_constructs_crossing_the_converted_end(body):
    data = BIG5 + body + b"\x81\x20</r>"
    theirs, ours = _lxml(data), _native(native()._xml_roundtrip, data)
    assert ours[:2] == theirs[:2] == (INVALID, 1)
    assert abs(ours[2] - theirs[2]) <= 2


DENSE = ["<a/>", "<a>t</a>", "<a b='c'>text</a>\n", "<!--c-->", "&#65;", "<a><b/></a>t"]


def test_divergence_position_of_late_conversion_errors():
    """DIV-008: the column, and near another error the message, of a late conversion error."""
    check = native()._xml_roundtrip
    off = 0
    for spec in SPECS:
        label, codec, bom, bad, _ = spec
        for unit in DENSE:
            for total in (4002, 4100, 4300, 8200):
                for pre in ("<r>", "<r><p:s/>"):
                    n = total // len(unit.encode(codec))
                    text = _head(label) + pre + unit * n
                    data = (
                        bom + text.encode(codec) + bad + (unit + "</r>").encode(codec)
                    )
                    theirs, ours = _lxml(data), _native(check, data)
                    assert isinstance(theirs, tuple) and isinstance(ours, tuple)
                    assert ours[:2] == theirs[:2] and abs(ours[2] - theirs[2]) <= 250
                    off += ours != theirs
    assert off
    data = BIG5 + b"<r>" + b"<a/>" * 1000 + b"\x81\x20</r>"
    assert _lxml(data) == (INVALID, 1, 3753)
    assert _native(check, data) == (INVALID, 1, 3752)
    # another error within 250 bytes of the converted end can come first on either side
    data = (
        BIG5 + b"<r>" + b" " * 3701 + b"<e>&undef;</e>" + b" " * 300 + b"\x81\x20</r>"
    )
    assert _lxml(data) == ("Entity 'undef' not defined", 1, 3752)
    assert _native(check, data) == (INVALID, 1, 3752)
