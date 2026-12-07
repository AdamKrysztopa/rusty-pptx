"""Draw tests/corpus/mini/Mini-CFF-matrix-sbix.otf and record what Pillow 13.0.0 (FreeType 2.14.3)
gives for it: `getbbox` of two texts at 1, 12 and 33 px, none of them the size of its one `sbix`
strike (20 ppem), where FreeType loads the glyphs unscaled and still applies the FontMatrix and
its offset (cffgload.c, cff_slot_load). The font is Mini-CFF-matrix.otf with one charstring changed
so that the matrix offset moves an outline, and a one-strike `sbix` table. Deterministic: a second
run writes the same bytes. Expected values of cff_matrix_sbix_unscaled_matches_pillow in
crates/rusty-pptx-core/tests/font_metrics.rs. Run with the oracle interpreter:
.venv-oracle/bin/python -I scripts/probe_font_cff_matrix_sbix.py
"""

import io
import json
import pathlib
import struct

from PIL import ImageFont

MINI = pathlib.Path(__file__).resolve().parent.parent / "tests/corpus/mini"
SIZES = (1, 12, 33)
TEXTS = ("A", "Ty")
BEFORE = bytes.fromhex("1e 2c 3f 8b 8b 1e 1c 3f bd 6d 0c 07")
AFTER = bytes.fromhex("1e 1c 3f 8b 8b 1e 1c 3f 8b 8c 0c 07")
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360f8ffff3f0005fe02fea7d6c7a30000000049454e44ae426082"
)


def tables(data: bytes) -> dict[bytes, bytes]:
    found = {}
    for k in range(struct.unpack_from(">H", data, 4)[0]):
        tag, _, offset, size = struct.unpack_from(">4sIII", data, 12 + 16 * k)
        found[tag] = data[offset : offset + size]
    return found


def checksum(data: bytes) -> int:
    data += bytes(-len(data) % 4)
    return sum(struct.unpack(">" + str(len(data) // 4) + "I", data)) & 0xFFFFFFFF


def sfnt(items: dict[bytes, bytes]) -> bytes:
    items[b"head"] = items[b"head"][:8] + bytes(4) + items[b"head"][12:]
    count = len(items)
    exponent = count.bit_length() - 1
    header = b"OTTO" + struct.pack(
        ">HHHH",
        count,
        16 * (1 << exponent),
        exponent,
        16 * count - 16 * (1 << exponent),
    )
    directory = bytearray()
    body = bytearray()
    offsets = {}
    start = 12 + 16 * count
    for tag, data in sorted(items.items()):
        offsets[tag] = start + len(body)
        directory += struct.pack(">4sIII", tag, checksum(data), offsets[tag], len(data))
        body += data + bytes(-len(data) % 4)
    result = bytearray(header + directory + body)
    adjustment = (0xB1B0AFBA - checksum(result)) & 0xFFFFFFFF
    struct.pack_into(">I", result, offsets[b"head"] + 8, adjustment)
    return bytes(result)


def font() -> bytes:
    items = tables((MINI / "Mini-CFF-matrix.otf").read_bytes())
    assert items[b"CFF "].count(BEFORE) == 1
    items[b"CFF "] = items[b"CFF "].replace(BEFORE, AFTER)
    count = struct.unpack_from(">H", items[b"maxp"], 4)[0]
    image = struct.pack(">hh4s", 0, 0, b"png ") + PNG
    start = 4 + 4 * (count + 1)
    offsets = [start] + [start + len(image)] * count
    strike = struct.pack(">HH", 20, 72)
    strike += struct.pack(">" + str(count + 1) + "I", *offsets) + image
    items[b"sbix"] = struct.pack(">HHII", 1, 1, 1, 12) + strike
    return sfnt(items)


def main() -> None:
    data = font()
    (MINI / "Mini-CFF-matrix-sbix.otf").write_bytes(data)
    pillow = {
        str(size): [
            list(ImageFont.truetype(io.BytesIO(data), size).getbbox(text))
            for text in TEXTS
        ]
        for size in SIZES
    }
    print(json.dumps({"texts": TEXTS, "getbbox": pillow}))


main()
