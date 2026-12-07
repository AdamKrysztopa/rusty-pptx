"""Record what Pillow reports when a face is opened at the edge sizes (the expected values of
empty_text_and_zero_size in crates/rusty-pptx-core/src/fonts/metrics.rs). Run with the oracle
interpreter: .venv-oracle/bin/python -I <this> tests/corpus/fonts/DejaVuSans.ttf
"""

import json
import sys

from PIL import ImageFont

SIZES = (0, 1, 65535, 65536)


def outcome(font: str, size: int) -> str:
    try:
        ImageFont.truetype(font, size).getbbox("")
    except (OSError, ValueError) as e:
        return f"{type(e).__name__}: {e}"
    return "ok"


json.dump({str(s): outcome(sys.argv[1], s) for s in SIZES}, sys.stdout, indent=1)
