"""The FP7 diagnostic: its summaries flag what they should, and one pair runs end to end."""

from __future__ import annotations

import json
import sys

import pytest

from bench import fast_fp7
from tests import child_watch
from tests.fast import support
from tests.fast.test_effective_fonts import expected_runs, runs_of, tree


def runs(*, wall=1_000, rss=10_000_000, digest="d", rows=10, charts=2):
    sample = {
        "wall_ns": wall,
        "rss": rss,
        "baseline_rss": rss // 2,
        "charts": charts,
        "rows": rows,
        "digest": digest,
    }
    return [dict(sample) for _ in range(3)]


def test_a_faster_smaller_equal_export_meets_both_targets():
    summary = fast_fp7.summarise_export(
        runs(wall=100, rss=8_000_000), runs(wall=2_000, rss=10_000_000), []
    )
    assert summary["problems"] == []
    assert summary["speedup"]["geomean"] == pytest.approx(20.0)
    assert summary["rss_ratio"]["geomean"] == pytest.approx(0.8)
    assert summary["meets_speedup"] and summary["meets_rss"]


def test_a_slower_larger_export_misses_both_targets():
    summary = fast_fp7.summarise_export(
        runs(wall=500, rss=12_000_000), runs(wall=2_000, rss=10_000_000), []
    )
    assert not summary["meets_speedup"]
    assert not summary["meets_rss"]


@pytest.mark.parametrize(
    "other",
    [
        {"digest": "other"},
        {"rows": 11},
        {"charts": 3},
    ],
)
def test_outputs_that_differ_are_a_problem(other):
    summary = fast_fp7.summarise_export(runs(), runs(**other), [])
    assert any("differ" in p for p in summary["problems"]), summary


def test_samples_of_one_side_that_disagree_and_failed_samples_are_a_problem():
    mixed = runs()
    mixed[1]["digest"] = "other"
    assert any(
        "disagree" in p
        for p in fast_fp7.summarise_export(mixed, runs(), [])["problems"]
    )
    assert fast_fp7.summarise_export(runs(), runs(), ["boom"])["problems"] == ["boom"]
    assert "no pair finished" in fast_fp7.summarise_export([], [], [])["problems"]


def test_the_effective_cost_is_the_ratio_of_walls():
    summary = fast_fp7.summarise_effective(runs(wall=1_000), runs(wall=1_200), [])
    assert summary["cost"]["geomean"] == pytest.approx(1.2)
    assert summary["meets_cost"]
    assert not fast_fp7.summarise_effective(runs(wall=1_000), runs(wall=1_400), [])[
        "meets_cost"
    ]


def effective_tree(path):
    return tree(path, effective=True)


def test_a_quoted_line_break_is_not_a_row():
    text = 'plot_index,category_1,value\r\n0,"a\r\nb",1.0\r\n0,c,2.0\r\n'
    assert text.count("\r\n") - 1 == 3
    assert fast_fp7.rows_of([text]) == 2
    assert fast_fp7.rows_of([text, text]) == 4


def fallbacks(size, font_name):
    return {
        "runs": 10,
        "size": size,
        "font_name": font_name,
        "runs_with_a_fallback": max(size, font_name),
    }


@pytest.mark.parametrize(
    ("size", "font_name", "field"),
    [(0, 5, "size"), (5, 0, "font_name"), (0, 0, "size")],
)
def test_an_effective_timing_without_inheritance_is_not_credited(
    size, font_name, field
):
    summary = fast_fp7.summarise_effective(
        runs(wall=1_000), runs(wall=1_000), [], fallbacks(size, font_name)
    )
    assert not summary["meets_cost"]
    assert any(field in p for p in summary["problems"]), summary["problems"]


def test_an_effective_timing_with_both_fallbacks_is_credited():
    summary = fast_fp7.summarise_effective(
        runs(wall=1_000), runs(wall=1_100), [], fallbacks(3, 4)
    )
    assert summary["meets_cost"]
    assert summary["problems"] == []


def test_a_failed_fallback_sample_is_a_problem():
    summary = fast_fp7.summarise_effective(
        runs(wall=1_000), runs(wall=1_000), [], {"failed": "boom"}
    )
    assert not summary["meets_cost"]
    assert any("boom" in p for p in summary["problems"])


def test_the_generated_inheritance_deck_is_reproducible_and_inherits(tmp_path):
    first, second = tmp_path / "a.pptx", tmp_path / "b.pptx"
    for target in (first, second):
        verdict = child_watch.run(
            [
                str(fast_fp7.ORACLE_PY),
                "-I",
                str(fast_fp7.SELF),
                "--make-inherit",
                str(target),
                "--deck300",
                str(support.DECK300),
            ],
            600,
            cwd=support.REPO,
        )
        assert verdict.kind == "ok", verdict.stderr[-2000:]
    assert fast_fp7.logical_digest(first) == fast_fp7.logical_digest(second)
    found = fast_fp7.child_fallbacks(str(first))
    baseline = fast_fp7.child_fallbacks(str(support.DECK300))
    assert baseline["runs"] == found["runs"] > 1000
    assert baseline["size"] == baseline["font_name"] == 0
    assert found["size"] > 0 and found["font_name"] > 0
    assert runs_of(effective_tree(first)) == expected_runs(first)


def test_one_pair_runs_end_to_end(tmp_path):
    out = tmp_path / "fp7.json"
    verdict = child_watch.run(
        [
            sys.executable,
            "-m",
            "bench.fast_fp7",
            "--charts",
            str(support.CHARTS),
            "--deck300",
            str(support.DECK300),
            "--pairs",
            "1",
            "--out",
            str(out),
        ],
        600,
        cwd=support.REPO,
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    report = json.loads(out.read_text("utf-8"))
    assert report["structured_equality"]["equal"], report["structured_equality"]
    assert report["export"]["problems"] == []
    assert report["export"]["charts"] == 5
    assert report["export"]["rows"] > 0
    assert report["effective"]["problems"] == []
    assert report["effective"]["fallbacks"]["runs"] > 0
    inheriting = report["effective_inheriting"]
    assert inheriting["problems"] == [], inheriting["problems"]
    assert inheriting["fallbacks"]["size"] > 0
    assert inheriting["fallbacks"]["font_name"] > 0
    assert inheriting["fallbacks"]["runs"] == report["effective"]["fallbacks"]["runs"]
    assert report["inheritance_deck"]["source"] == "generated from deck300"
    assert len(report["inheritance_deck"]["members_sha256"]) == 64
    assert report["environment"]["python_pptx"] == "1.0.2"
    assert report["charts_deck"]["sha256"] == fast_fp7.file_hash(support.CHARTS)
