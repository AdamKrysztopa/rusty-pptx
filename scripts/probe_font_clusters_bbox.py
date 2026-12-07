"""Record the six complex-script getbbox cases in font_metrics.rs with Pillow 13.0.0.

Run on macOS with .venv-oracle/bin/python -I scripts/probe_font_clusters_bbox.py.
"""

import json

from PIL import ImageFont

FACES = (
    (
        "/System/Library/Fonts/Supplemental/Kannada MN.ttc",
        ((9, "\u0c9f"), (12, "\u0c8c"), (12, "\u0c8e")),
    ),
    (
        "/System/Library/Fonts/Supplemental/Malayalam MN.ttc",
        ((9, "\u0d17"), (12, "\u0d1a"), (12, "\u0d38")),
    ),
)

for path, cases in FACES:
    for size, text in cases:
        print(
            json.dumps([path, size, text, ImageFont.truetype(path, size).getbbox(text)])
        )
