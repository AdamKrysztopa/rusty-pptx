"""The export benchmark runner: its plan, its refusals and one real pair on a small deck."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from tests.fast import support

RUNNER = [str(support.REPO / "bench" / "fast_exports.py")]


def run(*args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", *RUNNER, *args],
        capture_output=True,
        text=True,
        cwd=support.REPO,
        timeout=timeout,
        check=False,
    )


def test_a_dry_run_lists_the_decks_workloads_orders_and_targets_and_starts_nothing():
    done = run("--dry-run", "--pairs", "4")
    assert done.returncode == 0, done.stderr
    plan = json.loads(done.stdout)
    assert plan["pairs"] == 4
    assert [d["name"] for d in plan["decks"]] == ["deck300.pptx", "charts.pptx"]
    assert [(r["deck"], r["workload"]) for r in plan["plan"]] == [
        (deck, workload)
        for deck in ("deck300.pptx", "charts.pptx")
        for workload in ("json", "text", "markdown")
    ]
    for row in plan["plan"]:
        assert sorted(o for o in row["orders"]) == ["AB", "AB", "BA", "BA"]
    assert plan["targets"]["json"]["speedup_min"] == 20.0
    assert plan["targets"]["text"]["speedup_min"] == 30.0
    assert plan["rss_ratio_max"] == 0.5


def test_the_order_of_a_pair_is_seeded_and_repeatable():
    first = json.loads(run("--dry-run", "--pairs", "6").stdout)["plan"]
    second = json.loads(run("--dry-run", "--pairs", "6").stdout)["plan"]
    assert first == second
    assert len({tuple(r["orders"]) for r in first}) > 1


def test_zero_pairs_is_refused():
    assert run("--dry-run", "--pairs", "0").returncode != 0


def test_one_real_pair_on_a_small_deck_writes_a_receipt_without_deck_content(tmp_path):
    out = tmp_path / "receipt.json"
    done = run(
        "--pairs",
        "1",
        "--deck",
        str(support.CHARTS),
        "--candidate-python",
        sys.executable,
        "--oracle-python",
        support.oracle_python(),
        "--allow-different-minors",
        "--out",
        str(out),
    )
    assert done.returncode == 0, done.stderr[-3000:]
    receipt = json.loads(out.read_text("utf-8"))
    assert [r["workload"] for r in receipt["results"]] == ["json", "text", "markdown"]
    for r in receipt["results"]:
        assert r["pairs"] == 1 and len(r["raw"]) == 1
        assert r["speedup"]["min"] > 0 and r["rss_ratio"]["max"] > 0
        assert r["wall_ms"]["candidate"]["median"] > 0
        assert r["rss_mb"]["oracle"]["median"] > 0
        assert "rss_target_met" in r and r["output"]
        assert r["deck_sha256"]
    text = out.read_text("utf-8")
    assert all(k in ("bytes", "sha256", "records", "characters") for k in r["output"])
    assert "chart-unknown-plot" in text
    assert receipt["results"][0]["notes"]["candidate_diagnostics"]


def test_a_difference_between_the_two_sides_fails_the_preflight():
    from bench import fast_exports

    assert fast_exports.differences("markdown", "a", "b") is not None
    assert fast_exports.differences("markdown", "a", "a") is None
    found = fast_exports.differences("text", [{"title": None}], [{"title": ""}])
    assert found is not None


PAYLOADS = {
    "json": (
        {"slides": [], "parts": [], "relationships": [], "diagnostics": []},
        {
            "slide_width": 1,
            "slides": [],
            "parts": [],
            "relationships": [],
            "diagnostics": [],
        },
    ),
    "text": ([{"title": None}], [{"title": ""}]),
    "markdown": ("a", "b"),
}


def fake_children(differ: str | None):
    """A `run_child` standing in for both interpreters: it writes the file a preflight child
    writes, equal on both sides except for the workload named by `differ`."""
    from pathlib import Path

    def run_child(python, *args):
        if args[0] == "info":
            return {"minor": "3.13"}
        side, workload, _deck, target = args
        same, other = PAYLOADS[workload]
        mismatch = workload == differ and side == "oracle"
        Path(target).write_text(json.dumps(other if mismatch else same), "utf-8")
        return {"verified": True}

    return run_child


def test_the_preflight_passes_when_both_sides_agree(monkeypatch):
    from pathlib import Path

    from bench import fast_exports

    monkeypatch.setattr(fast_exports, "run_child", fake_children(None))
    notes = fast_exports.preflight(Path("a"), Path("b"), Path("deck.pptx"))
    assert notes["candidate_diagnostics"] == []


@pytest.mark.parametrize("workload", sorted(PAYLOADS))
def test_the_preflight_aborts_on_a_mismatch_between_the_children(monkeypatch, workload):
    from pathlib import Path

    from bench import fast_exports

    monkeypatch.setattr(fast_exports, "run_child", fake_children(workload))
    with pytest.raises(RuntimeError, match=rf"deck\.pptx {workload}: "):
        fast_exports.preflight(Path("a"), Path("b"), Path("deck.pptx"))


WALK = """
import importlib.util, json, sys
from pptx import Presentation

spec = importlib.util.spec_from_file_location("oracle_tree", sys.argv[1])
oracle_tree = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oracle_tree)
prs = Presentation(sys.argv[2])
names = lambda: [str(p.partname) for p in prs.part.package.iter_parts()]
before = names()
tree = oracle_tree.walk_deck(prs, timed=True)
print(json.dumps({"before": before, "after": names(), "keys": list(tree), "tree": tree}))
"""


def test_the_timed_oracle_json_walk_has_the_diagnostics_list_and_renames_nothing(
    reordered_deck,
):
    done = subprocess.run(
        [
            support.oracle_python(),
            "-I",
            "-c",
            WALK,
            str(support.REPO / "tests" / "fast" / "oracle_tree.py"),
            str(reordered_deck),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    walked = json.loads(done.stdout)
    assert walked["before"] == walked["after"]
    assert walked["keys"][-3:] == ["relationships", "diagnostics", "sections"]
    assert walked["tree"]["diagnostics"] == []
