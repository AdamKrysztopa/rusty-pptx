"""Record python-pptx 1.0.2's SHA-1 and native image size for the Rust image core.

Usage: uv run python scripts/gen_image_scale_expected.py [--check]

Writes tests/corpus/image_scale_expected.json:
  sha1         hashlib.sha1 through `pptx.parts.image.Image.sha1` over deterministic byte patterns;
  native_size  `ImagePart._native_size` for pixel sizes and DPI pairs (its `_px_size` and `_dpi`
               stubbed, so the arithmetic is the only variable), values as decimal strings.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pptx
from pptx.parts.image import Image, ImagePart

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests/corpus/image_scale_expected.json"

LENGTHS = [0, 1, 3, 55, 56, 57, 63, 64, 65, 119, 120, 127, 128, 129, 1000, 65543]
SIZES = [
    (0, 0),
    (1, 1),
    (1, 7),
    (100, 50),
    (204, 204),
    (3333, 2222),
    (1 << 20, 1),
    (9_850_000_000, 3),
    ((1 << 53) // 914400, (1 << 53) // 914400 + 1),
    ((1 << 40) + 12345, 3),
    (1 << 53, (1 << 53) - 1),
    ((1 << 62) + 1, 1),
    ((1 << 63) - 1, (1 << 63) - 2),
]
DPIS = [(72, 72), (96, 72), (1, 2048), (300, 300), (2047, 13), (7, 3), (2048, 2048)]


def pattern(length: int, seed: int) -> bytes:
    return bytes((i * 31 + seed) & 255 for i in range(length))


class Stub(ImagePart):
    def __init__(self, px, dpi):
        self._px, self._dpi_pair = px, dpi

    @property
    def _px_size(self):
        return self._px

    @property
    def _dpi(self):
        return self._dpi_pair


def build() -> dict:
    assert pptx.__version__ == "1.0.2", pptx.__version__
    sha1 = [
        {"length": n, "seed": 7, "sha1": Image(pattern(n, 7), None).sha1}
        for n in LENGTHS
    ]
    native = []
    for px in SIZES:
        for dpi in DPIS:
            w, h = Stub(px, dpi)._native_size
            native.append(
                {
                    "px": [str(px[0]), str(px[1])],
                    "dpi": list(dpi),
                    "emu": [str(int(w)), str(int(h))],
                }
            )
    return {"pptx": pptx.__version__, "sha1": sha1, "native_size": native}


def main(argv: list[str]) -> int:
    text = json.dumps(build(), indent=1) + "\n"
    if "--check" in argv:
        if not OUT.exists() or OUT.read_text() != text:
            print(
                f"{OUT} is stale; run scripts/gen_image_scale_expected.py",
                file=sys.stderr,
            )
            return 1
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT}: {len(text)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
