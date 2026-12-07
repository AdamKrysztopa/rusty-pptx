#!/usr/bin/env python3
"""Pillow's outcomes on NotoSans-Regular with its hinting programs removed (so FreeType's
automatic hinter runs) and one AAT or GPOS table added or damaged (DIV-048).

Each case is a table that HarfBuzz 14.5.0 either accepts or rejects when it sanitizes it;
the automatic hinter shapes with AAT when HarfBuzz keeps a `morx` or `mort` table, and
reads `GPOS` only if HarfBuzz keeps it. The expected bounding boxes are Pillow 13.0.0's.

    gen_font_aat_expected.py          rewrite tests/corpus/font_aat_expected.json
    gen_font_aat_expected.py --check  fail if it is stale
"""

from __future__ import annotations

import argparse
import io
import json
import pathlib
import struct
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
BASE = REPO / "tests/corpus/fonts/NotoSans-Regular.ttf"
OUT = REPO / "tests/corpus/font_aat_expected.json"
SIZES = (9, 12, 18)
TEXTS = ("x²", "m³", "H₂O", "Typography AÁÉ")
PILLOW = "13.0.0"
FREETYPE = "2.14.3"


def words(*values: int) -> bytes:
    return struct.pack(">" + "H" * len(values), *values)


def gpos_classdef2_truncated() -> bytes:
    """A `sups` feature with a pair-positioning lookup whose class definition declares two
    ranges and holds one."""
    scripts = words(1) + b"latn" + words(8, 4, 0, 0, 0xFFFF, 1, 0)
    features = words(1) + b"sups" + words(8, 0, 1, 0)
    classdef = words(2, 2, 1, 5000, 1)
    pair = words(2, 16, 0, 0, 22, 28, 1, 2) + words(1, 1, 5) + words(1, 5, 0) + classdef
    lookups = words(1, 4, 2, 0, 1, 8) + pair
    head = struct.pack(
        ">I3H", 0x10000, 10, 10 + len(scripts), 10 + len(scripts) + len(features)
    )
    return head + scripts + features + lookups


def noncontextual_subtable() -> bytes:
    """One chain with one noncontextual subtable: a format 8 lookup of glyph 1 to glyph 2."""
    lookup = words(8, 1, 1, 2)
    subtable = struct.pack(">III", 12 + len(lookup), 4, 1) + lookup
    chain = struct.pack(">IIII", 1, 16 + len(subtable), 0, 1) + subtable
    return struct.pack(">HHI", 2, 0, 1) + chain


CASES = {
    "control": {},
    "morx_empty": {"morx": struct.pack(">HHI", 2, 0, 0)},
    "morx_missing_chain": {"morx": struct.pack(">HHI", 2, 0, 1)},
    "morx_missing_subtable": {"morx": struct.pack(">HHI4I", 2, 0, 1, 1, 16, 0, 1)},
    "morx_noncontextual": {"morx": noncontextual_subtable()},
    "gpos_classdef2_truncated": {"GPOS": gpos_classdef2_truncated()},
}


def tables_of(data: bytes) -> dict[bytes, bytes]:
    count = struct.unpack_from(">H", data, 4)[0]
    found = {}
    for i in range(count):
        tag, _, offset, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        found[tag] = data[offset : offset + length]
    return found


def build(extra: dict[str, bytes]) -> bytes:
    kept = tables_of(BASE.read_bytes())
    font = {t: d for t, d in kept.items() if t not in (b"fpgm", b"prep")}
    font.update({k.encode(): v for k, v in extra.items()})
    count = len(font)
    power = 1 << (count.bit_length() - 1)
    out = bytearray(
        struct.pack(
            ">I4H",
            0x10000,
            count,
            power * 16,
            power.bit_length() - 1,
            count * 16 - power * 16,
        )
    )
    offset = 12 + 16 * count
    body = bytearray()
    for tag, data in sorted(font.items()):
        out += struct.pack(">4sIII", tag, 0, offset, len(data))
        body += data + bytes(-len(data) % 4)
        offset += (len(data) + 3) & ~3
    return bytes(out + body)


def outcomes(data: bytes) -> dict:
    from PIL import ImageFont

    result = {}
    for size in SIZES:
        font = ImageFont.truetype(
            io.BytesIO(data), size, layout_engine=ImageFont.Layout.BASIC
        )
        result[str(size)] = [list(font.getbbox(t)) for t in TEXTS]
    return result


def encode() -> str:
    import PIL
    from PIL import features

    if PIL.__version__ != PILLOW or features.version("freetype2") != FREETYPE:
        raise SystemExit(f"needs Pillow {PILLOW} with FreeType {FREETYPE}")
    cases = []
    for name, extra in CASES.items():
        cases.append(
            {
                "id": name,
                "base": BASE.name,
                "without": ["fpgm", "prep"],
                "tables": {k: v.hex() for k, v in extra.items()},
                "pillow": outcomes(build(extra)),
            }
        )
    head = {
        "generator": "scripts/gen_font_aat_expected.py",
        "pillow": PILLOW,
        "freetype": FREETYPE,
        "sizes": list(SIZES),
        "texts": list(TEXTS),
    }
    lines = ",\n".join(json.dumps(c, ensure_ascii=False) for c in cases)
    return (
        json.dumps(head, ensure_ascii=False)[:-1] + ', "cases": [\n' + lines + "\n]}\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = encode()
    if args.check:
        if not OUT.is_file() or OUT.read_text("utf-8") != text:
            print(f"stale: {OUT.relative_to(REPO)}", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, "utf-8")
    print(f"wrote {OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
