"""Whole runs are bounded: parents under the memory ceiling and a wall clock, builds under a wall
clock, logs kept on disk, and the state machine's budget over generation and shrinking alike."""

from __future__ import annotations

import importlib.util
import os
import pathlib
import subprocess
import sys
import time
import types

import pytest

from tests import child_watch, lanes
from tests.oracle import harness, memory_cap, outcome
from tests.stateful import fake_suite, machine

REPO = pathlib.Path(__file__).resolve().parents[2]


def fuzz_runner():
    sys.path.insert(0, str(REPO / "fuzz"))
    try:
        spec = importlib.util.spec_from_file_location(
            "fuzz_run", REPO / "fuzz" / "run.py"
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(REPO / "fuzz"))
    return module


def gone(pid: int) -> bool:
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_a_build_past_its_wall_clock_is_killed_with_its_tree(monkeypatch, tmp_path):
    cargo = tmp_path / "cargo"
    cargo.write_text(
        '#!/bin/sh\nsleep 60 &\necho $! > "$BUILD_PID_FILE"\nwait\n'
        'echo completed > "$BUILD_COMPLETION_FILE"\n'
    )
    cargo.chmod(0o755)
    pid_file = tmp_path / "pid"
    completion_file = tmp_path / "completed"
    monkeypatch.setenv("BUILD_PID_FILE", str(pid_file))
    monkeypatch.setenv("BUILD_COMPLETION_FILE", str(completion_file))
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    fuzz = fuzz_runner()
    monkeypatch.setattr(fuzz, "BUILD_TIMEOUT", 1, raising=False)
    elapsed = 0

    def wait_for_build_child(_poll_interval):
        nonlocal elapsed
        deadline = time.monotonic() + 30
        while not pid_file.exists() or not pid_file.read_text().strip():
            assert time.monotonic() < deadline, (
                "the stand-in cargo did not start its child"
            )
            time.sleep(0.01)
        # Cross the watchdog deadline only after the process tree exists.
        elapsed = 2

    monkeypatch.setattr(
        child_watch,
        "time",
        types.SimpleNamespace(monotonic=lambda: elapsed, sleep=wait_for_build_child),
    )
    with pytest.raises(SystemExit, match="build.*hang"):
        fuzz.build("xml_parse", False)
    assert gone(int(pid_file.read_text()))
    assert not completion_file.exists(), (
        "the stand-in cargo completed without being killed"
    )


def test_the_fuzz_runner_runs_under_the_guard(monkeypatch):
    fuzz = fuzz_runner()

    def unguarded(*args, **kwargs):
        raise AssertionError("ran outside the guard")

    monkeypatch.setattr(fuzz.seeds, "build", unguarded)
    monkeypatch.setattr(fuzz, "build", unguarded)
    seen = []
    monkeypatch.setattr(
        child_watch,
        "guard",
        lambda argv, timeout, **kw: seen.append((argv, timeout)) or 7,
        raising=False,
    )
    assert fuzz.main(["xml_parse", "--seconds", "60"]) == 7
    ((argv, timeout),) = seen
    assert argv[1:] == [str(REPO / "fuzz" / "run.py"), "xml_parse", "--seconds", "60"]
    assert 60 < timeout < 3600


@pytest.mark.parametrize("command", ["explore", "run", "emit"])
def test_every_state_machine_command_runs_under_the_guard(
    monkeypatch, tmp_path, command
):
    def unguarded(*args, **kwargs):
        raise AssertionError("ran outside the guard")

    monkeypatch.setattr(machine, "local_runner", unguarded)
    seen = []
    monkeypatch.setattr(
        child_watch,
        "guard",
        lambda argv, timeout, **kw: seen.append((argv, timeout)) or 7,
        raising=False,
    )
    argv = {
        "explore": ["explore", "--cases", "0", "--out", str(tmp_path)],
        "run": ["run", str(tmp_path / "p.json")],
        "emit": ["emit", str(tmp_path / "p.json"), "name"],
    }[command]
    assert machine.main(argv) == 7
    ((guarded, timeout),) = seen
    assert guarded[1:] == ["-m", "tests.stateful.machine", *argv]
    assert 0 < timeout < 3600


GUARDED = """
import sys, time
sys.path.insert(0, {repo!r})
from tests import child_watch

code = child_watch.guard([sys.executable, __file__], {timeout})
if code is not None:
    sys.exit(code)
{body}
print("survived", flush=True)
"""


