"""The committed live-walk benchmark row keeps its bound: itertext within 1.5x of the snapshot
walk it replaced (DIV-072, review finding C1 X-02)."""

import json
import statistics
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench import live_iter

RESULTS = sorted(
    (Path(__file__).resolve().parent.parent / "bench" / "results").glob(
        "live-iter-*.json"
    )
)


def best(live, snapshot, lxml=10.0):
    walks = ("itertext_text", "itertext_tails", "iter", "iterfind")
    return {
        "lxml": dict.fromkeys(walks, lxml),
        "live": dict.fromkeys(walks, live),
        "snapshot": dict.fromkeys(walks, snapshot),
    }


def test_the_bound_is_the_plans_one_and_a_half():
    assert live_iter.BOUND == 1.5
    assert live_iter.BOUNDED == ("itertext_text", "itertext_tails")


@pytest.mark.parametrize(
    "live,held", [(14.9, True), (15.0, True), (15.1, False), (35.0, False)]
)
def test_verdict_applies_the_bound_to_the_text_walks_only(live, held):
    rows = live_iter.verdict(best(live, 10.0))
    assert rows["itertext_text"]["within_bound"] is held
    assert rows["itertext_tails"]["within_bound"] is held
    assert "within_bound" not in rows["iter"]
    assert rows["iter"]["live_over_snapshot"] == pytest.approx(live / 10.0)


def test_verdict_claims_nothing_without_a_snapshot():
    got = {"lxml": best(1, 1)["lxml"], "live": best(1, 1)["live"]}
    rows = live_iter.verdict(got)
    assert all("within_bound" not in row for row in rows.values())


def test_a_row_is_committed():
    assert RESULTS, (
        "run `python -m bench.live_iter --out bench/results/live-iter-<date>.json`"
    )


@pytest.mark.parametrize("walk", live_iter.BOUNDED)
def test_the_median_of_the_committed_runs_holds_the_bound(walk):
    ratios = []
    for path in RESULTS:
        row = json.loads(path.read_text())
        assert row["bound"] == live_iter.BOUND
        got = row["walks"][walk]
        assert got["live_over_snapshot"] == pytest.approx(
            got["live_ms"] / got["snapshot_ms"]
        )
        ratios.append(got["live_over_snapshot"])
    assert statistics.median(ratios) <= live_iter.BOUND, ratios
