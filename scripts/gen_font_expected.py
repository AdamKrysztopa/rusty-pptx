#!/usr/bin/env python3
"""Record Pillow BASIC-layout text extents for the Rust font-metrics tests.

For every font, every size 1-18 and every string in ``strings()`` this stores
``ImageFont.truetype(path, size).getbbox(text)``, and for the first
``RENDERED_COUNT`` strings python-pptx's ``layout._rendered_size(text, size, path)``.

    gen_font_expected.py           write both lanes (the private lane only when
                                   tests/private/calibriz.ttf is present)
    gen_font_expected.py --check   regenerate the committed public lane in memory and
                                   fail on any difference

The public lane goes to tests/corpus/font_metrics_expected.json. calibriz.ttf is
not redistributable, so its lane goes to the gitignored tests/private/.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import random
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
FONT_DIR = REPO / "tests/corpus/fonts"
PUBLIC_FONTS = (
    "Carlito-Regular.ttf",
    "Carlito-Bold.ttf",
    "Carlito-Italic.ttf",
    "Carlito-BoldItalic.ttf",
    "DejaVuSans.ttf",
    "DejaVuSans-Bold.ttf",
    "DejaVuSans-Oblique.ttf",
    "DejaVuSans-BoldOblique.ttf",
    "NotoSans-Regular.ttf",
    "NotoSans-Bold.ttf",
    "NotoSans-Italic.ttf",
    "NotoSans-BoldItalic.ttf",
)
PRIVATE_FONT = REPO / "tests/private/calibriz.ttf"
PUBLIC_OUT = REPO / "tests/corpus/font_metrics_expected.json"
PRIVATE_OUT = REPO / "tests/private/font_metrics_expected.json"
SIZES = range(1, 19)
STRING_COUNT = 200
RENDERED_COUNT = 24
PILLOW = "13.0.0"
FREETYPE = "2.14.3"
SEED = 20261119

FIXED = [
    "",
    " ",
    "   ",
    "\t",
    " ",
    " ",
    " a ",
    "Ty",
    "A",
    "AV",
    "AVAV",
    "AV AV",
    "To",
    "Yo",
    "LT",
    "VA",
    "Wa",
    "P.",
    "F,",
    "r.",
    "y.",
    "WAVE",
    "Typography",
    "ffi",
    "fl",
    "f",
    "j",
    "ƒ",
    "f)",
    "Wf)",
    "iiiiiiiiii",
    "MMMMMMMMMM",
    ".",
    "..",
    ":;",
    "ï",
    "ü",
    "ÀÉÎÕÜ",
    "àéîõü",
    "ąęśćżźółń",
    "ĄĘŚĆŻŹÓŁŃ",
    "Ǻǻ",
    "Ăă",
    "é",
    "ñ",
    "ß",
    "ñ",
    "Æø",
    "€1,234",
    "12.5%",
    "(parens)",
    "[brackets]",
    "{braces}",
    '"quotes"',
    "'apostrophes'",
    "✓",
    "→",
    "😀",
    "𝐀𝐁",
    "ט",
    "a\nb",
    "_",
    "—",
    "…",
]

WORDS = [
    "The",
    "quick",
    "brown",
    "fox",
    "jumps",
    "over",
    "lazy",
    "dog",
    "AV",
    "To",
    "Wa",
    "Ty",
    "LT",
    "VA",
    "Yo",
    "P.",
    "F,",
    "revenue",
    "Q3",
    "2026",
    "forecast",
    "12.5%",
    "€1,234",
    "naïve",
    "café",
    "Zürich",
    "São",
    "Kraków",
    "Ærø",
    "ß",
    "ñ",
    "fit_text",
    "auto-size",
    "{braces}",
    "[brackets]",
    "(parens)",
    '"quotes"',
    "'apostrophes'",
    "✓",
    "→",
    "ffi",
    "fl",
    "Łódź",
    "źdźbło",
    "gęś",
    "Ăbreve",
    "Ǻngström",
    "Wolf)",
    "jiff",
    "Tyrannosaurus",
    "WAVY",
]


def strings() -> list[str]:
    rng = random.Random(SEED)
    out = list(FIXED)
    while len(out) < STRING_COUNT:
        k = rng.choice((1, 2, 3, 5, 8, 13))
        s = " ".join(rng.choice(WORDS) for _ in range(k))
        if rng.random() < 0.1:
            s = " " + s
        if rng.random() < 0.1:
            s = s + " "
        out.append(s)
    return out[:STRING_COUNT]


def lane(fonts: list[pathlib.Path]) -> dict:
    import PIL
    from PIL import ImageFont, features
    from pptx.text import layout

    if PIL.__version__ != PILLOW or features.version("freetype2") != FREETYPE:
        raise SystemExit(
            f"needs Pillow {PILLOW} with FreeType {FREETYPE}, got Pillow "
            f"{PIL.__version__} with FreeType {features.version('freetype2')}"
        )
    if features.check("raqm"):
        raise SystemExit(
            "libraqm is available; the expected data must use the BASIC layout"
        )
    texts = strings()
    result = {
        "generator": "scripts/gen_font_expected.py",
        "pillow": PILLOW,
        "freetype": FREETYPE,
        "layout": "BASIC",
        "sizes": list(SIZES),
        "strings": texts,
        "rendered_strings": RENDERED_COUNT,
        "fonts": {},
    }
    for path in fonts:
        bbox = []
        rendered = []
        for size in SIZES:
            font = ImageFont.truetype(str(path), size)
            assert font.layout_engine == ImageFont.Layout.BASIC
            bbox.append([list(font.getbbox(t)) for t in texts])
            rendered.append(
                [
                    list(layout._rendered_size(t, size, str(path)))
                    for t in texts[:RENDERED_COUNT]
                ]
            )
        result["fonts"][path.name] = {"bbox": bbox, "rendered": rendered}
    return result


def encode(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="fail if the public lane is stale"
    )
    args = parser.parse_args(argv)
    lanes = [(PUBLIC_OUT, [FONT_DIR / name for name in PUBLIC_FONTS])]
    if args.check:
        pass  # the private lane is gitignored, so there is nothing committed to compare
    elif PRIVATE_FONT.is_file():
        lanes.append((PRIVATE_OUT, [PRIVATE_FONT]))
    elif os.environ.get("RUSTY_PPTX_PRIVATE_LANE"):
        raise SystemExit(f"RUSTY_PPTX_PRIVATE_LANE is set but {PRIVATE_FONT} is absent")
    else:
        print(f"private lane skipped: {PRIVATE_FONT.relative_to(REPO)} is absent")
    stale = []
    for out, fonts in lanes:
        text = encode(lane(fonts))
        if args.check:
            if not out.is_file() or out.read_text("utf-8") != text:
                stale.append(str(out.relative_to(REPO)))
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, "utf-8")
        print(f"wrote {out.relative_to(REPO)}")
    if stale:
        print("stale: " + ", ".join(stale), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