@pytest.mark.parametrize(
    "kind, timeout, body",
    [
        ("memory", 30, "blocks = bytearray(b'x') * (400 << 20)\ntime.sleep(20)"),
        ("hang", 2, "time.sleep(20)"),
    ],
)
def test_a_guarded_parent_is_killed_from_outside(
    monkeypatch, tmp_path, kind, timeout, body
):
    script = tmp_path / "parent.py"
    script.write_text(GUARDED.format(repo=str(REPO), timeout=timeout, body=body))
    monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "200")
    started = time.monotonic()
    # No outer watcher: the guard under test is the only thing that bounds the script.
    done = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 137 and f"killed: {kind}" in done.stderr, done
    assert "survived" not in done.stdout and time.monotonic() - started < 15


def test_only_the_end_of_a_childs_output_is_read_back(tmp_path):
    noisy = (
        "import sys\nfor n in range(100000):\n    print(n, 'x' * 40, file=sys.stderr)"
    )
    verdict = child_watch.run([sys.executable, "-I", "-c", noisy], 60)
    assert verdict.kind == "ok" and verdict.stderr.rstrip().endswith(
        "99999 " + "x" * 40
    )
    assert len(verdict.stderr) <= 1 << 16


def test_the_fuzz_log_is_scanned_line_by_line(tmp_path):
    log = tmp_path / "run.log"
    log.write_text(
        "#100: cov: 1 oom/timeout/crash: 0/0/0\n"
        "thread '<unnamed>' (1) panicked at /x/model.rs:184:67:\n"
        "attempt to subtract with overflow\n"
        "thread '<unnamed>' (2) panicked at /x/model.rs:184:67:\n"
        "#250: cov: 2 oom/timeout/crash: 0/1/2\n"
        "stat::peak_rss_mb:              56\n"
    )
    found = fuzz_runner().scan(log)
    assert found.stats == {"peak_rss_mb": "56"}
    assert found.panics == {"/x/model.rs:184": 2}
    assert (found.forked, found.units) == (("0", "1", "2"), "250")


class Slow:
    def __init__(self, seconds: float, fails: bool):
        self.seconds, self.fails, self.checks = seconds, fails, 0

    def check(self, program):
        self.checks += 1
        time.sleep(self.seconds)
        if self.fails:
            raise AssertionError("planted failure")


def run(runner, seconds: float, examples: int = 100) -> float:
    started = time.monotonic()
    machine.run_machine(
        runner,
        fake_suite.ops(),
        ("none",),
        examples=examples,
        steps=4,
        seed=0,
        seconds=seconds,
    )
    return time.monotonic() - started


class SteppedClock:
    """A clock that moves only when a check spends time, so the budget cannot expire during
    Hypothesis start-up on a loaded runner."""

    def __init__(self):
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now


class Stepping(Slow):
    def __init__(self, clock: SteppedClock, seconds: float):
        super().__init__(seconds, fails=False)
        self.clock = clock

    def check(self, program):
        self.checks += 1
        self.clock.now += self.seconds


def test_the_budget_stops_a_round_part_way(monkeypatch):
    clock = SteppedClock()
    monkeypatch.setattr(machine, "time", clock)
    runner = Stepping(clock, 0.05)
    machine.run_machine(
        runner, fake_suite.ops(), ("none",), examples=100, steps=4, seed=0, seconds=0.5
    )
    assert 0 < runner.checks < 30


def test_the_budget_stops_shrinking_and_keeps_the_failure():
    started = time.monotonic()
    with pytest.raises(AssertionError, match="planted failure"):
        run(Slow(0.3, fails=True), 0.5)
    assert time.monotonic() - started < 2.5


def test_a_run_without_a_budget_is_refused():
    with pytest.raises(ValueError, match="budget"):
        run(Slow(0, fails=False), 0)


def replaying(monkeypatch, status: str) -> list:
    timeouts = []

    def run_pair(oracle, candidate, jobs, job_timeout):
        timeouts.append(job_timeout)
        finished = outcome.Outcome(trace=["return"])
        return [finished], [outcome.Outcome(trace=["return"], status=status)]

    monkeypatch.setattr(harness, "run_pair", run_pair)
    return timeouts


def test_a_replay_gets_no_more_than_the_budget_has_left(monkeypatch):
    timeouts = replaying(monkeypatch, "ok")
    runner = machine.Runner(None, None)
    runner.deadline = time.monotonic() + 7
    runner.check({"deck": "rich", "steps": []})
    runner.deadline = time.monotonic() + 0.1
    runner.check({"deck": "rich", "steps": []})
    assert 5 < timeouts[0] <= 7 and timeouts[1] == 5


def test_a_replay_the_budget_cut_short_is_counted_not_reported(monkeypatch):
    replaying(monkeypatch, "timeout")
    runner = machine.Runner(None, None)
    runner.deadline = time.monotonic() + 7
    runner.check({"deck": "rich", "steps": []})
    assert runner.cut == 1
    runner.deadline = None
    with pytest.raises(machine.Counterexample, match="candidate run timeout"):
        runner.check({"deck": "rich", "steps": []})


