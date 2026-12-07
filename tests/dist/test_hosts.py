"""Which wheel of a full release this machine installs."""

from __future__ import annotations

import pathlib
import platform
import sys

import pytest

from . import artifacts

RELEASE = [
    pathlib.Path(f"rusty_pptx-0.1.0-cp39-abi3-{tag}.whl")
    for tag in (
        "macosx_11_0_arm64",
        "macosx_10_12_x86_64",
        "manylinux2014_x86_64.manylinux_2_17_x86_64",
        "manylinux2014_aarch64.manylinux_2_17_aarch64",
        "musllinux_1_2_x86_64",
        "musllinux_1_2_aarch64",
        "win_amd64",
        "win_arm64",
    )
]


@pytest.mark.parametrize(
    "system, machine, libc, expected",
    [
        ("darwin", "arm64", "", 0),
        ("darwin", "x86_64", "", 1),
        ("linux", "x86_64", "glibc", 2),
        ("linux", "aarch64", "glibc", 3),
        ("linux", "x86_64", "", 4),
        ("linux", "aarch64", "", 5),
        ("win32", "AMD64", "", 6),
        ("win32", "ARM64", "", 7),
    ],
)
def test_each_platform_installs_one_release_wheel(
    monkeypatch, system, machine, libc, expected
):
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    monkeypatch.setattr(platform, "libc_ver", lambda: (libc, ""))
    assert artifacts.host_wheel(RELEASE) == RELEASE[expected]


@pytest.mark.parametrize("candidates", [[], RELEASE[:1] * 2], ids=["none", "two"])
def test_no_single_wheel_for_the_host_is_an_error(monkeypatch, candidates):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    with pytest.raises(AssertionError, match="exactly one is needed"):
        artifacts.host_wheel(candidates)


@pytest.mark.parametrize(
    "artifact, system",
    list(
        zip(RELEASE, ["darwin"] * 2 + ["linux"] * 2 + ["musllinux"] * 2 + ["win32"] * 2)
    ),
    ids=lambda value: getattr(value, "name", value),
)
def test_the_tag_names_the_system(artifact, system):
    assert artifacts.system_of(artifact) == system
