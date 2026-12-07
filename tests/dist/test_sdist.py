"""The sdist of this checkout, or the one in RUSTY_PPTX_DIST. The offline build from it runs in
.github/workflows/wheels.yml."""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

import pytest

from . import artifacts, doctor


def _maturin() -> str:
    local = (
        artifacts.REPO
        / ".venv"
        / ("Scripts/maturin.exe" if os.name == "nt" else "bin/maturin")
    )
    found = shutil.which("maturin") or (str(local) if local.is_file() else None)
    assert found, (
        "no maturin to build the sdist with; set RUSTY_PPTX_DIST to a built one"
    )
    return found


@pytest.fixture(scope="module")
def sdist(tmp_path_factory) -> pathlib.Path:
    if os.environ.get(artifacts.DIST_ENV):
        directory = artifacts.dist_dir()
    else:
        directory = tmp_path_factory.mktemp("sdist")
        done = subprocess.run(
            [_maturin(), "sdist", "--out", str(directory)],
            cwd=artifacts.REPO,
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, done.stdout + done.stderr
    found = artifacts.sdists(directory)
    assert len(found) == 1, f"one sdist expected in {directory}, found {found}"
    return found[0]


def test_sdist_contents(sdist):
    assert artifacts.sdist_problems(sdist) == []


@pytest.mark.parametrize(
    "add, remove, message",
    [
        pytest.param(
            {"features/steps/test_files/calibriz.ttf": b"font"},
            (),
            "calibriz.ttf must not be redistributed",
            id="calibriz",
        ),
        pytest.param(
            {"tests/corpus/upstream/test.pptx": b"deck"},
            (),
            "carries no corpus deck",
            id="a corpus deck",
        ),
        pytest.param(
            {"crates/rusty-pptx-core/tests/rust_api.rs": b""},
            (),
            "carries no test tree",
            id="a crate's tests",
        ),
        pytest.param(
            {"vendor/skrifa/tests/glyf_parity.rs": b""},
            (),
            "carries no test tree",
            id="the vendored crate's tests",
        ),
        pytest.param(
            {"crates/rusty-pptx-core/src/xml/tests/data.xml": b""},
            (),
            "carries no test tree",
            id="a test directory further down",
        ),
        pytest.param(
            {},
            ("vendor/skrifa-freetype-2.14.3.patch",),
            "missing from the sdist",
            id="the patch",
        ),
        pytest.param(
            {}, ("contracts/public.json",), "missing from the sdist", id="the ledger"
        ),
        pytest.param(
            {}, ("vendor/skrifa/src/lib.rs",), "missing from the sdist", id="skrifa"
        ),
        pytest.param(
            {}, ("LICENSES/libxml2.txt",), "missing from the sdist", id="a licence"
        ),
    ],
)
def test_a_planted_sdist_fault_is_caught(sdist, tmp_path, add, remove, message):
    broken = doctor.sdist_with(sdist, tmp_path, add=add, remove=remove)
    problems = artifacts.sdist_problems(broken)
    assert any(message in p for p in problems), problems
