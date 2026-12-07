#!/usr/bin/env python3
"""Generate crates/rusty-pptx-core/src/xml/charsets.rs from lxml's own behaviour.

Every candidate label in scripts/data/encoding_candidates.txt is declared in a tiny document
and parsed with python-pptx's lxml parser settings. Labels lxml rejects as unsupported are
left out, so the native parser rejects them too. Single-byte charsets get a byte -> char
table probed byte by byte from lxml (iconv's exact tables); multi-byte charsets are mapped to
an encoding_rs decoder or a native stateful decoder (decode_iso.rs), whose 94x94 sets are
probed into charsets_wide.bin. Run with `--check` to fail on drift.

A CJK byte stream is split the way iconv splits it: every prefix is probed at the very end of
a document, where iconv either decodes it, rejects it, or holds it as incomplete. Only an
incomplete prefix is extended by another byte. The resulting units are then probed inside a
document and compared with the encoding_rs decoding; the differences become exceptions.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys

from lxml import etree

REPO = pathlib.Path(__file__).resolve().parent.parent
CANDIDATES = REPO / "scripts" / "data" / "encoding_candidates.txt"
OUT = REPO / "crates" / "rusty-pptx-core" / "src" / "xml" / "charsets.rs"

UTF8 = ("Utf8", None)
CJK = "Cjk"

# Multi-byte and wide charsets: an encoding_rs label, a native decoder, or None (unavailable).
MULTI: dict[str, tuple[str, str | int | None]] = {
    **dict.fromkeys(["UTF-8", "UTF8"], UTF8),
    **dict.fromkeys(["UTF-16", "UTF16"], ("Utf16Bom", None)),
    **dict.fromkeys(
        [
            "UTF-16BE",
            "UCS-2",
            "UCS-2BE",
            "UNICODEBIG",
            "ISO-10646-UCS-2",
            "CSUNICODE",
            "UNICODE-1-1",
            "CSUNICODE11",
            "UCS-2-SWAPPED",
        ],
        ("Utf16Be", None),
    ),
    **dict.fromkeys(
        ["UTF-16LE", "UCS-2LE", "UNICODELITTLE", "UCS-2-INTERNAL"], ("Utf16Le", None)
    ),
    **dict.fromkeys(
        ["UCS-4", "UCS-4BE", "ISO-10646-UCS-4", "CSUCS4", "UCS-4-SWAPPED"],
        ("Ucs4Be", None),
    ),
    **dict.fromkeys(["UCS-4LE", "UCS-4-INTERNAL"], ("Ucs4Le", None)),
    # iconv's UTF-32 rejects code points above U+10FFFF up front; UCS-4 streams them
    **dict.fromkeys(["UTF-32", "UTF-32BE"], ("Utf32Be", None)),
    "UTF-32LE": ("Utf32Le", None),
    **dict.fromkeys(
        ["SHIFT-JIS", "SHIFT_JIS", "SJIS", "MS_KANJI", "CSSHIFTJIS", "CP932"],
        (CJK, "shift_jis"),
    ),
    **dict.fromkeys(["EUC-JP", "EUCJP", "CSEUCPKDFMTJAPANESE"], (CJK, "euc-jp")),
    **dict.fromkeys(["ISO-2022-JP", "CSISO2022JP"], ("Iso2022Jp", None)),
    **dict.fromkeys(["EUC-KR", "EUCKR", "CSEUCKR", "CP949", "UHC"], (CJK, "euc-kr")),
    **dict.fromkeys(
        [
            "GB2312",
            "CSGB2312",
            "EUC-CN",
            "EUCCN",
            "CN-GB",
            "GBK",
            "CP936",
            "MS936",
            "WINDOWS-936",
        ],
        (CJK, "gbk"),
    ),
    "GB18030": (CJK, "gb18030"),
    **dict.fromkeys(
        [
            "BIG5",
            "BIG-5",
            "BIG-FIVE",
            "BIGFIVE",
            "CN-BIG5",
            "CSBIG5",
            "CP950",
            "BIG5-HKSCS",
            "BIG5HKSCS",
        ],
        (CJK, "big5"),
    ),
    **dict.fromkeys(["ISO-2022-JP-1"], ("Iso2022Jp1", None)),
    **dict.fromkeys(["ISO-2022-JP-2", "CSISO2022JP2"], ("Iso2022Jp2", None)),
    **dict.fromkeys(["CP50221", "ISO-2022-JP-MS"], ("Cp50221", None)),
    **dict.fromkeys(["ISO-2022-KR", "CSISO2022KR"], ("Iso2022Kr", None)),
    **dict.fromkeys(["ISO-2022-CN", "CSISO2022CN"], ("Iso2022Cn", None)),
    "ISO-2022-CN-EXT": ("Iso2022CnExt", None),
    **dict.fromkeys(["HZ", "HZ-GB-2312"], ("Hz", None)),
    **dict.fromkeys(["EUC-TW", "EUCTW", "CSEUCTW"], ("EucTw", None)),
    **dict.fromkeys(["UTF-7", "UNICODE-1-1-UTF-7", "CSUNICODE11UTF7"], ("Utf7", None)),
    **dict.fromkeys(["JOHAB", "CP1361"], ("Johab", None)),
    "C99": ("C99", None),
    "JAVA": ("Java", None),
    **dict.fromkeys(
        [
            "KSC_5601",
            "KS_C_5601-1987",
            "KS_C_5601-1989",
            "KOREAN",
            "CSKSC56011987",
            "ISO-IR-149",
        ],
        ("Raw94", 3),
    ),
    **dict.fromkeys(
        ["CHINESE", "GB_2312-80", "ISO-IR-58", "CSISO58GB231280"], ("Raw94", 2)
    ),
    **dict.fromkeys(
        [
            "JIS_X0208",
            "JIS_X0208-1983",
            "JIS_X0208-1990",
            "JIS0208",
            "JIS_C6226-1983",
            "ISO-IR-87",
            "X0208",
            "CSISO87JISX0208",
        ],
        ("Raw94", 0),
    ),
    **dict.fromkeys(["CN-GB-ISOIR165", "ISO-IR-165"], ("Raw94", 6)),
    **dict.fromkeys(
        [
            "JIS_X0212",
            "JIS_X0212-1990",
            "JIS_X0212.1990-0",
            "X0212",
            "ISO-IR-159",
            "CSISO159JISX02121990",
        ],
        ("Raw94", 1),
    ),
}

BOOTSTRAP = False

PARSER = etree.XMLParser(remove_blank_text=True, resolve_entities=False)
NAME = re.compile(r"^[A-Za-z][A-Za-z0-9._-]*$")


def parse(data: bytes):
    try:
        return etree.fromstring(data, PARSER), None
    except etree.XMLSyntaxError as e:
        return None, e.msg


def accepted_labels() -> list[str]:
    names = [
        n.strip()
        for n in CANDIDATES.read_text().splitlines()
        if n and not n.startswith("#")
    ]
    out = set()
    for name in names:
        if not NAME.match(name):
            continue
        _, err = parse(f"<?xml version='1.0' encoding='{name}'?><a/>".encode())
        if err is None or not err.startswith("Unsupported encoding"):
            out.add(name.upper())
    return sorted(out)


def probe_byte(label: str, b: int) -> int | None:
    """The char lxml decodes byte `b` to, None if iconv rejects it."""
    head = f"<?xml version='1.0' encoding='{label}'?>".encode()
    root, err = parse(head + b"<a><?p ." + bytes([b]) + b".?></a>")
    if root is not None:
        data = root[0].text
        if b == 0x0D and data == ".\n.":
            return b  # PI data is line-end normalized
        if len(data) != 3:
            raise SystemExit(f"{label}: byte {b:#x} decodes to {data!r}")
        return ord(data[1])
    if err.startswith("Invalid bytes in character encoding"):
        return None
    if b < 0x80:
        return b
    m = re.search(r"invalid xmlChar value (\d+)|Char 0x([0-9A-F]+)", err)
    if m:
        return int(m.group(1)) if m.group(1) else int(m.group(2), 16)
    raise SystemExit(f"{label}: byte {b:#x}: {err}")


INVALID = "Invalid bytes in character encoding"
NOT_A_CHAR = re.compile(
    r"PCDATA invalid Char value (\d+)|Char 0x([0-9A-F]+) out of allowed range"
)


def probe_seq(head: bytes, seq: bytes) -> str | None:
    """What lxml decodes `seq` to inside a document, None if iconv rejects it."""
    root, err = parse(head + b"<a><?p ." + seq + b".?></a>")
    if root is not None:
        return root[0].text[1:-1]
    if err.startswith(INVALID):
        return None
    # iconv decoded it, to something XML does not allow: the parser names the code point
    _, err = parse(head + b"<a>" + seq + b"</a>")
    m = NOT_A_CHAR.search(err or "")
    if not m:
        raise SystemExit(f"{head!r}: {seq!r} decodes to no XML character: {err}")
    return chr(int(m.group(1)) if m.group(1) else int(m.group(2), 16))


def tail_status(head: bytes, seq: bytes) -> str:
    """How iconv leaves `seq` at the very end of the input."""
    try:
        etree.fromstring(head + b"<a/>" + seq, PARSER)
    except etree.XMLSyntaxError as e:
        if not e.msg.startswith(INVALID):
            return "complete"
        # rejected at the encoding switch, or held back until the final flush
        if e.position == (1, len(head) - 1):
            return "invalid"
        if e.position == (1, len(head) + 5):
            return "incomplete"
        raise SystemExit(f"{head!r}: tail {seq!r} fails at {e.position}")
    return "complete"


EDGE_FOURTHS = [0x2F, 0x3A, 0x7F, 0x80, 0xFF]


def cjk_units(head: bytes) -> tuple[list[bytes], list[bytes], set[bytes]]:
    """Incomplete prefixes, the units they lead to, and the units probed only as a sample.

    A four-byte unit (GB18030) is probed with every digit as its last byte, and with every
    other last byte for one prefix in 64; the rest get the edge values only.
    """
    incomplete: list[bytes] = []
    units: list[bytes] = []
    sampled: set[bytes] = set()
    frontier = [b""]
    while frontier:
        longer = []
        for k, prefix in enumerate(frontier):
            if len(prefix) < 3 or k % 64 == 0:
                last = range(256)
            else:
                last = [*range(0x30, 0x3A), *EDGE_FOURTHS]
            for b in last:
                seq = prefix + bytes([b])
                if len(seq) == 4:
                    if not 0x30 <= b <= 0x39:
                        sampled.add(seq)
                    if b in EDGE_FOURTHS and tail_status(head, seq) == "incomplete":
                        raise SystemExit(f"{head!r}: {seq!r} needs a fifth byte")
                    units.append(seq)
                elif tail_status(head, seq) == "incomplete":
                    incomplete.append(seq)
                    longer.append(seq)
                else:
                    units.append(seq)
        frontier = longer
    return incomplete, units, sampled


def cjk_tables(label: str) -> tuple[tuple[bytes, ...], tuple[tuple[bytes, str], ...]]:
    """iconv's incomplete prefixes, and the units it decodes unlike the encoding_rs decoder."""
    head = f"<?xml version='1.0' encoding='{label}'?>".encode()
    incomplete, units, sampled = cjk_units(head)
    if BOOTSTRAP:
        return tuple(incomplete), ()
    from rusty_pptx import _native

    base = getattr(_native, "_xml_cjk_base_decode", None)
    if base is None:
        raise SystemExit(
            "rusty_pptx._native lacks _xml_cjk_base_decode: build with --features test-hooks "
            "(or pass --bootstrap to write tables without CJK exceptions, then rebuild and rerun)"
        )
    out = []
    for seq in units:
        theirs = probe_seq(head, seq)
        try:
            ours = base(label, seq)
        except ValueError:
            raise SystemExit(
                f"the built module does not know {label} as CJK: rerun with --bootstrap"
            )
        # line ends are normalized in the probe
        if theirs == ours or (ours and theirs == ours.replace("\r", "\n")):
            continue
        if seq in sampled:
            raise SystemExit(
                f"{label}: {seq!r} is outside the fully probed four-byte range and decodes "
                f"to {theirs!r}, not {ours!r}"
            )
        out.append((seq, theirs or ""))
    return tuple(incomplete), tuple(out)


