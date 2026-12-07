"""The FAST batch search runner: its plan, its refusals, its preflight and one real block."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.fast import support

RUNNER = [str(support.REPO / "bench" / "fast_batch.py")]


def run(*args: str, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", *RUNNER, *args],
        capture_output=True,
        text=True,
        cwd=support.REPO,
        timeout=timeout,
        check=False,
    )


def test_a_dry_run_lists_the_variants_orders_and_targets_and_starts_nothing(tmp_path):
    done = run("--dry-run", "--pairs", "4", "--fixtures", str(tmp_path))
    assert done.returncode == 0, done.stderr
    plan = json.loads(done.stdout)
    assert plan["variants"] == ["A1", "A4", "O1", "O4"]
    assert plan["decks"] == 100 and plan["slides_each"] == 100
    assert plan["pattern"] == "café budget" and plan["notes"] is True
    assert plan["manifest_exists"] is False
    assert sorted(b["order"] for b in plan["plan"]) == ["AB", "AB", "BA", "BA"]
    for block in plan["plan"]:
        forward = ["A1", "A4", "O1", "O4"]
        assert block["variants"] == (
            forward if block["order"] == "AB" else forward[::-1]
        )
    assert plan["targets"] == {"search_speedup_min": 50.0, "scaling_min": 3.0}


def test_the_order_of_the_blocks_is_seeded_and_repeatable(tmp_path):
    args = ("--dry-run", "--pairs", "6", "--fixtures", str(tmp_path))
    assert (
        json.loads(run(*args).stdout)["plan"] == json.loads(run(*args).stdout)["plan"]
    )


@pytest.mark.parametrize("flag", ["--pairs", "--decks", "--slides"])
def test_a_zero_count_is_refused(flag, tmp_path):
    assert run("--dry-run", flag, "0", "--fixtures", str(tmp_path)).returncode != 0


def test_a_measured_run_without_a_manifest_is_refused(tmp_path):
    done = run(
        "--pairs",
        "1",
        "--fixtures",
        str(tmp_path),
        "--candidate-python",
        sys.executable,
        "--oracle-python",
        support.oracle_python(),
        "--allow-different-minors",
    )
    assert done.returncode != 0 and "run --generate first" in done.stderr


@pytest.fixture(scope="module")
def tiny(tmp_path_factory):
    fixtures = tmp_path_factory.mktemp("fast-batch")
    done = run(
        "--generate",
        "--decks",
        "3",
        "--slides",
        "6",
        "--fixtures",
        str(fixtures),
        "--oracle-python",
        support.oracle_python(),
    )
    assert done.returncode == 0, done.stderr[-3000:]
    return fixtures


def test_generation_writes_the_decks_one_by_one_with_an_ordered_manifest(tiny):
    manifest = json.loads((tiny / "manifest.json").read_text("utf-8"))
    rows = manifest["decks"]
    assert [r["seed"] for r in rows] == [0, 1, 2]
    assert [r["path"] for r in rows] == [f"deck-{i:03d}.pptx" for i in range(3)]
    assert len({r["sha256"] for r in rows}) == 3
    from bench import fast_batch

    for row in rows:
        assert fast_batch.sha256(tiny / row["path"]) == row["sha256"]
        assert row["slides"] == 6


def test_one_real_block_on_a_tiny_corpus_writes_a_receipt_without_deck_content(
    tiny, tmp_path
):
    out = tmp_path / "receipt.json"
    done = run(
        "--pairs",
        "1",
        "--fixtures",
        str(tiny),
        "--pattern",
        "e",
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
    summary = receipt["summary"]
    assert summary["complete_blocks"] == 1 and receipt["failed_samples"] == []
    assert receipt["preflight"]["decks"] == 3 and receipt["preflight"]["hits"] > 0
    for key in (
        "search_speedup_O1_over_A4",
        "speedup_O1_over_A1",
        "scaling_A1_over_A4",
        "rss_ratio_A4_over_O1",
        "rss_ratio_A1_over_O1",
    ):
        assert summary[key]["min"] > 0, key
    assert summary["one_digest_per_variant"] and summary["all_variants_share_a_digest"]
    assert set(summary["peak_rss_mb"]) == {"A1", "A4", "O1", "O4"}
    sample = receipt["blocks"][0]["samples"]["A4"]
    assert sample["hits"] == receipt["preflight"]["hits"]
    assert set(sample) == {"wall_ns", "rss", "hits", "digest"}
    assert receipt["environment"]["load_1m"] >= 0
    built = receipt["interpreters"]["candidate"]
    assert len(built["source_hash"]) == 64
    assert built["features"]["fast-regex"] is (
        os.environ.get("RUSTY_PPTX_EXPECT_FAST_REGEX") == "1"
    )
    assert type(built["features"]["test-hooks"]) is bool
    revision = receipt["candidate_revision"]
    assert len(revision["head"]) == 40 and type(revision["dirty"]) is bool
    assert type(revision["wheel_matches_worktree"]) is bool


@pytest.mark.parametrize(
    ("side", "key", "value"),
    [
        ("candidate", "minor", [3, 12]),
        ("oracle", "minor", [3, 12]),
        ("oracle", "python-pptx", "1.0.1"),
        ("oracle", "python-pptx", None),
    ],
)
def test_a_run_outside_the_pinned_versions_is_refused(
    monkeypatch, tmp_path, side, key, value
):
    from bench import fast_batch

    def run_child(python, *args):
        info = {"minor": [3, 13], "python-pptx": "1.0.2"}
        if python.name == side:
            info[key] = value
        return info

    monkeypatch.setattr(fast_batch, "run_child", run_child)
    argv = ["fast_batch", "--fixtures", str(tmp_path)]
    argv += ["--candidate-python", "candidate", "--oracle-python", "oracle"]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit, match="^not the pinned versions: "):
        fast_batch.main()


def test_the_oracle_walker_is_loaded_before_the_clock_starts(monkeypatch):
    from bench import fast_batch

    events = []
    monkeypatch.setattr(fast_batch, "load_module", lambda *_: events.append("load"))
    monkeypatch.setattr(
        fast_batch.time, "perf_counter_ns", lambda: events.append("clock") or 0
    )
    fast_batch.child_measure("O1", [], "x", None)
    assert events == ["load", "clock", "clock"]


def fake_children(slides: list[int], hits: dict[str, list]):
    def run_child(python, *args):
        if args[0] == "info":
            return {"minor": [3, 13], "python-pptx": "1.0.2"}
        if args[0] == "count":
            return {"slides": slides}
        _, variant, _pattern, target, *_ = args
        Path(target).write_text(json.dumps(hits[variant]), "utf-8")
        return {"verified": True}

    return run_child


def rows(count=2, slides=5):
    return [
        {"seed": i, "path": f"deck-{i:03d}.pptx", "sha256": "0", "slides": slides}
        for i in range(count)
    ]


RECORD = [[0, 0, 256, [0, 0], 0, 3, "abc"]]
SAME = {v: RECORD for v in ("A1", "A4", "O1", "O4")}


def test_the_preflight_passes_when_every_variant_agrees(monkeypatch):
    from bench import fast_batch

    monkeypatch.setattr(fast_batch, "run_child", fake_children([5, 5], SAME))
    checked = fast_batch.preflight(Path("a"), Path("o"), Path("f"), rows(), "abc")
    assert checked["hits"] == 1 and checked["decks_without_hits"] == 1


@pytest.mark.parametrize("variant", ["A1", "A4", "O4"])
def test_the_preflight_aborts_when_a_variant_differs_from_the_oracle(
    monkeypatch, variant
):
    from bench import fast_batch

    hits = {**SAME, variant: [[0, 0, 256, [0, 0], 0, 4, "abcd"]]}
    monkeypatch.setattr(fast_batch, "run_child", fake_children([5, 5], hits))
    with pytest.raises(RuntimeError, match=rf"{variant} differs from O1"):
        fast_batch.preflight(Path("a"), Path("o"), Path("f"), rows(), "abc")


def test_the_preflight_aborts_on_a_wrong_slide_count_and_on_no_hits(monkeypatch):
    from bench import fast_batch

    monkeypatch.setattr(fast_batch, "run_child", fake_children([5, 4], SAME))
    with pytest.raises(RuntimeError, match="slide counts"):
        fast_batch.preflight(Path("a"), Path("o"), Path("f"), rows(), "abc")
    empty = {v: [] for v in SAME}
    monkeypatch.setattr(fast_batch, "run_child", fake_children([5, 5], empty))
    with pytest.raises(RuntimeError, match="no hits"):
        fast_batch.preflight(Path("a"), Path("o"), Path("f"), rows(), "abc")


def block(index, wall, rss=100):
    return {
        "block": index,
        "samples": {
            v: {"wall_ns": w, "rss": rss, "hits": 1, "digest": "d"}
            for v, w in zip(("A1", "A4", "O1", "O4"), wall)
        },
    }


CHECKED = {"hits": 1, "digest": "d"}


def test_the_summary_computes_the_ratios_per_block_and_judges_the_targets():
    from bench import fast_batch

    blocks = [block(0, (400, 100, 8000, 4000)), block(1, (400, 100, 4000, 2000))]
    s = fast_batch.summarise(blocks, 100, CHECKED, 2)
    assert s["valid"] is True and s["problems"] == []
    assert s["search_speedup_O1_over_A4"]["min"] == 40.0
    assert s["search_speedup_O1_over_A4"]["max"] == 80.0
    assert s["scaling_A1_over_A4"]["min"] == 4.0
    assert s["scaling_O1_over_O4"]["geomean"] == pytest.approx(2.0)
    assert s["search_speedup_target_met"] is False
    assert s["scaling_target_met"] is True
    assert s["rss_ratio_A4_over_O1"]["max"] == 1.0


def test_a_missing_sample_voids_the_verdict_and_keeps_the_whole_blocks():
    from bench import fast_batch

    passing = (400, 100, 8000, 4000)
    partial = block(1, passing)
    del partial["samples"]["O4"]
    s = fast_batch.summarise([block(0, passing), partial], 100, CHECKED, 2)
    assert s["complete_blocks"] == 1
    assert s["valid"] is False and s["problems"] == ["block 1 O4: no sample"]
    assert s["search_speedup_target_met"] is None and s["scaling_target_met"] is None
    alone = fast_batch.summarise([partial], 100, CHECKED, 1)
    assert alone["complete_blocks"] == 0 and alone["valid"] is False
    short = fast_batch.summarise([block(0, passing)], 100, CHECKED, 2)
    assert short["valid"] is False and short["problems"] == ["1 of 2 blocks ran"]


@pytest.mark.parametrize(("key", "wrong"), [("hits", 0), ("digest", "other")])
@pytest.mark.parametrize("variant", ["A1", "A4", "O1", "O4"])
def test_a_sample_that_differs_from_the_preflight_voids_the_verdict(
    variant, key, wrong
):
    from bench import fast_batch

    planted = block(0, (400, 100, 8000, 4000))
    planted["samples"][variant][key] = wrong
    s = fast_batch.summarise([planted], 100, CHECKED, 1)
    assert s["valid"] is False and s["search_speedup_target_met"] is None
    assert [p.split(":")[0] for p in s["problems"]] == [f"block 0 {variant}"]


def run_main(monkeypatch, tmp_path, sample):
    """`main()` over two blocks whose timed samples are `sample(block, variant)`."""
    from bench import fast_batch

    decks = rows()
    for row in decks:
        (tmp_path / row["path"]).write_bytes(row["path"].encode())
        row["sha256"] = fast_batch.sha256(tmp_path / row["path"])
    (tmp_path / "manifest.json").write_text(json.dumps({"decks": decks}), "utf-8")
    preflight = fake_children([5, 5], SAME)
    timed = []

    def run_child(python, *args):
        if args[0] != "measure" or args[3]:
            return preflight(python, *args)
        timed.append(args[1])
        return sample((len(timed) - 1) // 4, args[1])

    out = tmp_path / "receipt.json"
    monkeypatch.setattr(fast_batch, "run_child", run_child)
    monkeypatch.setattr(
        sys,
        "argv",
        ["fast_batch", "--pairs", "2", "--fixtures", str(tmp_path), "--out", str(out)],
    )
    try:
        fast_batch.main()
        code = 0
    except SystemExit as stop:
        code = stop.code
    return code, json.loads(out.read_text("utf-8"))


def good_sample(variant):
    from bench import fast_batch

    wall = {"A1": 400, "A4": 100, "O1": 8000, "O4": 4000}[variant]
    return {"wall_ns": wall, "rss": 100, "hits": 1, "digest": fast_batch.digest(RECORD)}


def test_a_run_whose_every_sample_matches_exits_zero(monkeypatch, tmp_path):
    code, receipt = run_main(monkeypatch, tmp_path, lambda _, v: good_sample(v))
    assert code == 0
    assert receipt["summary"]["valid"] is True
    assert receipt["summary"]["search_speedup_target_met"] is True


def test_a_timed_out_sample_fails_the_run_and_keeps_a_partial_receipt(
    monkeypatch, tmp_path
):
    def sample(index, variant):
        if (index, variant) == (1, "O4"):
            raise RuntimeError("measure O4: hang")
        return good_sample(variant)

    code, receipt = run_main(monkeypatch, tmp_path, sample)
    assert code != 0
    assert receipt["summary"]["valid"] is False
    assert receipt["summary"]["search_speedup_target_met"] is None
    assert receipt["summary"]["scaling_target_met"] is None
    assert [f["variant"] for f in receipt["failed_samples"]] == ["O4"]
    assert len(receipt["blocks"]) == 2 and len(receipt["blocks"][0]["samples"]) == 4


def test_samples_that_all_share_a_wrong_answer_fail_the_run(monkeypatch, tmp_path):
    code, receipt = run_main(
        monkeypatch,
        tmp_path,
        lambda _, v: {**good_sample(v), "hits": 0, "digest": "wrong"},
    )
    assert code != 0
    assert receipt["summary"]["valid"] is False
    assert receipt["summary"]["search_speedup_target_met"] is None
    assert len(receipt["summary"]["problems"]) == 8
