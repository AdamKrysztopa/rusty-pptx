"""The state machine: edits, saves and reopenings, replayed in both libraries and compared after
every step.

Budgets come from the environment, and the defaults are the smoke run:

    RUSTY_PPTX_STATEFUL_EXAMPLES  programs per Hypothesis round (default 220)
    RUSTY_PPTX_STATEFUL_STEPS     steps per program, at most (default 30)
    RUSTY_PPTX_STATEFUL_SECONDS   the whole run's budget, shrinking included (default 120)
    RUSTY_PPTX_STATEFUL_ROUNDS    rounds at most; 0 starts them while there is time (default 1)
    RUSTY_PPTX_STATEFUL_SEED      seed of the first round (default 0)

A failure prints the shrunk program; `python -m tests.stateful.machine emit program.json name`
writes it into `regressions/` as a plain test.
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import runpy
import sys
import time

import pytest

from tests.oracle import harness
from tests.oracle.plugin import MANIFEST_ENV, record_artifacts
from tests.stateful import fake_suite, pptx_suite
from tests.stateful.machine import (
    Counterexample,
    Runner,
    differences,
    regression_source,
    run_machine,
    sweep_program,
)
from tests.stateful.support import oracle_only, runner

FAKES = str(pathlib.Path(__file__).resolve().parents[1] / "oracle" / "fakes")


def _fake(root: str) -> harness.Side:
    return harness.Side(
        root, sys.executable, root, require_site_packages=False, extra_path=[FAKES]
    )


def test_replay_is_deterministic(request):
    program = sweep_program(list(pptx_suite.ops().values()), 1)
    side = oracle_only(request)
    ((first, _),) = side.run([program])
    ((second, _),) = side.run([program])
    assert differences(first, second) == []
    saved = [n for n in first.artifacts if n.startswith("out/step")]
    assert len(saved) > len(program["steps"]) * 0.9


def test_planted_difference_is_found():
    planted = Runner(
        _fake("fakelib_a"), _fake("fakelib_b"), suite="tests.stateful.fake_suite"
    )
    with pytest.raises(Counterexample) as caught:
        run_machine(
            planted,
            fake_suite.ops(),
            ("none",),
            examples=30,
            steps=6,
            seed=0,
            seconds=120,
        )
    assert caught.value.program["steps"] == [["fake", "bump", {"by": -1}]]


def test_a_harness_defect_in_a_rule_is_not_an_outcome():
    side = _fake("fakelib_a")
    broken = Runner(side, side, suite="tests.stateful.broken_suite")
    with pytest.raises(harness.HarnessError, match="raised outside a recorded call"):
        broken.run([{"deck": "none", "steps": [["broken", "typo", {}]]}])


def _step(area: str, operation: str, /, **values) -> list:
    return [area, operation, values]


VALID = {
    "text-tables": [
        _step(
            "text",
            "frame_text",
            slide=0,
            frame=2,
            value="Zażółć\ngęślą",
            repeat=1,
        ),
        _step(
            "text",
            "font_flag",
            slide=0,
            frame=2,
            para=1,
            run=0,
            name="bold",
            value=True,
            of="run",
        ),
        _step(
            "tables",
            "add_table",
            slide=1,
            rows=3,
            cols=2,
            x=12700,
            cx=914400,
            cy=914400,
        ),
        _step(
            "tables", "merge", slide=0, table=0, row=0, col=0, other_row=1, other_col=1
        ),
        _step("slides", "reopen"),
        _step("notes", "notes_text", slide=1, value="note"),
    ],
    "shapes-pictures-charts": [
        _step(
            "shapes",
            "add_shape",
            slide=0,
            container=0,
            kind="CHEVRON",
            x=1,
            y=2,
            cx=914400,
            cy=914400,
        ),
        _step(
            "shapes",
            "freeform",
            slide=0,
            container=0,
            points=4,
            close=True,
            once=True,
            scale=100.0,
            x=0,
            y=0,
        ),
        _step(
            "pictures",
            "add_picture",
            slide=1,
            container=0,
            kind=4,
            width=2,
            x=0,
            cx=914400,
            cy=None,
        ),
        _step(
            "charts",
            "add_category_chart",
            slide=1,
            kind="LINE_MARKERS",
            categories=3,
            series=2,
            value=-2.5,
            name="s",
            once=False,
            x=0,
        ),
        _step(
            "placeholders",
            "insert",
            slide=1,
            at=0,
            method="insert_picture",
            kind=0,
            rows=1,
            cols=1,
            keep=False,
        ),
        _step("actions", "target_slide", slide=0, shape=1, other=1, clear=False),
        _step(
            "dml",
            "gradient",
            owner="shape",
            slide=0,
            shape=0,
            angle=45.5,
            stop=1,
            position=0.5,
            rgb="123abc",
        ),
    ],
}


@pytest.mark.parametrize("name", sorted(VALID))
def test_saved_decks_agree_and_are_listed_for_validation(request, name):
    program = {"deck": "rich", "steps": VALID[name]}
    ((oracle, candidate),) = runner(request).run([program])
    assert differences(oracle, candidate) == []
    ends = [r["value"]["v"] for r in oracle.results if r["label"].endswith(":end")]
    assert "skipped" not in ends and len(ends) == len(program["steps"])
    manifest = os.environ.get(MANIFEST_ENV)
    if manifest:
        last = f"out/step{len(program['steps']):03}.pptx"
        record_artifacts(
            pathlib.Path(manifest),
            f"stateful:{name}",
            *(
                dataclasses.replace(o, artifacts={last: o.artifacts[last]})
                for o in (oracle, candidate)
            ),
        )


def test_an_emitted_regression_runs_as_a_test(request, tmp_path):
    program = {"deck": "default", "steps": [_step("slides", "add_slide", layout=1)]}
    path = tmp_path / "emitted.py"
    path.write_text(regression_source(program, "emitted"), "utf-8")
    runpy.run_path(str(path))["test_emitted"](request)


def test_state_machine_smoke(request):
    examples = int(os.environ.get("RUSTY_PPTX_STATEFUL_EXAMPLES", "220"))
    steps = int(os.environ.get("RUSTY_PPTX_STATEFUL_STEPS", "30"))
    seconds = float(os.environ.get("RUSTY_PPTX_STATEFUL_SECONDS", "120"))
    limit = int(os.environ.get("RUSTY_PPTX_STATEFUL_ROUNDS", "1"))
    seed = int(os.environ.get("RUSTY_PPTX_STATEFUL_SEED", "0"))
    side = runner(request)
    print(f"budget: {examples=} {steps=} {seconds=} {limit=} {seed=}", flush=True)
    started = time.monotonic()
    rounds = run_machine(
        side,
        pptx_suite.ops(),
        pptx_suite.DECKS,
        examples=examples,
        steps=steps,
        seed=seed,
        seconds=seconds,
        rounds=limit,
    )
    print(
        f"ran {rounds} round(s), {side.replays} programs, {side.steps} steps in "
        f"{time.monotonic() - started:.1f} s; {side.cut} replay(s) cut by the budget; "
        f"known findings met: {side.known_hits}"
    )
    assert side.steps > 0
