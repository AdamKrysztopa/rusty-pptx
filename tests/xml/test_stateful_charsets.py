"""The labels lxml reads through iconv that `encoding_rs` has no decoder for: the ISO-2022 family,
HZ, UTF-7, C99 and Java escapes, EUC-TW, JOHAB and the raw 94x94 sets. Random documents built from
each decoder's own pieces, and every unit of every set, are parsed by lxml and by the native parser,
and verdict, message, position and output must agree."""

from __future__ import annotations

import random

import pytest
from test_charset_tails import CLEAN, ERRED, _lxml, _native
from xmlsupport import native

pytestmark = pytest.mark.hooks

ESC = b"\x1b"
SO = b"\x0e"
SI = b"\x0f"
BS = b"\\"


def _head(label: str) -> bytes:
    return f"<?xml version='1.0' encoding='{label}'?>".encode()


def _differences(cases) -> list:
    check = native()._xml_roundtrip
    return [
        (data[-40:], theirs, ours)
        for data in cases
        if (ours := _native(check, data)) != (theirs := _lxml(data))
    ]


def _report(bad, total) -> str:
    lines = [f"{len(bad)} of {total} documents differ from lxml"]
    for data, theirs, ours in bad[:8]:
        lines.append(
            f"  ...{data!r}\n    lxml   {theirs!r:.140}\n    native {ours!r:.140}"
        )
    return "\n".join(lines)


def _pieces(*groups: bytes) -> list[bytes]:
    return [piece for group in groups for piece in group.split(b"|")]


COMMON = b"a|b|0|!|\n|\r| |\x7f|\x80|\xa1|\xff|\x00|0!|!!|\x21\x21|\x30\x21|\x7e\x7e|\x73\x21|\x2d\x21"

ALPHABETS: dict[str, list[bytes]] = {
    "HZ": _pieces(COMMON, b"~|{|}|~{|~}|~~|~\n|~{0!|~{!!~}"),
    "UTF-7": _pieces(
        b"+|-|A|G|E|a|/|2|D|3|e|C|B|+-|+AGE-|+2D3eAA-|x|\\|~|=|+3gA-|+2D0-|+AGEAYgBj-|+ACA|+ACB|\r"
    ),
    "C99": _pieces(
        COMMON,
        b"\\|\\u|\\U|u|U|4|1|d|8|f|9|z|G|@|$|`|\\u00e9|\\U0001F600|\\ud800|\\u0041|\\U00110000",
    ),
    "JAVA": _pieces(
        COMMON,
        b"\\|\\u|\\U|u|U|4|1|d|8|f|9|z|G|\\ud83d|\\ude00|\\ud83d\\ude00|\\u00e9|\\u0041|\\uzzzz",
    ),
    "ISO-2022-KR": _pieces(COMMON, b"\x1b$)C|\x1b$)C|\x1b|\x0e|\x0e|\x0f|$|)|C|0!"),
    "ISO-2022-CN": _pieces(
        COMMON,
        b'\x1b$)A|\x1b$)G|\x1b$*H|\x1b$)E|\x1b$+I|\x1bN|\x1bO|\x0e|\x0e|\x0f|\x1b|$|)|*|A|H|"!',
    ),
    "ISO-2022-CN-EXT": _pieces(
        COMMON,
        b"\x1b$)A|\x1b$)G|\x1b$*H|\x1b$)E|\x1b$+I|\x1b$+J|\x1b$+M|\x1bN|\x1bO|\x0e|\x0e|\x0f|\x1b",
    ),
    "ISO-2022-JP-1": _pieces(
        COMMON, b"\x1b(B|\x1b(J|\x1b$B|\x1b$@|\x1b$(D|\x1b(I|\x1b|\\|~|_"
    ),
    "ISO-2022-JP-2": _pieces(
        COMMON,
        b"\x1b(B|\x1b(J|\x1b$B|\x1b$@|\x1b$(D|\x1b$(C|\x1b$A|\x1b(I|\x1b.A|\x1b.F|\x1bN|\x1bNa|"
        b"\x1bN\x7f|\x1b|\\|~|_",
    ),
    "CP50221": _pieces(
        COMMON,
        b"\x1b(B|\x1b(J|\x1b$B|\x1b$@|\x1b$(D|\x1b(I|\x0e|\x0e|\x0f|\x0f|\x1b|\\|~|_",
    ),
    "EUC-TW": _pieces(
        COMMON,
        b"\x8e|\xa1|\xa2|\xaf|\xb0|\xfe|\xff|\xa1\xa1|\xa4\xa1|\x8e\xa2\xa1\xa1|\x8e\xa1\xa4\xa1|"
        b"\x8e\xaf\xa1\xa1|\xc4\xa1|\xfe\xfe|\x8e\xa5\xa1\xa1|\x8e\xa3\xa1\xa1|\xa0",
    ),
}
ALPHABETS["JOHAB"] = _pieces(
    COMMON, b"\x84|\xd8|\xe0|\xd3\x41|\xd9\x31|\xe0\xa1|\xf9\xfe|\\|\x84\x41|\xff"
)
ALPHABETS["HZ-GB-2312"] = ALPHABETS["HZ"]


