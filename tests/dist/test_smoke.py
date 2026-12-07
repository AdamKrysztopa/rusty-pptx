"""The artifact installed by path into an empty environment, run outside the checkout."""

from __future__ import annotations

import hashlib
import subprocess
import sys

from tests.lanes import expected_hook_names
from tests.oracle.harness import source_hash

from . import artifacts


def _smoke(*args: str) -> subprocess.CompletedProcess:
    script = artifacts.REPO / "tests" / "dist" / "install_smoke.py"
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


def test_the_installed_wheel_passes_the_smoke_cases(installable):
    digest = hashlib.sha256(installable.read_bytes()).hexdigest()
    done = _smoke(
        str(installable), "--sha256", digest, "--hooks", *sorted(expected_hook_names())
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"sha256 {digest}" in done.stdout
    assert "smoke: ok rusty-pptx" in done.stdout


def test_chart_workbook_hooks_without_xlsxwriter(installable):
    digest = hashlib.sha256(installable.read_bytes()).hexdigest()
    source = source_hash()
    done = _smoke(
        str(installable),
        "--sha256",
        digest,
        "--chart-workbook",
        source,
        "--hooks",
        *sorted(expected_hook_names()),
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"sha256 {digest}" in done.stdout
    assert "smoke: ok chart workbook without XlsxWriter" in done.stdout
    assert f"source {source}" in done.stdout


def test_an_empty_chart_workbook_source_hash_is_refused(installable):
    done = _smoke(str(installable), "--chart-workbook", "")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "native source hash" in done.stderr


def test_an_exported_hook_name_fails_the_smoke_cases(installable):
    done = _smoke(str(installable), "--hooks", "__version__")
    assert done.returncode != 0
    assert "exports test hooks: ['__version__']" in done.stderr, done.stderr


def test_another_interpreter_than_the_expected_one_is_refused(installable):
    done = _smoke(str(installable), "--expect-python", "3.0")
    assert done.returncode == 1 and "expected CPython 3.0" in done.stderr


def test_the_minor_it_runs_on_is_accepted(installable):
    minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    done = _smoke(str(installable), "--expect-python", minor)
    assert done.returncode == 0, done.stdout + done.stderr


def test_another_file_than_the_expected_one_is_refused(installable):
    done = _smoke(str(installable), "--sha256", "0" * 64)
    assert done.returncode == 1 and "expected sha256" in done.stderr
