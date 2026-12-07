"""scripts/test.py keeps a lane inside the machine: capped workers and a memory ceiling."""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

from tests.oracle import memory_cap

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
SPEC = importlib.util.spec_from_file_location("lane_runner", REPO / "scripts/test.py")
lane_runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lane_runner)

HOG = "held = list(range(20_000_000)); import time; time.sleep(5)"


@pytest.fixture
def started(monkeypatch):
    calls: list = []
    monkeypatch.setattr(lane_runner, "run_capped", lambda argv: calls.append(argv) or 0)
    monkeypatch.delenv("PYTEST_XDIST_AUTO_NUM_WORKERS", raising=False)
    monkeypatch.delenv("CI", raising=False)
    return calls


@pytest.mark.parametrize(
    "args",
    [["-n", "auto"], ["-nauto"], ["--numprocesses", "auto"], ["--numprocesses=auto"]],
)
def test_all_cores_are_refused_without_a_worker_cap(started, capsys, args):
    assert lane_runner.main(["standard", *args]) == 2
    assert "PYTEST_XDIST_AUTO_NUM_WORKERS" in capsys.readouterr().err
    assert started == []


@pytest.mark.parametrize(
    ("variable", "args"),
    [
        ("PYTEST_XDIST_AUTO_NUM_WORKERS", ["-n", "auto"]),
        ("CI", ["-n", "auto"]),
        (None, ["-n", "3"]),
        (None, []),
    ],
)
def test_a_capped_lane_starts(started, monkeypatch, variable, args):
    if variable:
        monkeypatch.setenv(variable, "3")
    assert lane_runner.main(["standard", *args]) == 0
    assert len(started) == 1


if sys.platform in ("darwin", "linux"):

    def test_a_lane_process_over_the_memory_ceiling_is_killed(monkeypatch, capsys):
        monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "300")
        assert lane_runner.run_capped([sys.executable, "-c", HOG]) == 137
        assert "over the ceiling of 300 MB" in capsys.readouterr().err

    def test_a_lane_under_the_ceiling_keeps_its_exit_status():
        assert (
            lane_runner.run_capped([sys.executable, "-c", "raise SystemExit(3)"]) == 3
        )

    def test_spared_programs_are_not_measured(monkeypatch):
        monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "1")
        me = pathlib.Path(sys.executable).name
        assert (
            memory_cap.over(memory_cap.os.getpid(), spare=(me, "python", "Python"))
            is None
        )
        assert memory_cap.over(memory_cap.os.getpid()) is not None
