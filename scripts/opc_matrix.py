#!/usr/bin/env python3
"""Run the OPC differentials, whose expected values come from the running interpreter
(zipfile, %-formatting, exception texts), under each CPython: python-pptx 1.0.2 and a
test-hooks build of rusty_pptx in one venv per interpreter (target/opc-matrix/<version>).

    uv run python scripts/opc_matrix.py                  # every version below
    uv run python scripts/opc_matrix.py --python 3.12.3  # one interpreter (as CI does)
    uv run python scripts/opc_matrix.py --python 3.15    # not in the default list: 3.15 words the %-format errors with positions
    uv run python scripts/opc_matrix.py --python 3.14 --tests tests/opc/test_round5.py
"""

from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
WORK = REPO / "target" / "opc-matrix"
VERSIONS = ["3.9", "3.10", "3.11", "3.12", "3.12.3", "3.13", "3.13.0", "3.14"]
DEPS = ["python-pptx==1.0.2", "lxml", "Pillow", "XlsxWriter", "openpyxl", "pytest"]
TESTS = ["tests/opc", "tests/test_errors.py", "tests/test_gc_construction.py"]


def sh(*cmd: str, env: dict[str, str] | None = None) -> None:
    subprocess.run(cmd, check=True, cwd=REPO, env={**os.environ, **(env or {})})


def wheel() -> pathlib.Path:
    out = WORK / "wheel"
    shutil.rmtree(out, ignore_errors=True)
    sh(
        "uv",
        "run",
        "maturin",
        "build",
        "--release",
        "--features",
        "rusty-pptx-py/test-hooks",
        "--out",
        str(out),
    )
    return next(out.glob("*.whl"))


def run(version: str, whl: pathlib.Path, tests: list[str]) -> int:
    venv = WORK / version
    py = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not py.exists():
        sh("uv", "venv", "-q", "--python", version, str(venv))
        # pytest 9 needs a later 3.15 alpha than uv offers (frozendict)
        deps = [d if d != "pytest" or version != "3.15" else "pytest<9" for d in DEPS]
        sh("uv", "pip", "install", "-q", "--python", str(py), *deps)
        for dist, module in [("lxml", "lxml.etree"), ("pillow", "PIL._imaging")]:
            loads = [str(py), "-c", f"import {module}"]
            if subprocess.run(loads, capture_output=True, check=False).returncode:
                # a pre-release interpreter older than the one the wheel was built for;
                # STATIC_DEPS builds lxml on its own libxml2, as its wheels are
                sh(
                    "uv",
                    "pip",
                    "install",
                    "-q",
                    "--python",
                    str(py),
                    "--no-binary",
                    dist,
                    "--reinstall-package",
                    dist,
                    dist,
                    env={"STATIC_DEPS": "true"},
                )
    sh(
        "uv",
        "pip",
        "install",
        "-q",
        "--python",
        str(py),
        "--no-deps",
        "--force-reinstall",
        str(whl),
    )
    print(f"== CPython {version}", flush=True)
    return subprocess.run(
        [
            str(py),
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--confcutdir=tests/opc",
            *tests,
        ],
        cwd=REPO,
        check=False,
    ).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--python", action="append", help="interpreter request (repeatable)"
    )
    ap.add_argument(
        "--tests", action="append", help="test path to run instead of the default set"
    )
    args = ap.parse_args(argv)
    whl = wheel()
    failed = [
        v for v in args.python or VERSIONS if run(v, whl, args.tests or TESTS) != 0
    ]
    print("failed:", failed or "none")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
