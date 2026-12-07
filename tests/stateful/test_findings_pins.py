"""The memory regression of tests/test_t33a_findings.py and the churn gate fail on what they
guard: they run over stubbed reports, no library and no child."""

from __future__ import annotations

import types

import pytest

from tests import test_churn
from tests import test_t33a_findings as findings


def rejected(regression) -> None:
    with pytest.raises(AssertionError):
        regression()


def report(per_cycle: int, cycles: int, base: int = 20_000_000, step: int = 0) -> dict:
    """`step`: bytes held from the middle of the run on, beside the growth."""
    return {
        "library": "stub",
        "samples": [
            [n, base + n * per_cycle + (step if n >= cycles // 2 else 0)]
            for n in range(cycles // 100, cycles + 1, cycles // 100)
        ],
        "slides": 1,
        "shapes": 0,
        "parts": 22,
        "live": {},
        "peak": 0,
        "peak_rss": 0,
        "seconds": 1.0,
    }


F5 = findings.test_adding_and_removing_a_shape_does_not_grow_memory


@pytest.mark.parametrize("per_cycle, flat", [(0, True), (2_000, False)])
def test_the_shape_growth_regression_asks_for_flat_memory(monkeypatch, per_cycle, flat):
    monkeypatch.setattr(findings, "churn", lambda side, n, *kinds: report(per_cycle, n))
    if flat:
        F5()
    else:
        rejected(F5)


def test_the_shape_growth_regression_fails_where_nothing_was_measured(monkeypatch):
    unread = report(0, 8000, base=0)
    monkeypatch.setattr(findings, "churn", lambda side, n, *kinds: unread)
    rejected(F5)


def churned(**change) -> dict:
    return {
        **report(0, 10_000),
        "library": "x",
        "live": {"SlidePart": 1},
        "peak": 50_000_000,
        **change,
    }


@pytest.mark.parametrize(
    "candidate, found",
    [
        pytest.param(churned(), set(), id="the same"),
        pytest.param(churned(live={"SlidePart": 2}), {"retained"}, id="one part kept"),
        pytest.param(churned(peak=50_000_001), {"higher"}, id="a higher peak only"),
        pytest.param(
            churned(after=[["saved", 1_000_000_000]]),
            {"higher"},
            id="higher while saving only",
        ),
        pytest.param(
            churned(samples=report(7_800, 10_000)["samples"]),
            {"grows", "higher"},
            id="growth",
        ),
    ],
)
def test_each_churn_fault_has_its_own_verdict(candidate, found):
    assert set(test_churn.judge(churned(), candidate)) == found


@pytest.mark.parametrize(
    "candidate, error",
    [
        pytest.param(churned(), None, id="flat"),
        pytest.param(
            churned(live={"SlidePart": 2}), test_churn.Findings, id="a part kept"
        ),
        pytest.param(churned(slides=2), AssertionError, id="a wrong saved deck"),
    ],
)
def test_the_churn_gate_judges_what_the_children_report(monkeypatch, candidate, error):
    sides = {"oracle": churned(), "candidate": candidate}
    monkeypatch.setattr(test_churn, "churn", lambda side, n, *extra: sides[side])
    monkeypatch.setattr(test_churn, "CYCLES", 10_000)
    gate = test_churn.test_churn_stays_at_or_below_upstream
    if error is None:
        gate("shapes", None)
    else:
        with pytest.raises(error) as caught:
            gate("shapes", None)
        assert type(caught.value) is error


@pytest.mark.parametrize(
    "oracle, candidate, found",
    [
        (9_000_000, 9_000_000, None),
        (9_000_000, 9_000_001, "in_use"),
        # A platform without the measure must not pass the row.
        (None, None, "unmeasured"),
        (9_000_000, None, "unmeasured"),
        (None, 9_000_000, "unmeasured"),
        (9_000_000, 0, "unmeasured"),
    ],
)
def test_the_loaded_row_judges_what_malloc_has_out(
    monkeypatch, oracle, candidate, found
):
    sides = {
        "oracle": churned(in_use=oracle),
        "candidate": churned(in_use=candidate),
    }
    monkeypatch.setattr(test_churn, "churn", lambda side, n, *extra: sides[side])
    request = types.SimpleNamespace(getfixturevalue=lambda name: "heavy.pptx")
    gate = test_churn.test_churn_stays_at_or_below_upstream
    if found:
        with pytest.raises(test_churn.Findings, match=found):
            gate("loaded", request)
    else:
        gate("loaded", request)


@pytest.mark.parametrize("fault", ["final footprint", "in_use"])
def test_chart_churn_rejects_a_higher_endpoint_after_a_lower_peak(monkeypatch, fault):
    oracle = churned(in_use=9_000_000, peak=55_000_000)
    oracle["samples"][0] = [100, 21_000_000]
    candidate = churned(in_use=9_000_000)
    if fault == "final footprint":
        candidate["samples"] = candidate["samples"][:-1] + [[10_000, 20_000_001]]
    else:
        candidate["in_use"] += 1
    reports = {"oracle": oracle, "candidate": candidate}
    monkeypatch.setattr(test_churn, "churn", lambda side, n, *extra: reports[side])
    monkeypatch.setattr(test_churn, "CYCLES", 10_000)
    with pytest.raises(test_churn.Findings, match=fault):
        test_churn.test_churn_stays_at_or_below_upstream("chart-shape", None)


@pytest.mark.parametrize("side", [0, 1], ids=["upstream", "candidate"])
@pytest.mark.parametrize(
    "unread",
    [
        {"peak": 0},
        {"samples": [[i, 0] for i in range(1, 31)]},
        {"after": [["saved", 0]]},
    ],
    ids=["no peak", "no samples", "no footprint after saving"],
)
def test_a_footprint_the_platform_does_not_give_is_no_pass(side, unread):
    reports = [churned(), churned()]
    reports[side] = churned(**unread)
    assert "unmeasured" in test_churn.judge(*reports)