def key(seq: bytes) -> int:
    return (len(seq) << 32) | int.from_bytes(seq, "big")


def ranges(keys) -> list[list[int]]:
    out: list[list[int]] = []
    for k in sorted(keys):
        if out and out[-1][1] + 1 == k:
            out[-1][1] = k
        else:
            out.append([k, k])
    return out


def rust_str(s: str) -> str:
    return (
        '"'
        + "".join(
            f"\\u{{{ord(c):X}}}" if not 0x20 <= ord(c) <= 0x7E or c in '"\\' else c
            for c in s
        )
        + '"'
    )


def generate() -> str:
    labels = accepted_labels()
    tables: list[tuple[int | None, ...]] = []
    exceptions: list[tuple] = []
    entries = []
    for label in labels:
        if label in MULTI:
            spec = MULTI[label]
            if spec is not None and spec[0] == CJK:
                exc = cjk_tables(label)
                if exc not in exceptions:
                    exceptions.append(exc)
                spec = (CJK, spec[1], exceptions.index(exc))
            entries.append((label, spec))
            continue
        table = tuple(probe_byte(label, b) for b in range(256))
        if table not in tables:
            tables.append(table)
        entries.append((label, ("Table", tables.index(table))))
    lines = [
        "//! Generated by `scripts/gen_charsets.py` from lxml 6.1.3 / libxml2 2.14.6 / iconv.",
        "//! Do not edit by hand.",
        "",
        "#[derive(Clone, Copy, Debug, PartialEq, Eq)]",
        "pub(crate) enum Charset {",
        "    Utf8,",
        "    Utf16Bom,",
        "    Utf16Be,",
        "    Utf16Le,",
        "    Ucs4Be,",
        "    Ucs4Le,",
        "    Utf32Be,",
        "    Utf32Le,",
        "    /// Index into [`TABLES`].",
        "    Table(u16),",
        "    /// An `encoding_rs` label and an index into [`EXCEPTIONS`], which holds iconv's",
        "    /// rules for splitting the byte stream and the units it decodes differently.",
        "    Cjk(&'static str, u16),",
        "    /// Stateful ISO-2022-JP; its JIS X 0208 pairs decode through the EUC-JP entry.",
        "    Iso2022Jp,",
        "    Iso2022Jp1,",
        "    Iso2022Jp2,",
        "    Cp50221,",
        "    Iso2022Kr,",
        "    Iso2022Cn,",
        "    Iso2022CnExt,",
        "    Hz,",
        "    EucTw,",
        "    Utf7,",
        "    Johab,",
        "    C99,",
        "    Java,",
        "    /// A raw 94x94 set read in two-byte units; the index is a `decode_iso::Set94`.",
        "    Raw94(u8),",
        "}",
        "",
        "pub(crate) struct Exceptions {",
        "    pub incomplete: &'static [(u64, u64)],",
        "    pub invalid: &'static [(u64, u64)],",
        "    pub mapped: &'static [(u64, &'static str)],",
        "}",
        "",
        "pub(crate) const UNDEFINED: u32 = u32::MAX;",
        "",
        f"pub(crate) static TABLES: [[u32; 256]; {len(tables)}] = [",
    ]
    for t in tables:
        cells = ", ".join("UNDEFINED" if c is None else f"0x{c:X}" for c in t)
        lines.append(f"    [{cells}],")
    lines.append("];")
    lines.append("")
    lines.append(
        "/// Byte sequences keyed by `length << 32 | bytes`, in inclusive ranges: prefixes iconv"
    )
    lines.append(
        "/// holds as incomplete until more bytes arrive, units iconv rejects where `encoding_rs`"
    )
    lines.append("/// does not, and units iconv decodes differently.")
    lines.append(f"pub(crate) static EXCEPTIONS: [Exceptions; {len(exceptions)}] = [")
    for incomplete, exc in exceptions:
        lines.append("    Exceptions {")
        lines.append("        incomplete: &[")
        for lo, hi in ranges(key(q) for q in incomplete):
            lines.append(f"            (0x{lo:X}, 0x{hi:X}),")
        lines.append("        ],")
        lines.append("        invalid: &[")
        for lo, hi in ranges(key(q) for q, t in exc if not t):
            lines.append(f"            (0x{lo:X}, 0x{hi:X}),")
        lines.append("        ],")
        lines.append("        mapped: &[")
        for k, text in sorted((key(q), t) for q, t in exc if t):
            lines.append(f"            (0x{k:X}, {rust_str(text)}),")
        lines.append("        ],")
        lines.append("    },")
    lines.append("];")
    lines.append("")
    lines.append("/// Labels lxml accepts, upper-cased and sorted for binary search.")
    lines.append(f"pub(crate) static LABELS: [(&str, Charset); {len(entries)}] = [")
    for label, spec in entries:
        if spec[0] == "Table":
            value = f"Charset::Table({spec[1]})"
        elif spec[0] == CJK:
            value = f'Charset::Cjk("{spec[1]}", {spec[2]})'
        elif spec[0] == "Raw94":
            value = f"Charset::Raw94({spec[1]})"
        else:
            value = f"Charset::{spec[0]}"
        lines.append(f'    ("{label}", {value}),')
    lines.append("];")
    return "\n".join(lines) + "\n"


