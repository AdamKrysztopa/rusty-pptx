"""Threads sharing packages: a hang fails the test, as do a crash, an exception and a shape lost
or doubled between two packages. Reading a package while another thread moves elements out of it
is an open finding (test_t33a_findings.py), so no scenario here does that.

    RUSTY_PPTX_THREAD_ROUNDS    iterations of every thread's loop (default 200)
    RUSTY_PPTX_THREAD_TIMEOUT   seconds before a scenario counts as hung (default 120)
"""

from __future__ import annotations

import os
import pathlib
import sys

import pytest

from tests import child_watch

HARNESS = pathlib.Path(__file__).resolve().with_name("thread_stress_harness.py")
ROUNDS = int(os.environ.get("RUSTY_PPTX_THREAD_ROUNDS", "200"))
TIMEOUT = float(os.environ.get("RUSTY_PPTX_THREAD_TIMEOUT", "120"))
THREADS = {"one_package": 8, "adoption": 9, "mixed": 13}
"""Loops each scenario runs; every one counts one operation a round."""


def stress(scenario: str, timeout: float, repeats: int = 1) -> child_watch.Verdict:
    argv = [sys.executable, "-I", str(HARNESS), scenario, str(ROUNDS)]
    argv += [str(max(timeout - 2, 1)), str(repeats)]
    return child_watch.run(argv, timeout)


@pytest.mark.parametrize("scenario", THREADS)
def test_threads_over_shared_packages(scenario):
    assert ROUNDS > 0, f"RUSTY_PPTX_THREAD_ROUNDS={ROUNDS} gives the threads no work"
    verdict = stress(scenario, TIMEOUT)
    done = f"ok {THREADS[scenario] * ROUNDS}\n"
    assert verdict.kind == "ok" and verdict.stdout == done, (
        f"{scenario}: {verdict.kind} (exit {verdict.code}) after {verdict.seconds:.0f} s\n"
        f"wanted {done!r}, got {verdict.stdout!r}\n{verdict.stderr[-4000:]}"
    )
    print(f"{scenario}: {verdict.stdout.strip()} in {verdict.seconds:.1f} s")


def test_a_deadlocked_child_is_reported_as_a_hang_with_its_stacks():
    verdict = stress("planted_deadlock", 8)
    assert verdict.kind == "hang", verdict
    assert "planted_deadlock" in verdict.stderr


@pytest.mark.parametrize(
    "scenario, kind", [("planted_failure", "error"), ("planted_crash", "crash")]
)
def test_a_failing_child_is_told_apart(scenario, kind):
    verdict = stress(scenario, 60)
    assert verdict.kind == kind, verdict


def test_a_child_over_the_memory_ceiling_is_killed(monkeypatch):
    monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "200")
    grow = "import time\nblocks = bytearray(b'x') * (400 << 20)\ntime.sleep(30)"
    verdict = child_watch.run([sys.executable, "-I", "-c", grow], 30)
    assert verdict.kind == "memory" and verdict.seconds < 25, verdict


@pytest.mark.parametrize(
    ("rounds", "stdout"),
    [(0, "ok 0\n"), (-1, "ok 0\n"), (200, "ok 0\n"), (200, "ok 1599\n")],
    ids=["no rounds", "negative rounds", "nothing done", "one operation short"],
)
def test_a_run_short_of_its_workload_fails(monkeypatch, rounds, stdout):
    done = child_watch.Verdict("ok", 0, stdout, "", 0.1)
    monkeypatch.setitem(globals(), "ROUNDS", rounds)
    monkeypatch.setattr(child_watch, "run", lambda argv, timeout: done)
    with pytest.raises(AssertionError):
        test_threads_over_shared_packages("one_package")
