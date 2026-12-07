#!/usr/bin/env python3
"""Run one test lane: the single entry point for people, CI, nightly and check_task.

    uv run python scripts/test.py standard [pytest args]   # the default lane
    uv run python scripts/test.py wheel                    # installed release wheel
    uv run python scripts/test.py hooks                    # test-hooks build
    uv run python scripts/test.py validity                 # LibreOffice + Open XML SDK

Lanes and their prerequisites live in tests/lanes.py. Extra arguments go to pytest; `-m` narrows
within the lane and cannot widen it.

    uv run python scripts/test.py standard --update-pending   # list the pending cases that now agree
    uv run python scripts/test.py standard --closing T26      # treat T26 as closed for this run

A lane process holding over 2 GB is killed with the whole lane (status 137;
`RUSTY_PPTX_MEMORY_MB` replaces the ceiling, 0 turns it off). Outside CI, `-n auto` needs
PYTEST_XDIST_AUTO_NUM_WORKERS.

`--update-pending` rewrites contracts/pending-passing.txt (additions only; needs the candidate wheel).
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import lane_lock

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.append(str(REPO))

from tests.oracle import memory_cap

LANES = ("standard", "wheel", "hooks", "validity")
# A compiler a test starts may need more than a test process ever should.
COMPILERS = ("cargo", "rustc", "clippy-driver", "cc", "clang", "ld")
ALL_CORES = ("-nauto", "-n=auto", "--numprocesses=auto")


def command(lane: str, args: list[str]) -> list[str]:
    if lane not in LANES:
        raise SystemExit(f"unknown lane {lane!r}; choose one of {', '.join(LANES)}")
    if any(a == "--lane" or a.startswith("--lane=") for a in args):
        raise SystemExit("the lane is the first argument; do not pass --lane")
    return [
        sys.executable,
        "-m",
        "pytest",
        "--lane",
        lane,
        "--strict-markers",
        "-p",
        "no:cacheprovider",
    ] + args


def takes_every_core(args: list[str]) -> bool:
    spaced = any(
        flag in ("-n", "--numprocesses") and value == "auto"
        for flag, value in zip(args, args[1:])
    )
    capped = os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS") or os.environ.get("CI")
    return not capped and (spaced or any(a in ALL_CORES for a in args))


def run_capped(argv: list[str]) -> int:
    """Run the lane; kill it, status 137, when a process of it passes the memory ceiling."""
    proc = subprocess.Popen(argv, cwd=REPO)
    try:
        while True:
            try:
                return proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                why = memory_cap.over(proc.pid, spare=COMPILERS)
            if why:
                memory_cap.kill_tree(proc.pid)
                proc.wait()
                print(f"killed the lane: {why}", file=sys.stderr)
                return 137
    finally:
        if proc.poll() is None:
            proc.kill()


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    if takes_every_core(argv[1:]):
        print(
            "refused: `-n auto` takes every core of a shared machine; "
            "export PYTEST_XDIST_AUTO_NUM_WORKERS=N",
            file=sys.stderr,
        )
        return 2
    with lane_lock.held(f"scripts/test.py {argv[0]}"):
        return run_capped(command(argv[0], argv[1:]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