WIDE_BIN = REPO / "crates" / "rusty-pptx-core" / "src" / "xml" / "charsets_wide.bin"
WIDE_RS = REPO / "crates" / "rusty-pptx-core" / "src" / "xml" / "charsets_wide.rs"
ESC = b"\x1b"
SO = b"\x0e"
SI = b"\x0f"

# name, a label that reaches the set, what selects it, what returns to ASCII
SET94 = [
    ("Jisx0208", "ISO-2022-JP", ESC + b"$B", ESC + b"(B"),
    ("Jisx0212", "ISO-2022-JP-1", ESC + b"$(D", ESC + b"(B"),
    ("Gb2312", "ISO-2022-JP-2", ESC + b"$A", ESC + b"(B"),
    ("Ksc5601", "ISO-2022-JP-2", ESC + b"$(C", ESC + b"(B"),
    ("Cp0208", "CP50221", ESC + b"$B", ESC + b"(B"),
    ("Cp0212", "CP50221", ESC + b"$(D", ESC + b"(B"),
    ("IsoIr165", "ISO-2022-CN-EXT", ESC + b"$)E" + SO, SI),
    ("Cns1", "ISO-2022-CN-EXT", ESC + b"$)G" + SO, SI),
    ("Cns2", "ISO-2022-CN-EXT", ESC + b"$*H" + ESC + b"N", b""),
    *(
        (f"Cns{k}", "ISO-2022-CN-EXT", ESC + b"$+" + bytes([f]) + ESC + b"O", b"")
        for k, f in zip(range(3, 8), b"IJKLM")
    ),
]
RAW94 = [
    ("KSC_5601", "Ksc5601"),
    ("GB_2312-80", "Gb2312"),
    ("JIS_X0208", "Jisx0208"),
    ("CN-GB-ISOIR165", "IsoIr165"),
    ("JIS_X0212", "Jisx0212"),
]
NOT_A_CHAR_VALUE = re.compile(
    r"PCDATA invalid Char value (\d+)|Char 0x([0-9A-F]+) out of allowed range"
)


