"""Churn harness regressions, collected without the expensive churn opt-in."""

import sys

import pytest

from tests.churn_child import malloc_in_use
from tests.oracle import harness
from tests.test_churn import churn, high_water, late_rise


def test_the_measurements_read_a_rise_and_a_flat_line():
    flat = {"samples": [[i, 40_000_000] for i in range(1, 31)]}
    rising = {"samples": [[i * 1000, 40_000_000 + i * 1_000_000] for i in range(1, 31)]}
    assert late_rise(flat) == 0 and high_water(flat) == 40_000_000
    assert late_rise(rising) == pytest.approx(9_000_000)
    saving = {**flat, "after": [["saved", 90_000_000]]}
    assert high_water(saving) == 90_000_000 and late_rise(saving) == 0


def test_chart_churn_releases_parts_without_cyclic_gc():
    if sys.platform not in ("darwin", "linux") or malloc_in_use() is None:
        pytest.skip("malloc bytes in use are unavailable")
    # Measure after one-time chart and ZIP allocations in the same child.
    report = churn(
        "candidate", 128, "chart-shape", "without-gc", source_hash=harness.source_hash()
    )
    warm, ends = report["warm_in_use"], report["before_collection"]
    assert warm and ends, "malloc bytes in use could not be measured"
    assert ends - warm <= 512 * 1024, (
        f"chart churn malloc bytes in use grew from {warm:,} at one cycle "
        f"to {ends:,} at 128 cycles without cyclic GC"
    )


def test_chart_churn_regression_refuses_a_stale_wheel(monkeypatch):
    monkeypatch.setattr(harness, "source_hash", lambda: "wrong-source-hash")
    with pytest.raises(
        AssertionError, match="candidate wheel does not match the checkout"
    ):
        test_chart_churn_releases_parts_without_cyclic_gc()
