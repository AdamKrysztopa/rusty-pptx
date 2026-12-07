#!/usr/bin/env python3
"""Record Pillow's `getbbox` on fonts with embedded bitmap strikes.

Pillow 13.0.0 loads glyphs with FT_LOAD_DEFAULT, so FreeType 2.14.3 returns a glyph's
bitmap when the face has a strike of the requested size. Two lanes:

- tests/corpus/font_bitmaps_expected.json: the drawn fonts of tests/corpus/mini that
  carry EBLC/EBDT, bloc/bdat, CBLC/CBDT and sbix strikes (scripts/make_mini_fonts.py); checked.
- tests/corpus/font_png_expected.json: Mini-png.ttf, a glyph per PNG that libpng reads,
  tolerates or refuses in a different way; checked.
- tests/corpus/font_system_bitmaps_expected.json: macOS system fonts with strikes
  (Geneva, Monaco, Apple Myungjo, Cochin, PT Sans, Courier New, Apple Color Emoji,
  NISC18030). They cannot be committed, so only the numbers are; written only where
  the fonts exist and never compared by --check.

    gen_font_bitmaps.py           write the mini lane, and the system lane where possible
    gen_font_bitmaps.py --check   regenerate the mini lane in memory; fail on a difference
"""

from __future__ import annotations

import argparse
import json
import pathlib
import struct
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
MINI = REPO / "tests/corpus/mini"
MINI_OUT = REPO / "tests/corpus/font_bitmaps_expected.json"
SYSTEM_OUT = REPO / "tests/corpus/font_system_bitmaps_expected.json"
PILLOW = "13.0.0"
FREETYPE = "2.14.3"

MINI_FONTS = {
    "Mini-cbdt.ttf": (1, 11, 12, 13, 33),
    "Mini-cff-sbix.otf": (1, 5, 8, 9, 10, 12, 18, 32, 33, 34),
    "Mini-dag3.ttf": (1, 11, 12, 13),
    "Mini-dag20.ttf": (11, 12),
    "Mini-ebdt.ttf": (1, 8, 9, 10, 12, 13, 33),
    "Mini-bdat.ttf": (1, 4, 5, 6, 12, 17, 18, 19, 33),
    "Mini-sbix2.ttf": (1, 8, 9, 10, 32, 33, 34),
}
MINI_TEXTS = (
    "A",
    "B",
    "T",
    "y",
    "p",
    "o",
    "g",
    "r",
    "a",
    "h",
    " ",
    "Ж",
    "Ty",
    "Typography AB",
    "AAAA BBBB oo",
    "",
)

PNG_OUT = REPO / "tests/corpus/font_png_expected.json"
PNG_FONTS = {"Mini-png.ttf": (8, 9, 10)}


def png_texts() -> list[str]:
    """U+0100 and up, one character for each glyph of Mini-png after `.notdef`."""
    data = (MINI / "Mini-png.ttf").read_bytes()
    for i in range(struct.unpack_from(">H", data, 4)[0]):
        tag, _, offset, _ = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        if tag == b"maxp":
            glyphs = struct.unpack_from(">H", data, offset + 4)[0]
            return [chr(0x100 + k) for k in range(glyphs - 1)]
    raise SystemExit("Mini-png.ttf has no maxp")


SYSTEM_FONTS = {
    "/System/Library/Fonts/Geneva.ttf": (1, 9, 10, 12, 14, 18, 20, 24, 33),
    "/System/Library/Fonts/Monaco.ttf": (1, 9, 10, 12, 14, 33),
    "/System/Library/Fonts/Supplemental/AppleMyungjo.ttf": (
        1,
        9,
        12,
        14,
        16,
        20,
        24,
        33,
    ),
    "/System/Library/Fonts/Supplemental/Cochin.ttc": (1, 9, 10, 11, 12, 18),
    "/System/Library/Fonts/Supplemental/PTSans.ttc": (1, 8, 9, 12, 14, 18, 19, 33),
    "/System/Library/Fonts/Supplemental/Courier New.ttf": (1, 4, 9, 12, 16, 21, 22, 33),
    "/System/Library/Fonts/Apple Color Emoji.ttc": (
        1,
        12,
        20,
        26,
        32,
        40,
        48,
        52,
        64,
        96,
        160,
        161,
    ),
    "/System/Library/Fonts/Supplemental/NISC18030.ttf": (1, 15, 16, 17),
}
SYSTEM_TEXTS = (
    "Typography AV ąęś Ωμέγα Привет ÀÉÎÕÜ",
    "Ty",
    "fí 😀 ט ǺǻĂă",
    "Hello, World 0123 *#",
    "0",
    "*",
    " ",
    "",
)


def check_oracle() -> None:
    import PIL
    from PIL import features

    if PIL.__version__ != PILLOW or features.version("freetype2") != FREETYPE:
        raise SystemExit(f"needs Pillow {PILLOW} with FreeType {FREETYPE}")
    if features.check("raqm"):
        raise SystemExit("libraqm is available; the data must use the BASIC layout")


def outcomes(path: pathlib.Path, sizes, texts) -> dict:
    from PIL import ImageFont

    result = {}
    for size in sizes:
        try:
            font = ImageFont.truetype(str(path), size)
        except OSError as e:
            result[str(size)] = f"OSError: {e}"
            continue
        row = []
        for text in texts:
            try:
                row.append(list(font.getbbox(text)))
            except OSError as e:
                row.append(f"OSError: {e}")
        result[str(size)] = row
    return result


def lane(fonts: dict, texts, base: pathlib.Path | None) -> dict:
    return {
        "generator": "scripts/gen_font_bitmaps.py",
        "pillow": PILLOW,
        "freetype": FREETYPE,
        "layout": "BASIC",
        "texts": list(texts),
        "fonts": {
            name: outcomes(base / name if base else pathlib.Path(name), sizes, texts)
            for name, sizes in fonts.items()
        },
    }


def encode(data: dict) -> str:
    return (
        json.dumps(data, ensure_ascii=False, indent=None, separators=(",", ":")) + "\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    check_oracle()
    lanes = {
        MINI_OUT: encode(lane(MINI_FONTS, MINI_TEXTS, MINI)),
        PNG_OUT: encode(lane(PNG_FONTS, png_texts(), MINI)),
    }
    if args.check:
        stale = [
            p
            for p, text in lanes.items()
            if not p.is_file() or p.read_text("utf-8") != text
        ]
        for path in stale:
            print(f"stale: {path.relative_to(REPO)}", file=sys.stderr)
        return int(bool(stale))
    for path, text in lanes.items():
        path.write_text(text, "utf-8")
        print(f"wrote {path.relative_to(REPO)}")
    present = {k: v for k, v in SYSTEM_FONTS.items() if pathlib.Path(k).is_file()}
    if len(present) == len(SYSTEM_FONTS):
        SYSTEM_OUT.write_text(encode(lane(SYSTEM_FONTS, SYSTEM_TEXTS, None)), "utf-8")
        print(f"wrote {SYSTEM_OUT.relative_to(REPO)}")
    else:
        print(
            "system lane skipped: fonts absent: "
            + ", ".join(set(SYSTEM_FONTS) - set(present))
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