def decoded_text(label: str, seq: bytes) -> str | None:
    """What lxml decodes `seq` to inside a processing instruction, None if iconv rejects it."""
    head = f"<?xml version='1.0' encoding='{label}'?>".encode()
    got = probe_seq(head, seq)
    return got


def table_94(label: str, pre: bytes, post: bytes) -> dict[tuple[int, int], str]:
    out = {}
    for a in range(0x21, 0x7F):
        for b in range(0x21, 0x7F):
            c = decoded_text(label, pre + bytes([a, b]) + post)
            if c is not None:
                if len(c) != 1:
                    raise SystemExit(f"{label}: {pre!r} {a:#x} {b:#x} decodes to {c!r}")
                out[a, b] = c
    return out


def raw_valid(label: str, a: int, b: int) -> bool:
    """Whether the raw set label takes the pair, read off a declaration that ends in it."""
    head = f"<?xml version='1.0' encoding='{label}'".encode()
    try:
        etree.fromstring(head + bytes([a, b]), PARSER)
    except etree.XMLSyntaxError as e:
        return not e.msg.startswith(INVALID)
    return True


def probe_corpus() -> list[bytes]:
    edge = [
        b"\x00",
        b"\n",
        b"\r",
        b" ",
        b"!",
        b"$",
        b"(",
        b")",
        b"*",
        b"+",
        b"-",
        b".",
        b"0",
        b"A",
        b"B",
        b"C",
        b"D",
        b"E",
        b"G",
        b"H",
        b"I",
        b"N",
        b"O",
        b"U",
        b"\\",
        b"a",
        b"u",
        b"{",
        b"}",
        b"~",
        b"\x7f",
        b"\x80",
        b"\x8e",
        b"\xa1",
        b"\xff",
        ESC,
        SO,
        SI,
        b"\x21\x21",
        b"\x30\x21",
        b"\x7e\x7e",
        b"\xa1\xa1",
    ]
    return [bytes([b]) for b in range(256)] + [x + y for x in edge for y in edge]


