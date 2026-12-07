"""A free-threaded CPython gets no build: pip falls back to the sdist, and that build says why.

PyO3 is told the interpreter through its config file, so no free-threaded CPython is needed here;
.github/workflows/wheels.yml installs the sdist on a real 3.14t.
"""

from __future__ import annotations

import os
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
REFUSAL = "free-threaded CPython is not supported"


def check(tmp_path: pathlib.Path, build_flags: str) -> subprocess.CompletedProcess:
    config = tmp_path / "pyo3-config.txt"
    config.write_text(
        "implementation=CPython\nversion=3.14\nshared=true\n"
        f"build_flags={build_flags}\nsuppress_build_script_link_lines=true\n",
        "utf-8",
    )
    env = {
        **os.environ,
        "PYO3_CONFIG_FILE": str(config),
        "CARGO_TARGET_DIR": str(REPO / "target" / "free-threaded"),
        "CARGO_TERM_COLOR": "never",
    }
    return subprocess.run(
        ["cargo", "check", "-p", "rusty-pptx-py", "--locked"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


@pytest.mark.parametrize(
    "build_flags, refused",
    [("Py_GIL_DISABLED", True), ("", False)],
    ids=["free-threaded", "with the GIL"],
)
def test_only_a_free_threaded_build_is_refused(tmp_path, build_flags, refused):
    done = check(tmp_path, build_flags)
    assert (done.returncode != 0) is refused, done.stderr[-2000:]
    assert (REFUSAL in done.stderr) is refused, done.stderr[-2000:]
