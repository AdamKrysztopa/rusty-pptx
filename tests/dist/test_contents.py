from __future__ import annotations

import pytest

from . import artifacts, doctor


def test_contents(wheel):
    assert artifacts.content_problems(wheel) == []


def test_the_package_has_stubs_and_the_marker():
    files = artifacts.python_files()
    assert "rusty_pptx/py.typed" in files
    assert "rusty_pptx/templates/default.pptx" in files
    assert sum(name.endswith(".pyi") for name in files) > 40


@pytest.mark.parametrize(
    "add, remove, message",
    [
        pytest.param(
            {"rusty_pptx/templates/calibriz.ttf": b"font"},
            (),
            "calibriz.ttf must not be redistributed",
            id="calibriz",
        ),
        pytest.param(
            {"tests/corpus/upstream/test.pptx": b"deck"},
            (),
            "not part of the package: tests/",
            id="a corpus deck",
        ),
        pytest.param(
            {}, ("rusty_pptx/py.typed",), "missing from the wheel", id="py.typed"
        ),
        pytest.param(
            {}, ("rusty_pptx/shared.pyi",), "missing from the wheel", id="a stub"
        ),
        pytest.param(
            {},
            ("rusty_pptx/templates/xlsx-icon.emf",),
            "missing from the wheel",
            id="an icon",
        ),
        pytest.param(
            {"rusty_pptx.libs/libgcc_s-0bf60adc.so.1": b"\0"},
            (),
            "a bundled library: no wheel carries one",
            id="a bundled libgcc_s",
        ),
        pytest.param(
            {"rusty_pptx.libs/libc.so.6": b"\0"},
            (),
            "a bundled library: no wheel carries one",
            id="a bundled library named like a system one",
        ),
        pytest.param(
            {"rusty_pptx/_extra.abi3.so": b"\0"},
            (),
            "not part of the package",
            id="a second extension",
        ),
    ],
)
def test_a_planted_content_fault_is_caught(installable, tmp_path, add, remove, message):
    broken = doctor.wheel_with(installable, tmp_path, add=add, remove=remove)
    problems = artifacts.content_problems(broken)
    assert any(message in p for p in problems), problems


def test_a_template_missing_from_the_extension_is_caught(installable, tmp_path):
    speaker = (artifacts.CORE_TEMPLATES / "speaker.png").read_bytes()

    def blank(binary: bytes) -> bytes:
        assert speaker in binary
        return binary.replace(speaker, bytes(len(speaker)))

    extension = "_native.pyd" if "-win_" in installable.name else "_native.abi3.so"
    broken = doctor.wheel_with(installable, tmp_path, replace={extension: blank})
    assert artifacts.content_problems(broken) == [
        "template speaker.png is neither shipped nor compiled in"
    ]


@pytest.mark.parametrize(
    "members",
    [
        ["rusty_pptx.libs/libgcc_s-0bf60adc.so.1"],
        ["rusty_pptx.libs/libgcc_s.so.1"],
        ["rusty_pptx.libs/libc.so.6"],
        ["rusty_pptx.libs/libc.so"],
        ["rusty_pptx.libs/VCRUNTIME140.dll"],
        ["rusty_pptx.libs/libz-1a2b3c4d.so.1", "rusty_pptx.libs/libc.so"],
    ],
)
def test_no_wheel_carries_a_library(members):
    problems = artifacts.bundle_problems(members)
    assert len(problems) == len(members), problems


def test_no_library_is_not_a_problem():
    assert artifacts.bundle_problems([]) == []