def _bodies(alphabet: list[bytes], count: int, longest: int, seed: int):
    rnd = random.Random(seed)
    for _ in range(count):
        yield b"".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, longest)))


@pytest.mark.parametrize("label", sorted(ALPHABETS))
def test_random_documents_agree(label):
    head = _head(label)
    cases = []
    for body in _bodies(ALPHABETS[label], 4000, 10, sum(map(ord, label))):
        cases.append(head + b"<a>" + body + b"</a>")
        cases.append(head + ERRED.encode() + body)
        cases.append(head + CLEAN.encode() + body)
    bad = _differences(cases)
    assert not bad, _report(bad, len(cases))


SETS = [
    ("ISO-2022-JP", ESC + b"$B", ESC + b"(B"),
    ("ISO-2022-JP", ESC + b"$@", ESC + b"(B"),
    ("ISO-2022-JP-1", ESC + b"$(D", ESC + b"(B"),
    ("ISO-2022-JP-2", ESC + b"$A", ESC + b"(B"),
    ("ISO-2022-JP-2", ESC + b"$(C", ESC + b"(B"),
    ("CP50221", ESC + b"$B", ESC + b"(B"),
    ("CP50221", ESC + b"$(D", ESC + b"(B"),
    ("ISO-2022-KR", ESC + b"$)C" + SO, SI),
    ("ISO-2022-CN", ESC + b"$)A" + SO, SI),
    ("ISO-2022-CN", ESC + b"$)G" + SO, SI),
    ("ISO-2022-CN", ESC + b"$*H" + ESC + b"N", b""),
    ("ISO-2022-CN-EXT", ESC + b"$)E" + SO, SI),
    *(
        ("ISO-2022-CN-EXT", ESC + b"$+" + bytes([f]) + ESC + b"O", b"")
        for f in b"IJKLM"
    ),
]


@pytest.mark.parametrize(
    "label, pre, post", SETS, ids=[f"{s[0]}-{s[1][1:].decode()}" for s in SETS]
)
def test_every_pair_of_every_set_agrees(label, pre, post):
    head = _head(label)
    pairs = [(a, b) for a in range(0x20, 0x80) for b in range(0x20, 0x80)]
    cases = [head + b"<a>" + pre + bytes(p) + post + b"</a>" for p in pairs]
    bad = _differences(cases)
    assert not bad, _report(bad, len(cases))


def test_hz_every_pair_agrees():
    head = _head("HZ")
    cases = [
        head + b"<a>~{" + bytes([a, b]) + b"~}</a>"
        for a in range(0x20, 0x80)
        for b in range(0x20, 0x80)
    ]
    bad = _differences(cases)
    assert not bad, _report(bad, len(cases))


def test_euc_tw_every_unit_agrees():
    head = _head("EUC-TW")
    cases = [
        head + b"<a>" + bytes([a, b]) + b"</a>"
        for a in range(0x80, 0x100)
        for b in range(0x100)
    ]
    for plane in range(0xA0, 0x100):
        cases += [
            head + b"<a>\x8e" + bytes([plane, a, b]) + b"</a>"
            for a in (0xA1, 0xB0, 0xC4, 0xFE)
            for b in range(0xA0, 0x100)
        ]
    for plane in (0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xA7, 0xAF):
        cases += [
            head + b"<a>\x8e" + bytes([plane, a, b]) + b"</a>"
            for a in range(0xA1, 0xFF)
            for b in range(0xA1, 0xFF)
        ]
    bad = _differences(cases)
    assert not bad, _report(bad, len(cases))


def test_johab_every_unit_agrees():
    head = _head("JOHAB")
    cases = [
        head + b"<a>" + bytes([a, b]) + b"</a>"
        for a in range(0x80, 0x100)
        for b in range(0x100)
    ]
    bad = _differences(cases)
    assert not bad, _report(bad, len(cases))


RAW = [
    "KSC_5601",
    "GB_2312-80",
    "JIS_X0208",
    "CN-GB-ISOIR165",
    "JIS_X0212",
]