def outcome(label: str, body: bytes) -> tuple:
    head = f"<?xml version='1.0' encoding='{label}'?>".encode()
    out = []
    for data in (head + b"<a>" + body + b"</a>", head + b"<a/>" + body):
        try:
            out.append(etree.tostring(etree.fromstring(data, PARSER)))
        except etree.XMLSyntaxError as e:
            msg = re.sub(r", line \d+, column \d+$", "", e.msg)
            line, col = e.position
            out.append((msg, line, col - len(head) if line == 1 else col))
    return tuple(out)


GROUPS = {
    "ISO-2022-JP-2": ["CSISO2022JP2"],
    "ISO-2022-KR": ["CSISO2022KR"],
    "ISO-2022-CN": ["CSISO2022CN"],
    "HZ": ["HZ-GB-2312"],
    "EUC-TW": ["EUCTW", "CSEUCTW"],
    "UTF-7": ["UNICODE-1-1-UTF-7", "CSUNICODE11UTF7"],
    "JOHAB": ["CP1361"],
    "KSC_5601": [
        "KS_C_5601-1987",
        "KS_C_5601-1989",
        "KOREAN",
        "CSKSC56011987",
        "ISO-IR-149",
    ],
    "GB_2312-80": ["CHINESE", "ISO-IR-58", "CSISO58GB231280"],
    "JIS_X0208": [
        "JIS_X0208-1983",
        "JIS_X0208-1990",
        "JIS0208",
        "JIS_C6226-1983",
        "ISO-IR-87",
        "X0208",
        "CSISO87JISX0208",
    ],
    "CN-GB-ISOIR165": ["ISO-IR-165"],
    "JIS_X0212": [
        "JIS_X0212-1990",
        "JIS_X0212.1990-0",
        "X0212",
        "ISO-IR-159",
        "CSISO159JISX02121990",
    ],
    "CP50221": ["ISO-2022-JP-MS"],
}


