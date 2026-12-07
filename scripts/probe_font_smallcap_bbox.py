"""Record Pillow 13.0.0's getbbox for the three inputs of
autohinted_small_capital_glyphs_match_pillow in crates/rusty-pptx-core/tests/font_metrics.rs,
as [size, text, [left, top, right, bottom]]. Run with the oracle interpreter:
.venv-oracle/bin/python -I <this>
"""

import json
import sys

from PIL import ImageFont

FONT = "/System/Library/Fonts/Supplemental/Trattatello.ttf"
DOTTED_I = chr(0x130)
INFINITY = chr(0x221E)
CASES = ((12, DOTTED_I + "stanbul"), (12, DOTTED_I), (9, INFINITY))


def main() -> None:
    rows = [
        [size, text, list(ImageFont.truetype(FONT, size).getbbox(text))]
        for size, text in CASES
    ]
    json.dump(rows, sys.stdout, ensure_ascii=True)
    sys.stdout.write("\n")


main()
