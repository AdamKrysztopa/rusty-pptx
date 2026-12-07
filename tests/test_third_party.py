import pathlib
import shutil
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


@pytest.mark.skipif(shutil.which("cargo") is None, reason="needs cargo metadata")
def test_third_party_notices_are_current():
    done = subprocess.run(
        [sys.executable, "scripts/gen_third_party.py", "--check"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def test_every_crate_carries_a_licence_text():
    text = (REPO / "LICENSES" / "THIRD-PARTY.txt").read_text(encoding="utf-8")
    blocks = text.split("=" * 79)[1:-1]
    assert len(blocks) > 20
    for block in blocks:
        assert "\n--- " in block, block[:80]
    for needle in ["Apache License", "Permission is hereby granted", "libbzip2"]:
        assert needle in text


@pytest.mark.wheel
def test_wheel_ships_the_licence_files():
    from importlib.metadata import distribution

    names = {
        pathlib.PurePath(str(f)).name for f in distribution("rusty-pptx").files or []
    }
    assert {"python-pptx.txt", "THIRD-PARTY.txt"} <= names