@pytest.mark.parametrize("label", RAW)
def test_raw_sets_read_every_unit_after_the_declaration(label):
    head = f"<?xml version='1.0' encoding='{label}'".encode()
    cases = [head + bytes([a]) for a in range(0x100)]
    cases += [
        head + bytes([a, b]) for a in range(0x20, 0x80) for b in range(0x20, 0x80)
    ]
    cases += [
        head + bytes([a, b]) for a in (0x21, 0x30, 0x7E, 0x80) for b in range(0x100)
    ]
    bad = _differences(cases)
    assert not bad, _report(bad, len(cases))


def _iso_ir_165(text: str) -> bytes:
    """`text` written in ISO-IR-165, whose row 0x2A is ISO 646-CN: every ASCII character a pair."""
    return b"".join(b"\x2a" + bytes([ord(c)]) for c in text)


@pytest.mark.parametrize(
    "text",
    [
        "?><a/>",
        "?><a>text</a>",
        "?><a b='x'>t</a>",
        "?><a><!--c--></a>",
        "?><a>\n</a>",
        "?><a>&amp;&lt;</a>",
        "?>",
        "?><",
        "?><a",
    ],
)
def test_iso_ir_165_carries_a_whole_document_in_its_ascii_row(text):
    head = b"<?xml version='1.0' encoding='CN-GB-ISOIR165'"
    cases = [
        head + _iso_ir_165(text),
        head + _iso_ir_165(text) + b"\x30\x21",
        head + _iso_ir_165(text[:-1]) + b"\x2a",
        head + _iso_ir_165(text) + b"\x30",
        head + _iso_ir_165(text) + b"\x24\x21\x2a",
    ]
    bad = _differences(cases)
    assert not bad, _report(bad, len(cases))


@pytest.mark.parametrize(
    "label, body",
    [
        ("UTF-7", b"<r/>+ACA"),
        ("UTF-7", b"<r/>+ACB"),
        ("UTF-7", b"<r/>+ACAA"),
        ("UTF-7", b"<r/>+ACA-"),
        ("UTF-7", b"<r/>+AGE"),
        ("UTF-7", b"<r/>+AGEA"),
        ("UTF-7", b"<r/>+2D0"),
        ("UTF-7", b"<r/>+2D3eAA"),
        ("UTF-7", b"<r/+AD4"),
    ],
)
def test_utf7_at_the_end_of_the_input(label, body):
    data = _head(label) + body
    bad = _differences([data])
    assert not bad, _report(bad, 1)


@pytest.mark.parametrize(
    "label, designation, shift",
    [
        ("ISO-2022-JP-2", ESC + b".A", ESC + b"Ni"),
        ("ISO-2022-CN", ESC + b"$)A", SO + b"0!" + SI),
        ("ISO-2022-CN", ESC + b"$*H", ESC + b"N!!"),
        ("ISO-2022-CN-EXT", ESC + b"$*H", ESC + b"N!!"),
        ("ISO-2022-CN-EXT", ESC + b"$+I", ESC + b"O!!"),
        ("ISO-2022-CN-EXT", ESC + b"$)E", SO + b"0!" + SI),
    ],
)
@pytest.mark.parametrize("line_end", [b"\n", b"\r", b"\r\n", b""])
def test_designations_end_with_the_line(label, designation, shift, line_end):
    data = _head(label) + b"<r>" + designation + line_end + shift + b"</r>"
    bad = _differences([data])
    assert not bad, _report(bad, 1)


@pytest.mark.parametrize(
    "unit", [b"\x8e !!", b"\x8e\xa1 !", b"\x8e\xa1\xa1 ", b"\x8e\xb1\xa1\xa1"]
)
def test_euc_tw_units_across_a_conversion_piece(unit):
    head = _head("EUC-TW")
    cases = [
        (head + b"<r></s>").ljust(offset, b"x") + unit for offset in range(3990, 4004)
    ]
    cases += [(head + b"<r></s>").ljust(offset, b" ") + unit for offset in (7990, 7998)]
    bad = _differences(cases)
    assert not bad, _report(bad, len(cases))


@pytest.mark.parametrize(
    "label",
    [
        "ISO-2022-JP-MS",
        "JIS_X0212-1990",
        "JIS_X0212.1990-0",
        "X0212",
        "ISO-IR-159",
        "CSISO159JISX02121990",
    ],
)
def test_the_aliases_lxml_adds_for_the_extension_sets(label):
    cases = [
        _head(label) + b'<r>\x1b$B$"\x1b(B</r>',
        _head(label) + b"<r>a</r>",
        f"<?xml version='1.0' encoding='{label}'".encode() + b"\x30\x21",
        f"<?xml version='1.0' encoding='{label}'".encode() + b"\x21\x21",
        f"<?xml version='1.0' encoding='{label}'".encode() + b"\x30",
    ]
    bad = _differences(cases)
    assert not bad, _report(bad, len(cases))