def refusal():
    return pytest.raises(RuntimeError, match="refusing to run.*cannot be measured")


@pytest.fixture(params=["win32", "no reading"])
def unmeasured(monkeypatch, request):
    if request.param == "win32":
        monkeypatch.setattr(sys, "platform", "win32")
    else:
        monkeypatch.setattr(memory_cap, "footprint", lambda pid: 0)
    monkeypatch.delenv(child_watch.GUARD, raising=False)


def test_no_child_starts_where_memory_cannot_be_measured(unmeasured, monkeypatch):
    def started(*args, **kwargs):
        raise AssertionError("a child was started")

    monkeypatch.setattr(subprocess, "Popen", started)
    with refusal():
        child_watch.run([sys.executable, "-c", "pass"], 10)


def test_no_replay_starts_where_memory_cannot_be_measured(unmeasured, monkeypatch):
    def started(*args, **kwargs):
        raise AssertionError("workers were started")

    monkeypatch.setattr(harness, "run_pair", started)
    with refusal():
        machine.Runner(None, None).run([{"deck": "rich", "steps": []}])


@pytest.mark.parametrize("entry", ["fuzz runner", "explore"])
def test_a_command_refuses_with_the_reason(
    unmeasured, monkeypatch, capsys, tmp_path, entry
):
    def started(*args, **kwargs):
        raise AssertionError("ran unbounded")

    monkeypatch.setattr(subprocess, "Popen", started)
    monkeypatch.setattr(machine, "local_runner", started)
    if entry == "fuzz runner":
        fuzz = fuzz_runner()
        monkeypatch.setattr(fuzz.seeds, "build", started)
        status = fuzz.main(["xml_parse"])
    else:
        status = machine.main(["explore", "--cases", "0", "--out", str(tmp_path)])
    assert status == 2
    assert "refusing to run" in capsys.readouterr().err


HARNESS_TESTS = (
    "tests/stateful",
    "tests/stateful/test_rules.py",
    "tests/test_thread_stress.py",
    "tests/test_churn.py",
    "tests/test_t33a_findings.py",
)


@pytest.mark.parametrize(
    "platform, ignored", [("win32", True), ("darwin", None), ("linux", None)]
)
def test_the_harness_tests_are_collected_where_memory_is_measured(
    monkeypatch, platform, ignored
):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("RUSTY_PPTX_CHURN_CYCLES", "10000")
    config = types.SimpleNamespace(getoption=lambda name: "standard")
    for name in HARNESS_TESTS:
        assert lanes.pytest_ignore_collect(REPO / name, config) is ignored, name
    assert lanes.pytest_ignore_collect(REPO / "tests/test_lanes.py", config) is None


THREE_GIB = 3 * 2**30


@pytest.mark.parametrize("asked", ["6144", "0"])
def test_a_harness_child_is_never_allowed_over_two_gib(monkeypatch, asked):
    monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", asked)
    monkeypatch.setattr(memory_cap, "footprint", lambda pid: THREE_GIB)
    verdict = child_watch.run([sys.executable, "-c", "import time; time.sleep(20)"], 3)
    assert verdict.kind == "memory" and "ceiling of 2048 MB" in verdict.why, verdict


def test_a_harness_child_keeps_a_lower_ceiling_it_is_given(monkeypatch):
    monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "100")
    monkeypatch.setattr(memory_cap, "footprint", lambda pid: 200 * 2**20)
    verdict = child_watch.run([sys.executable, "-c", "import time; time.sleep(20)"], 3)
    assert verdict.kind == "memory" and "ceiling of 100 MB" in verdict.why, verdict


@pytest.mark.parametrize("asked", ["6144", "0"])
def test_no_worker_starts_under_a_ceiling_over_two_gib(monkeypatch, asked):
    def started(*args, **kwargs):
        raise AssertionError("workers were started")

    monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", asked)
    monkeypatch.setattr(harness, "run_pair", started)
    with pytest.raises(RuntimeError, match="refusing to run.*2048 MB"):
        machine.Runner(None, None).run([{"deck": "rich", "steps": []}])


def test_minimising_stops_when_the_budget_is_spent():
    runner = machine.Runner(None, None, deadline=time.monotonic() - 1)

    def replayed(programs):
        raise AssertionError("replayed past the budget")

    runner.run = replayed
    program = {"deck": "rich", "steps": [["a", "b", {}]] * 4}
    assert machine.minimise(runner, program, "key") == program
