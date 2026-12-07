"""DIV-002, a diagnostic outside the task's evidence: Pillow shapes with RAQM where it finds
FriBiDi, rusty_pptx with the BASIC layout only."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest
import rusty_pptx.text.layout

TESTS = pathlib.Path(__file__).resolve().parent

RAQM = r"""
import json, sys
from PIL import ImageFont, features
if sys.argv[1] == "basic":
    ImageFont.core.HAVE_RAQM = False
from pptx.text.layout import TextFitter
if features.check("raqm") != (sys.argv[1] == "raqm"):
    print(json.dumps(None))
else:
    fit = TextFitter.best_fit_font_size
    print(json.dumps(fit("AV AV", (596900, 190500), 24, sys.argv[2])))
"""
PRIVATE_FONT = TESTS / "private" / "calibriz.ttf"


def run(program, mode, font):
    done = subprocess.run(
        [sys.executable, "-I", "-c", program, mode, font],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def test_raqm_layout_fits_av_av_one_point_larger(monkeypatch):
    """DIV-002. Needs FriBiDi where Pillow finds it (macOS: `brew install fribidi`)."""
    if not PRIVATE_FONT.is_file() and "RUSTY_PPTX_SKIP_PRIVATE_LANE" in os.environ:
        pytest.skip("the private lane is skipped")
    if sys.platform == "darwin":
        monkeypatch.setenv("DYLD_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib")
    raqm = run(RAQM, "raqm", str(PRIVATE_FONT))
    if raqm is None:
        pytest.skip("Pillow finds no FriBiDi")
    ours = rusty_pptx.text.layout.TextFitter.best_fit_font_size(
        "AV AV", (596900, 190500), 24, str(PRIVATE_FONT)
    )
    assert (run(RAQM, "basic", str(PRIVATE_FONT)), ours, raqm) == (17, 17, 18)
