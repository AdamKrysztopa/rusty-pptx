from __future__ import annotations

import subprocess
import sys

import pytest

from . import artifacts

CLI = artifacts.REPO / "tests" / "dist" / "linked_libraries.py"


def cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CLI), *args], capture_output=True, text=True, check=False
    )


def test_the_extension_links_system_libraries_only(installable, tmp_path):
    libraries = artifacts.wheel_libraries(installable, tmp_path)
    system = artifacts.system_of(installable)
    bundled = artifacts.wheel_bundled(installable)
    assert artifacts.library_problems(libraries, system, bundled) == [], libraries


def test_the_command_reports_every_wheel_it_is_given(installable):
    done = cli(str(installable), str(installable))
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.count(f"{installable.name}: system libraries only") == 2


def test_the_command_without_a_wheel_is_not_a_pass():
    done = cli()
    assert done.returncode == 2 and "usage:" in done.stderr


@pytest.mark.parametrize(
    "system, libraries",
    [
        ("darwin", ["/usr/lib/libSystem.B.dylib", "/opt/homebrew/lib/libxml2.2.dylib"]),
        ("darwin", ["/usr/lib/libxml2.2.dylib"]),
        ("darwin", ["@loader_path/.dylibs/libfreetype.6.dylib"]),
        ("linux", ["libc.so.6", "libxml2.so.2"]),
        ("linux", ["libz.so.1"]),
        ("linux", ["rusty_pptx.libs/libfreetype-1a2b.so.6"]),
        ("linux", ["libc.musl-x86_64.so.1"]),
        ("musllinux", ["libc.so", "libgcc_s.so.1"]),
        ("musllinux", ["libc.so", "libgcc_s-0bf60adc.so.1"]),
        ("musllinux", ["libc.so", "libxml2.so.2"]),
        ("musllinux", ["libc.so", "libc.so.6"]),
        ("win32", ["KERNEL32.dll", "libxml2.dll"]),
        ("win32", ["zlib1.dll"]),
        ("win32", ["freetype.dll"]),
    ],
)
def test_a_c_library_is_caught(system, libraries):
    assert artifacts.library_problems(libraries, system)


@pytest.mark.parametrize(
    "system, libraries",
    [
        ("darwin", ["/usr/lib/libSystem.B.dylib", "/usr/lib/libiconv.2.dylib"]),
        ("linux", ["libc.so.6", "libgcc_s.so.1", "ld-linux-aarch64.so.1"]),
        ("musllinux", ["libc.musl-x86_64.so.1"]),
        ("musllinux", ["libc.so"]),
        (
            "win32",
            [
                "python3.dll",
                "KERNEL32.dll",
                "ntdll.dll",
                "VCRUNTIME140.dll",
                "api-ms-win-crt-heap-l1-1-0.dll",
                "api-ms-win-core-synch-l1-2-0.dll",
                "bcryptprimitives.dll",
            ],
        ),
    ],
)
def test_the_operating_system_is_allowed(system, libraries):
    assert artifacts.library_problems(libraries, system) == []


def test_a_version_specific_python_library_is_caught():
    assert artifacts.library_problems(["python313.dll"], "win32")


@pytest.mark.parametrize(
    "system, libraries, bundled",
    [
        ("linux", ["libc.so.6", "libgcc_s.so.1"], ["libgcc_s.so.1"]),
        ("linux", ["libc.so.6"], ["libc.so.6"]),
        ("musllinux", ["libc.so"], ["libc.so"]),
        (
            "musllinux",
            ["libc.so", "libgcc_s-0bf60adc.so.1"],
            ["libgcc_s-0bf60adc.so.1"],
        ),
        ("win32", ["VCRUNTIME140.dll"], ["VCRUNTIME140.dll"]),
        ("darwin", ["/usr/lib/libSystem.B.dylib"], ["libSystem.B.dylib"]),
        ("linux", ["libc.so.6"], ["libz-1a2b3c4d.so.1"]),
    ],
)
def test_a_carried_library_fails_whatever_its_name(system, libraries, bundled):
    problems = artifacts.library_problems(libraries, system, bundled)
    assert any(f"carries {bundled[0]}" in p for p in problems), problems


@pytest.mark.parametrize("system", ["darwin", "linux", "musllinux", "win32"])
def test_reading_no_library_is_not_a_pass(system):
    assert artifacts.library_problems([], system)
