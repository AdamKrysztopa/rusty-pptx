"""Record what Pillow 13.0.0 and its FreeType 2.14.3 give for the inputs of two tests in
crates/rusty-pptx-core: `getbbox` of two texts at 1, 12 and 33 px for the drawn CID-keyed,
CFF2 and FontMatrix faces (cid_cff2_and_matrix_faces_match_pillow, tests/font_metrics.rs),
and `FT_MulDiv` of the four operand triples of mul_div_wraps_in_64_bits_as_freetype_does
(src/fonts/cff.rs). Run with the oracle interpreter:
.venv-oracle/bin/python -I scripts/probe_font_cff_faces.py tests/corpus/mini
"""

import ctypes
import json
import pathlib
import sys

import PIL
from PIL import ImageFont

FACES = (
    "Mini-CID.otf",
    "Mini-CID-empty.otf",
    "Mini-CFF2.otf",
    "Mini-CFF-matrix.otf",
    "Mini-CID-matrix.otf",
)
SIZES = (1, 12, 33)
TEXTS = ("Typography AV ąęś", "Ty")
MUL_DIV = (
    ((1 << 33) + 1, 1 << 33, 3),
    (-(1 << 40), 1 << 40, 7),
    (5, 7, 0),
    (5, -7, 0),
)


def bbox(font: pathlib.Path, size: int, text: str):
    try:
        return list(ImageFont.truetype(str(font), size).getbbox(text))
    except OSError as e:
        return f"OSError: {e}"


def mul_div() -> list[int]:
    library = ctypes.CDLL(
        str(pathlib.Path(PIL.__file__).parent / ".dylibs/libfreetype.6.dylib")
    )
    library.FT_MulDiv.restype = ctypes.c_long
    library.FT_MulDiv.argtypes = [ctypes.c_long] * 3
    return [library.FT_MulDiv(*operands) for operands in MUL_DIV]


def main(mini: pathlib.Path) -> None:
    faces = {
        name: {
            str(size): [bbox(mini / name, size, text) for text in TEXTS]
            for size in SIZES
        }
        for name in FACES
    }
    json.dump({"bbox": faces, "mul_div": mul_div()}, sys.stdout, indent=1)


main(pathlib.Path(sys.argv[1]))
