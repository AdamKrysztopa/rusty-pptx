"""The binding detects the running interpreter's `zipfile` behaviour once, at import."""

from __future__ import annotations

import subprocess
import sys
import zipfile

import pytest

from .opcsupport import native

# Measured with crates/rusty-pptx-py/src/zipmode.rs's probe on each interpreter.
MEASURED = {
    (3, 9, 6): "unchecked",
    (3, 9, 25): "strict",
    (3, 10, 19): "strict",
    (3, 11, 11): "strict",
    (3, 11, 13): "strict",
    (3, 12, 3): "strict",
    (3, 12, 9): "strict",
    (3, 12, 10): "warn",
    (3, 12, 12): "warn",
    (3, 13, 0): "strict",
    (3, 13, 2): "strict",
    (3, 13, 3): "warn",
    (3, 13, 11): "warn",
    (3, 14, 2): "warn",
}


def expected_overlap() -> str | None:
    v = sys.version_info[:3]
    if v in MEASURED:
        return MEASURED[v]
    if v >= (3, 14) or v >= (3, 13, 3) or (3, 12, 10) <= v < (3, 13):
        return "warn"
    if (3, 12, 3) <= v < (3, 12, 10) or (3, 13) <= v < (3, 13, 3):
        return "strict"
    return None


def test_zip_mode_matches_the_interpreter():
    overlap, zstd = native()._zip_mode()
    assert zstd == hasattr(zipfile, "ZIP_ZSTANDARD")
    want = expected_overlap()
    if want is None:
        pytest.skip(f"no measurement for {sys.version.split()[0]}")
    assert overlap == want


def test_zip_mode_is_detected_at_import():
    child = (
        "import zipfile\n"
        "from rusty_pptx import _native\n"
        "class Broken:\n"
        "    def __init__(self, *a, **k):\n"
        "        raise RuntimeError('zipfile used after import')\n"
        "zipfile.ZipFile = Broken\n"
        "print(_native._zip_mode())\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", child], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == str(native()._zip_mode())
