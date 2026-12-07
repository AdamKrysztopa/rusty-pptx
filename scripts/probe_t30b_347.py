"""Record Pillow's boxes for renamed or removed Mini.ttc glyf directory records."""

import io
import json
from pathlib import Path

import PIL
from PIL import ImageFont

assert PIL.__version__ == "13.0.0", PIL.__version__
original = (
    Path(__file__).resolve().parents[1] / "tests/corpus/mini/Mini.ttc"
).read_bytes()
assert original[64:68] == b"glyf"
rows = []
for tag in (b"GLYF", b"MAXP", b"zzzz", b"xxxx", bytes(4), None):
    font = bytearray(original)
    if tag is None:
        font[64:176] = font[80:192]
        font[24:26] = (9).to_bytes(2, "big")
    else:
        font[64:68] = tag
    for size in (1, 12, 33):
        face = ImageFont.truetype(
            io.BytesIO(font), size, layout_engine=ImageFont.Layout.BASIC
        )
        rows.append(
            {
                "tag": None if tag is None else tag.hex(),
                "size": size,
                "boxes": [face.getbbox(text) for text in ("A", "ABC", " ")],
            }
        )
print(json.dumps(rows, indent=2))
