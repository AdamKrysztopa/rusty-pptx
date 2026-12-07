from __future__ import annotations

import pytest

from . import artifacts, doctor


def test_metadata(wheel):
    assert artifacts.metadata_problems(wheel) == []


def test_every_supported_minor_is_declared():
    classifiers = artifacts.project()["classifiers"]
    for minor in range(9, 16):
        assert f"Programming Language :: Python :: 3.{minor}" in classifiers
    assert not [c for c in classifiers if c.startswith("License ::")]
    assert artifacts.project()["dependencies"] == []


def _before_body(extra: bytes):
    return lambda data: extra + data


@pytest.mark.parametrize(
    "member, change, message",
    [
        pytest.param(
            "METADATA",
            _before_body(b"Requires-Dist: lxml\n"),
            "Requires-Dist is ['lxml']",
            id="a runtime dependency",
        ),
        pytest.param(
            "METADATA",
            _before_body(b"Requires-Dist: lxml ; extra == 'pydantic'\n"),
            "Requires-Dist of the extras is",
            id="a dependency slipped into an extra",
        ),
        pytest.param(
            "METADATA",
            _before_body(b"Provides-Extra: all\n"),
            "Provides-Extra is",
            id="an undeclared extra",
        ),
        pytest.param(
            "METADATA",
            lambda d: d.replace(b"License-Expression: MIT", b"License-Expression: X"),
            "License-Expression is 'X'",
            id="licence expression",
        ),
        pytest.param(
            "METADATA",
            lambda d: d.replace(b"License-File: LICENSES/zstd.txt\n", b""),
            "License-File is",
            id="a licence file unlisted",
        ),
        pytest.param(
            "licenses/LICENSES/zstd.txt",
            lambda d: d[:-40],
            "differs from the checkout",
            id="a licence text cut",
        ),
        pytest.param(
            "WHEEL",
            lambda d: d.replace(b"cp39-abi3", b"cp313-cp313"),
            "WHEEL tags",
            id="tags",
        ),
    ],
)
def test_a_planted_metadata_fault_is_caught(
    installable, tmp_path, member, change, message
):
    broken = doctor.wheel_with(installable, tmp_path, replace={member: change})
    problems = artifacts.metadata_problems(broken)
    assert any(message in p for p in problems), problems


def test_a_version_specific_tag_is_caught(installable, tmp_path):
    name = installable.name.replace("cp39-abi3", "cp313-cp313")
    broken = tmp_path / name
    broken.write_bytes(installable.read_bytes())
    problems = artifacts.metadata_problems(broken)
    assert any("expected cp39-abi3" in p for p in problems), problems
