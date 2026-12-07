"""The run-unchanged tests of upstream's tests/parts/test_image.py, run by node id against
rusty_pptx through the import rewrite the gate uses for every task."""

from __future__ import annotations

import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
PREFIX = "tests/upstream_unit/src/parts/test_image.py::"
IDS = [
    PREFIX
    + "DescribeImagePart::it_can_scale_its_dimensions[None-None-2590800-2590800]",
    PREFIX + "DescribeImagePart::it_can_scale_its_dimensions[1000-None-1000-1000]",
    PREFIX + "DescribeImagePart::it_can_scale_its_dimensions[None-3000-3000-3000]",
    PREFIX + "DescribeImagePart::it_can_scale_its_dimensions[3337-9999-3337-9999]",
    PREFIX + "DescribeImage::it_knows_its_blob",
    PREFIX + "DescribeImage::it_knows_its_filename[foo.bar]",
    PREFIX + "DescribeImage::it_knows_its_filename[None]",
    PREFIX + "DescribeImage::it_knows_its_sha1_hash",
]


def test_upstream_image_tests_pass_on_rusty_pptx(tmp_path):
    ids = tmp_path / "ids.txt"
    ids.write_text("\n".join(IDS) + "\n", encoding="utf-8")
    done = subprocess.run(
        [
            sys.executable,
            "scripts/run_upstream_unit.py",
            "--target",
            "rusty_pptx",
            "--ids-file",
            str(ids),
        ],
        check=False,
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    assert f"{len(IDS)} passed" in done.stdout
