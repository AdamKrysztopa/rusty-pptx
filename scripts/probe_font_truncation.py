"""Record what python-pptx 1.0.2 / Pillow 13.0.0 measure when a font file is truncated after
it was opened (the expected values of the truncation tests in
crates/rusty-pptx-core/tests/font_metrics.rs). FreeType maps the file MAP_PRIVATE, so on
macOS the open face keeps measuring from the mapped bytes; a size not yet cached reopens
the file and fails. Run with the oracle interpreter: .venv-oracle/bin/python -I <this> <font>.
"""

import json
import os
import shutil
import sys
import tempfile

from PIL import ImageFont
from pptx.text.layout import _rendered_size

TEXT = "Typography ÀÉÎÕÜ Привет"


def main(font: str) -> None:
    out: dict[str, object] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for keep in (0, 100, 300000):
            path = os.path.join(tmp, f"t{keep}.ttf")
            shutil.copy(font, path)
            pil = ImageFont.truetype(path, 12)
            before = pil.getbbox("A")
            rendered_before = _rendered_size("A", 12, path)
            os.truncate(path, keep)
            try:
                _rendered_size(TEXT, 14, path)
                new_size = "ok"
            except OSError as e:
                new_size = f"OSError: {e}"
            out[str(keep)] = {
                "getbbox_before": before,
                "getbbox_after": pil.getbbox(TEXT),
                "rendered_before": rendered_before,
                "rendered_same_size_after": _rendered_size(TEXT, 12, path),
                "rendered_new_size_after": new_size,
            }
        intact = os.path.join(tmp, "intact.ttf")
        shutil.copy(font, intact)
        out["intact"] = {
            "getbbox_14": ImageFont.truetype(intact, 14).getbbox(TEXT),
            "rendered_14": _rendered_size(TEXT, 14, intact),
        }
    json.dump(out, sys.stdout, indent=1)


main(sys.argv[1])
