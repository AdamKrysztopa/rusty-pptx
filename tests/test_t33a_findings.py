"""The fixed findings of the T33a harnesses that need a child process. The state-machine ones are
in tests/stateful/regressions/."""

from __future__ import annotations

from tests.test_churn import FLAT, churn, late_rise, summary
from tests.test_thread_stress import ROUNDS, stress


def test_reading_while_another_thread_moves_shapes_between_packages():
    """T33a-F1: reads failed with "stale node" while the shape moved."""
    repeats = 200
    assert ROUNDS > 0, f"F1 needs positive rounds, got {ROUNDS}"
    verdict = stress("read_during_adoption", 240, repeats=repeats)
    assert verdict.kind == "ok" and verdict.stdout == f"ok {3 * ROUNDS * repeats}\n", (
        f"{verdict.kind} (exit {verdict.code})\n{verdict.stderr[-3000:]}"
    )


def test_adding_and_removing_a_shape_does_not_grow_memory():
    """T33a-F5, the removed-element half: 2 KB a cycle before the fix."""
    report = churn("candidate", 8000, "shapes")
    assert all(held for _, held in report["samples"]), "unmeasured: no footprint"
    assert late_rise(report) <= FLAT, summary(report)


def test_f1_rejects_a_short_operation_count(monkeypatch):
    import pytest

    from tests.child_watch import Verdict

    monkeypatch.setitem(
        globals(), "stress", lambda *a, **kw: Verdict("ok", 0, "ok 0\n", "", 0.1)
    )
    with pytest.raises(AssertionError):
        test_reading_while_another_thread_moves_shapes_between_packages()
