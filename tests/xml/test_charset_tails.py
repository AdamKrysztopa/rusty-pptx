"""Byte sequences at the end of, and inside, documents in multi-byte and wide encodings.

iconv tells an invalid sequence (rejected when libxml2 switches encoding) from an incomplete
one (reported only when a clean document is flushed at its end) from one that decodes to
something XML does not allow (an ordinary parse error, or nothing if never read). The sweep
compares verdict, message, position and output with lxml for every short tail.

`RUSTY_PPTX_TAIL_SWEEP=full` widens the three-byte tails from a sample to every third byte.
"""

from __future__ import annotations

import os
import re

import pytest
from lxml import etree
from xmlsupport import REPO, native, oxml_parser

pytestmark = pytest.mark.hooks

ERRED = "<r><p:s/><b xml:space='z'/></r>"
CLEAN = "<r/>"
FULL = os.environ.get("RUSTY_PPTX_TAIL_SWEEP") == "full"

_PARSER = oxml_parser()
_POSITION = re.compile(r", line \d+, column \d+$")


def _lxml(data: bytes):
    try:
        root = etree.fromstring(data, _PARSER)
    except etree.XMLSyntaxError as e:
        return (_POSITION.sub("", e.msg), *e.position)
    return etree.tostring(root, encoding="UTF-8", standalone=True)


def _native(check, data: bytes):
    try:
        return check(data)
    except SyntaxError as e:
        return (e.args[0], e.lineno, e.offset)


def _labels():
    src = (REPO / "crates/rusty-pptx-core/src/xml/charsets.rs").read_text()
    return re.findall(
        r'^    \("([^"]+)", Charset::(\w+)(?:\(([^)]*)\))?\),$', src, re.MULTILINE
    )


WIDE_KINDS = {
    "Utf16Bom",
    "Utf16Be",
    "Utf16Le",
    "Ucs4Be",
    "Ucs4Le",
    "Utf32Be",
    "Utf32Le",
}


def _cjk_labels() -> list[str]:
    """One label per distinct decoder: aliases share generated tables."""
    seen = {}
    for label, kind, args in _labels():
        if kind not in WIDE_KINDS and kind not in ("Table", "Utf8"):
            seen.setdefault((kind, args), label)
    return sorted(seen.values())


_EDGES = [0x00, 0x1B, 0x20, 0x2F, 0x30, 0x39, 0x3A, 0x40, 0x5C, 0x7E, 0x7F]
_EDGES += [0x80, 0x81, 0x8E, 0x8F, 0xA0, 0xA1, 0xDF, 0xE0, 0xFC, 0xFD, 0xFE, 0xFF]


def _tails():
    for a in range(256):
        yield bytes([a])
    for a in range(256):
        for b in range(256):
            yield bytes([a, b])
    thirds = range(256) if FULL else _EDGES
    for a in [0x1B, *range(0x80, 0x100)]:
        for b in _EDGES + ([] if not FULL else [0x24, 0x28, 0x31, 0x35, 0xB0, 0xC8]):
            for c in thirds:
                yield bytes([a, b, c])


def _mismatches(cases):
    check = native()._xml_roundtrip
    n = 0
    bad = []
    for data in cases:
        n += 1
        ours, theirs = _native(check, data), _lxml(data)
        if ours != theirs:
            bad.append((data, theirs, ours))
    return n, bad


def _report(n, bad):
    lines = [f"{len(bad)} of {n} cases differ from lxml"]
    for data, theirs, ours in bad[:12]:
        lines.append(
            f"  {data[-48:]!r}\n    lxml   {theirs!r:.120}\n    native {ours!r:.120}"
        )
    return "\n".join(lines)


@pytest.mark.parametrize("label", _cjk_labels())
@pytest.mark.parametrize("body", [ERRED, CLEAN], ids=["after-error", "clean"])
def test_cjk_tail_sweep(label, body):
    head = f"<?xml version='1.0' encoding='{label}'?>{body}".encode()
    n, bad = _mismatches(head + tail for tail in _tails())
    assert not bad, _report(n, bad)


@pytest.mark.parametrize("label", _cjk_labels())
def test_cjk_sequences_inside_the_document(label):
    head = f"<?xml version='1.0' encoding='{label}'?>".encode()
    seqs = [t for t in _tails() if len(t) < 3]
    n, bad = _mismatches(head + b"<r>" + seq + b"</r>" for seq in seqs)
    assert not bad, _report(n, bad)


def _wide_labels():
    kinds = {"Utf16Bom", "Utf16Be", "Utf16Le", "Ucs4Be", "Ucs4Le", "Utf32Be", "Utf32Le"}
    return [(label, kind) for label, kind, _ in _labels() if kind in kinds]


