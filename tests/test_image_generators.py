"""Image lookup tables remain identical after Rust formatting."""

import pathlib
import subprocess
import sys

import PIL
import pytest


@pytest.mark.skipif(
    int(PIL.__version__.split(".")[0]) < 13,
    reason="the tables are generated with Pillow 13, which uv.lock resolves from CPython 3.11",
)
def test_image_table_generator_matches_formatted_source():
    root = pathlib.Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "scripts/gen_image_tables.py", "--check"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
