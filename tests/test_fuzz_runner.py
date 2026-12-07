"""The fuzz wrapper certifies the requested run only after libFuzzer finishes it."""

import argparse
import importlib
from pathlib import Path

import pytest

from tests import child_watch


@pytest.mark.parametrize(
    ("log", "elapsed", "expected"),
    [
        ("==1== libFuzzer: exiting as requested\n", 2, 1),
        ("Done 100 runs in 2 second(s)\n", 7, 1),
        ("Done 100 runs in 7 second(s)\n", 7, 0),
    ],
)
def test_fuzz_exit_zero_also_requires_a_complete_budget(
    monkeypatch, tmp_path, log, elapsed, expected
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "fuzz"))
    runner = importlib.import_module("fuzz.run")
    monkeypatch.setattr(runner, "build", lambda *args: Path("libfuzzer"))
    monkeypatch.setattr(runner, "output", lambda *args: "test toolchain")
    monkeypatch.setattr(runner.seeds, "build", lambda *args: 1)

    def finished(*args, **kwargs):
        kwargs["log"].write_text(log, encoding="utf-8")
        return child_watch.Verdict("ok", 0, "", log, elapsed)

    monkeypatch.setattr(child_watch, "run", finished)
    options = argparse.Namespace(
        target="xpath",
        seconds=6,
        seed=33,
        out=tmp_path,
        keep_going=False,
        shipped=False,
    )
    assert runner.fuzz(options, []) == expected
