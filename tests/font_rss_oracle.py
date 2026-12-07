"""The Pillow side of tests/test_font_rss.py: the workload of examples/font_rss.rs."""

import json
import sys

from PIL import ImageFont
from pptx.text.layout import _rendered_size

with open(sys.argv[1], encoding="utf-8") as f:
    work = json.load(f)
checks = 0
for font_path in work["fonts"]:
    for size in work["sizes"]:
        font = ImageFont.truetype(font_path, size)
        for i, text in enumerate(work["strings"]):
            font.getbbox(text)
            checks += 1
            if i < work["rendered"]:
                _rendered_size(text, size, font_path)
                checks += 1
repeat = work["repeat"]
for font_path in work["fonts"]:
    for size in repeat["sizes"]:
        for _ in range(repeat["calls"]):
            _rendered_size(repeat["text"], size, font_path)
            checks += 1
print("CHECKS", checks)
