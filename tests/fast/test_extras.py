"""The mirrors are independent extras: a clean environment holding the installed package and
none, either, or both of pydantic and msgspec imports exactly the mirrors it can."""

from __future__ import annotations

import importlib.util
import pathlib
import shutil
import subprocess
import sys

import pytest

from tests.fast import support

CHECK = pathlib.Path(__file__).with_name("extras_check.py")
LANES = {
    "base": [],
    "pydantic": ["pydantic>=2"],
    "msgspec": ["msgspec"],
    "both": ["pydantic>=2", "msgspec"],
}


def installed_package() -> pathlib.Path:
    spec = importlib.util.find_spec("rusty_pptx")
    assert spec is not None and spec.submodule_search_locations
    return pathlib.Path(next(iter(spec.submodule_search_locations)))


def clean_environment(root: pathlib.Path, requirements: list[str]) -> pathlib.Path:
    subprocess.run(
        ["uv", "venv", "--quiet", "--python", sys.executable, str(root)], check=True
    )
    python = root / ("Scripts" if sys.platform == "win32" else "bin") / "python"
    site = subprocess.run(
        [
            str(python),
            "-c",
            "import sysconfig; print(sysconfig.get_paths()['purelib'])",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    shutil.copytree(
        installed_package(),
        pathlib.Path(site) / "rusty_pptx",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    if requirements:
        subprocess.run(
            ["uv", "pip", "install", "--quiet", "--python", str(python), *requirements],
            check=True,
        )
    return python


@pytest.mark.parametrize("mode", sorted(LANES))
def test_a_clean_environment_imports_exactly_the_mirrors_it_can(mode, tmp_path):
    python = clean_environment(tmp_path / "env", LANES[mode])
    done = subprocess.run(
        [str(python), "-I", str(CHECK), mode, str(support.DECK300)],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr + done.stdout
    lines = done.stdout.split()
    held = {"base": [], "pydantic": ["pydantic"], "msgspec": ["msgspec"]}.get(
        mode, ["pydantic", "msgspec"]
    )
    for extra in ("pydantic", "msgspec"):
        assert (f"mirror: {extra}" in done.stdout) == (extra in held), (mode, lines)
        assert (f"missing: {extra}" in done.stdout) == (extra not in held), (
            mode,
            lines,
        )
    assert "ok:" in done.stdout
