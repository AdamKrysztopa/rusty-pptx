"""What the stateful tests share: a runner on the lane's own sides."""

from __future__ import annotations

import pytest

from tests.oracle import harness
from tests.stateful.machine import Counterexample, Runner, differences


def runner(request) -> Runner:
    """The runner for this lane: `--oracle-self` puts python-pptx on both sides."""
    lanes = request.config._differential
    if lanes.lane == "perturb":
        pytest.fail("the stateful tests have no --perturb lane", pytrace=False)
    if lanes.lane == "candidate" and lanes.candidate.expect_source_hash is None:
        lanes.verify_candidate()
    return Runner(lanes.oracle, lanes.candidate, job_timeout=lanes.timeout)


def oracle_only(request) -> Runner:
    lanes = request.config._differential
    side = harness.oracle_side(lanes.oracle.python)
    return Runner(side, side, job_timeout=lanes.timeout)


def agree(request, program: dict) -> None:
    ((oracle, candidate),) = runner(request).run([program])
    diffs = differences(oracle, candidate)
    if diffs:
        raise Counterexample(program, diffs)