_WIDE_TAILS = [
    bytes(t)
    for t in [
        [0x00],
        [0xFF],
        [0x00, 0xD8],
        [0xD8, 0x00],
        [0x00, 0xDC],
        [0xDC, 0x00],
        [0x00, 0xD8, 0x00],
        [0xD8, 0x00, 0xDC],
        [0x00, 0xD8, 0x00, 0xDC],
        [0xD8, 0x00, 0xDC, 0x00],
        [0x00, 0xD8, 0x41, 0x00],
        [0xD8, 0x00, 0x00, 0x41],
        [0x00, 0x00, 0x11, 0x00],
        [0x00, 0x11, 0x00, 0x00],
        [0xFF, 0xFF, 0xFF, 0xFF],
        [0x20, 0x00, 0x00, 0x00, 0x00, 0xD8],
        [0x00, 0x00, 0x00, 0x20, 0xD8, 0x00],
    ]
]
_WIDE_BODIES = [
    ERRED,
    CLEAN,
    "<r>\U0001f600<p:s/><b xml:space='z'/></r>",
    "<r>\U0001f600</r>",
]


def _wide_cases():
    for label, kind in _wide_labels():
        little = kind.endswith("Le") or kind == "Utf16Bom"
        wide = "utf-32" if kind.startswith(("Ucs4", "Utf32")) else "utf-16"
        codec = f"{wide}-{'le' if little else 'be'}"
        for body in _WIDE_BODIES:
            text = f"<?xml version='1.0' encoding='{label}'?>{body}"
            for tail in _WIDE_TAILS:
                yield text.encode(codec) + tail
    for bom, codec in [
        (b"\xff\xfe", "utf-16-le"),
        (b"\xfe\xff", "utf-16-be"),
        (b"", "utf-16-le"),
        (b"", "utf-16-be"),
        (b"", "utf-32-le"),
        (b"", "utf-32-be"),
    ]:
        for body in _WIDE_BODIES:
            for decl in ("", "<?xml version='1.0'?>"):
                for tail in _WIDE_TAILS:
                    yield bom + (decl + body).encode(codec) + tail


def test_wide_tail_sweep():
    n, bad = _mismatches(_wide_cases())
    assert not bad, _report(n, bad)


@pytest.mark.parametrize(
    "data",
    [
        b"<?xml version='1.0' encoding='BIG5'?>" + ERRED.encode() + b"\x81",
        b"<?xml version='1.0' encoding='BIG5'?><r/>\x81",
        b"<?xml version='1.0' encoding='EUC-KR'?>" + ERRED.encode() + b"\xa0",
        b"<?xml version='1.0' encoding='BIG5-HKSCS'?>" + ERRED.encode() + b"\x86",
        b"<?xml version='1.0' encoding='SHIFT_JIS'?>" + ERRED.encode() + b"\xeb",
        b"<?xml version='1.0' encoding='CP932'?>" + ERRED.encode() + b"\xef",
        b"<?xml version='1.0' encoding='GB18030'?>" + ERRED.encode() + b"\x81\x30\xff",
        b"<?xml version='1.0' encoding='EUC-JP'?>" + ERRED.encode() + b"\x8f\x20",
        b"\xff\xfe" + _WIDE_BODIES[2].encode("utf-16-le") + b"\x00\xd8",
        b"\xfe\xff" + _WIDE_BODIES[3].encode("utf-16-be") + b"\xd8\x00",
        b"<?xml version='1.0' encoding='BIG5'?>" + ERRED.encode() + b"\x00",
        b"<?xml version='1.0' encoding='SHIFT_JIS'?>" + ERRED.encode() + b"\x1b$",
        b"<?xml version='1.0' encoding='CP932'?>" + ERRED.encode() + b"\xfd",
        b"<?xml version='1.0' encoding='EUC-JP'?><r>\x01</r>",
        b"<?xml version='1.0' encoding='GBK'?><r>\x00</r>",
    ],
)
def test_reviewed_tails(data):
    check = native()._xml_roundtrip
    assert _native(check, data) == _lxml(data)


@pytest.mark.parametrize(
    "data",
    [
        b"<!DOCTYPE a [<!ENTITY e '\xc1'>]><a/>",
        b"<!DOCTYPE a [<!ENTITY e 'x\xff'>]><a/>",
        b"<!DOCTYPE a [<!ENTITY e 'ab><a/>",
        b"<!DOCTYPE a [<!ENTITY e 'a\x00b\xff'>]><a/>",
    ],
)
def test_entity_value_cut_by_invalid_utf8(data):
    assert _native(native()._xml_roundtrip, data) == _lxml(data)


@pytest.mark.parametrize("context", [b"<r a='v", b"<r a='&#65;", b"<r>t", b"<r>&#65;"])
def test_single_invalid_byte_at_the_end_of_utf8_input(context):
    n, bad = _mismatches(context + bytes([b]) for b in range(0x80, 0x100))
    assert not bad, _report(n, bad)