def check_aliases() -> None:
    corpus = probe_corpus()
    for canonical, aliases in GROUPS.items():
        want = [outcome(canonical, body) for body in corpus]
        for alias in aliases:
            if [outcome(alias, body) for body in corpus] != want:
                raise SystemExit(f"{alias} does not behave as {canonical}")


def wide_tables() -> tuple[bytes, str]:
    """The 94x94 sets and the other data the stateful decoders read, from lxml."""
    check_aliases()
    sets = {name: table_94(label, pre, post) for name, label, pre, post in SET94}
    for label, name in RAW94:
        valid = {
            (a, b)
            for a in range(0x21, 0x7F)
            for b in range(0x21, 0x7F)
            if raw_valid(label, a, b)
        }
        if valid != set(sets[name]):
            raise SystemExit(f"{label} accepts other pairs than the {name} set")
    for variant in ("$@",):
        if (
            table_94("ISO-2022-JP", ESC + variant.encode(), ESC + b"(B")
            != sets["Jisx0208"]
        ):
            raise SystemExit("ESC $ @ is not ESC $ B")
        if table_94("CP50221", ESC + variant.encode(), ESC + b"(B") != sets["Cp0208"]:
            raise SystemExit("CP50221: ESC $ @ is not ESC $ B")
    for label in ("ISO-2022-JP-1", "ISO-2022-JP-2"):
        if table_94(label, ESC + b"$B", ESC + b"(B") != sets["Jisx0208"]:
            raise SystemExit(f"{label}: JIS X 0208 differs")
    if table_94("ISO-2022-JP-2", ESC + b"$(D", ESC + b"(B") != sets["Jisx0212"]:
        raise SystemExit("ISO-2022-JP-2: JIS X 0212 differs")
    if table_94("ISO-2022-CN", ESC + b"$)A" + SO, SI) != sets["Gb2312"]:
        raise SystemExit("ISO-2022-CN: GB 2312 differs")
    if table_94("ISO-2022-CN-EXT", ESC + b"$)A" + SO, SI) != sets["Gb2312"]:
        raise SystemExit("ISO-2022-CN-EXT: GB 2312 differs")
    for name, pre, post in (
        ("Cns1", ESC + b"$)G" + SO, SI),
        ("Cns2", ESC + b"$*H" + ESC + b"N", b""),
    ):
        if table_94("ISO-2022-CN", pre, post) != sets[name]:
            raise SystemExit(f"ISO-2022-CN: {name} differs")
    plane = {
        1: "Cns1",
        2: "Cns2",
        3: "Cns3",
        4: "Cns4",
        5: "Cns5",
        6: "Cns6",
        7: "Cns7",
    }
    for p, name in plane.items():
        for (a, b), c in sets[name].items():
            if decoded_text("EUC-TW", bytes([0x8E, 0xA0 + p, a | 0x80, b | 0x80])) != c:
                raise SystemExit(f"EUC-TW plane {p} differs at {a:#x} {b:#x}")
        for a in range(0x21, 0x7F):
            for b in range(0x21, 0x7F):
                got = decoded_text(
                    "EUC-TW", bytes([0x8E, 0xA0 + p, a | 0x80, b | 0x80])
                )
                if (got is None) != ((a, b) not in sets[name]):
                    raise SystemExit(
                        f"EUC-TW plane {p} validity differs at {a:#x} {b:#x}"
                    )
    for (a, b), c in sets["Cns1"].items():
        if decoded_text("EUC-TW", bytes([a | 0x80, b | 0x80])) != c:
            raise SystemExit(f"EUC-TW two-byte plane 1 differs at {a:#x} {b:#x}")
    for a in range(0x21, 0x7F):
        for b in range(0x21, 0x7F):
            if (decoded_text("EUC-TW", bytes([a | 0x80, b | 0x80])) is None) != (
                (a, b) not in sets["Cns1"]
            ):
                raise SystemExit(f"EUC-TW two-byte validity differs at {a:#x} {b:#x}")
    sets["Cns15"] = {}
    for a in range(0x21, 0x7F):
        for b in range(0x21, 0x7F):
            c = decoded_text("EUC-TW", bytes([0x8E, 0xAF, a | 0x80, b | 0x80]))
            if c is not None:
                sets["Cns15"][a, b] = c
    for p in range(0xA1, 0xB1):
        if p in range(0xA1, 0xA8) or p == 0xAF:
            continue
        if decoded_text("EUC-TW", bytes([0x8E, p, 0xA1, 0xA1])) is not None:
            raise SystemExit(f"EUC-TW plane {p - 0xA0} is not empty")
    johab = {}
    for lead in range(0x84, 0xFA):
        for trail in range(0x31, 0xFF):
            c = decoded_text("JOHAB", bytes([lead, trail]))
            if c is not None:
                johab[lead, trail] = c
    if {k[0] for k in johab} - set(range(0x84, 0xFA)):
        raise SystemExit("JOHAB leads outside the table")
    for lead in range(0x80, 0x100):
        for trail in range(0x100):
            if (lead, trail) in johab or (0x84 <= lead < 0xFA and 0x31 <= trail < 0xFF):
                continue
            if decoded_text("JOHAB", bytes([lead, trail])) is not None:
                raise SystemExit(f"JOHAB takes {lead:#x} {trail:#x} outside its table")
    latin7 = {}
    for c in range(0x80):
        got = decoded_text("ISO-2022-JP-2", ESC + b".F" + ESC + b"N" + bytes([c]))
        if got is not None:
            latin7[c] = got
        if decoded_text("ISO-2022-JP-2", ESC + b".A" + ESC + b"N" + bytes([c])) != chr(
            c | 0x80
        ):
            raise SystemExit(f"ISO-8859-1 high half differs at {c:#x}")
    for label in ("ISO-2022-JP-2", "CP50221"):
        for c in range(0x21, 0x60):
            got = decoded_text(label, ESC + b"(I" + bytes([c]) + ESC + b"(B")
            if got != chr(0xFF61 + c - 0x21):
                raise SystemExit(f"{label}: katakana differs at {c:#x}")
        for c in list(range(0x21)) + list(range(0x60, 0x100)):
            if c in (0x0E, 0x0F) and label == "CP50221":
                continue
            if decoded_text(label, ESC + b"(I" + bytes([c]) + ESC + b"(B") is not None:
                raise SystemExit(f"{label}: katakana takes {c:#x}")
    blob = bytearray()
    offsets = []
    for name, _, _, _ in SET94 + [("Cns15", "", b"", b"")]:
        cells = [0] * (94 * 94)
        for (a, b), c in sets[name].items():
            cells[(a - 0x21) * 94 + (b - 0x21)] = ord(c)
        width = 4 if max(cells) > 0xFFFF else 2
        offsets.append((len(blob), width))
        blob += b"".join(v.to_bytes(width, "little") for v in cells)
    johab_at = len(blob)
    for lead in range(0x84, 0xFA):
        for trail in range(0x31, 0xFF):
            blob += ord(johab.get((lead, trail), "\0")).to_bytes(2, "little")
    latin7_at = len(blob)
    for c in range(0x80):
        blob += ord(latin7.get(c, "\0")).to_bytes(2, "little")
    lines = [
        "//! Generated by `scripts/gen_charsets.py` from lxml 6.1.3 / libxml2 2.14.6 / iconv.",
        "//! Do not edit by hand.",
        "",
        'pub(crate) static BLOB: &[u8] = include_bytes!("charsets_wide.bin");',
        "",
        "/// Bytes per cell of the 94x94 sets, in `decode_iso::Set94` order. The sets follow one",
        "/// another in [`BLOB`] with 94 x 94 cells each; JOHAB's 16-bit table (lead 0x84..=0xF9 by",
        "/// trail 0x31..=0xFE) and ISO-8859-7's upper half (128 16-bit cells) come after them.",
        "/// A cell holds the code point, 0 where the set has none.",
        f"pub(crate) const WIDTHS: [usize; {len(offsets)}] = [{', '.join(str(w) for _, w in offsets)}];",
    ]
    for (at, _), expected in zip(
        offsets, [0] + [o + 94 * 94 * w for o, w in offsets[:-1]]
    ):
        assert at == expected
    assert johab_at == offsets[-1][0] + 94 * 94 * offsets[-1][1]
    assert latin7_at == johab_at + 118 * 206 * 2
    return bytes(blob), "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--check", action="store_true", help="fail if the generated file is stale"
    )
    ap.add_argument(
        "--bootstrap",
        action="store_true",
        help="write tables without CJK exceptions when the built module predates them",
    )
    args = ap.parse_args(argv)
    global BOOTSTRAP
    BOOTSTRAP = args.bootstrap
    text = generate()
    blob, wide_rs = wide_tables()
    files = [(OUT, text.encode()), (WIDE_BIN, blob), (WIDE_RS, wide_rs.encode())]
    if args.check:
        stale = [f for f, data in files if not f.exists() or f.read_bytes() != data]
        for f in stale:
            print(f"{f} is stale; run scripts/gen_charsets.py", file=sys.stderr)
        return 1 if stale else 0
    for f, data in files:
        f.write_bytes(data)
        print(f"wrote {f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
