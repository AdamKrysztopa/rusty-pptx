"""Record what Pillow 13.0.0 reports when a truncated font is opened by path and from memory
(the expected values of truncated_fonts_open_by_path_as_pillow in
crates/rusty-pptx-core/tests/font_metrics.rs). Run with the oracle interpreter:
.venv-oracle/bin/python -I <this> tests/corpus/fonts/DejaVuSans.ttf
"""

import io
import json
import os
import sys
import tempfile

from PIL import ImageFont

LENGTHS = (3, 7, 60, 127, 128, 129, 5000)


def refusal(source) -> str:
    try:
        ImageFont.truetype(source, 12)
    except OSError as e:
        return str(e)
    return "ok"


def main(font: str) -> None:
    with open(font, "rb") as f:
        data = f.read()
    out: dict[str, dict[str, str]] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for n in LENGTHS:
            path = os.path.join(tmp, f"dv{n}.ttf")
            with open(path, "wb") as f:
                f.write(data[:n])
            out[str(n)] = {
                "by_path": refusal(path),
                "in_memory": refusal(io.BytesIO(data[:n])),
            }
    other = {
        "not a font": b"not a font",
        "first 12 bytes": data[:12],
        "first 12 bytes + 20 zero bytes": data[:12] + bytes(20),
        "empty": b"",
    }
    out["other"] = {name: refusal(io.BytesIO(raw)) for name, raw in other.items()}
    json.dump(out, sys.stdout, indent=1)


main(sys.argv[1])
