from __future__ import annotations

import importlib.util
import sys

import pytest

from . import artifacts

# Reading a DLL's imports takes pefile, which no lane environment holds; wheels.yml runs
# linked_libraries.py with it.
collect_ignore = (
    ["test_linked.py"]
    if sys.platform == "win32" and importlib.util.find_spec("pefile") is None
    else []
)


def _found() -> list:
    found = artifacts.wheels(artifacts.dist_dir())
    if not found:
        raise pytest.UsageError(
            f"no rusty_pptx wheel in {artifacts.dist_dir()}: build one "
            f"(`uv run maturin build --release --out dist`) or set {artifacts.DIST_ENV}"
        )
    return found


def pytest_generate_tests(metafunc):
    if "wheel" in metafunc.fixturenames:
        found = _found()
        metafunc.parametrize("wheel", found, ids=[w.name for w in found])


@pytest.fixture(scope="session")
def installable() -> object:
    return artifacts.host_wheel(_found())
