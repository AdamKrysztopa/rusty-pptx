import json
import math
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench import analyze, protocol, run
from bench.analyze import Hypothesis


def noisy(center: float, n: int, seed: int, spread: float = 0.05) -> list[float]:
    rng = random.Random(seed)
    return [center * math.exp(rng.gauss(0, spread)) for _ in range(n)]


def hyp(name, speedup, threshold, n=30, seed=0, valid=True, spread=0.05, kind="time"):
    base = noisy(1.0, n, seed, spread)
    cand = [b / s for b, s in zip(base, noisy(speedup, n, seed + 1, spread))]
    return Hypothesis(name, kind, threshold, analyze.log_ratios(base, cand), valid)


def test_log_ratios_are_paired_base_over_candidate():
    assert analyze.log_ratios([2.0, 9.0], [1.0, 3.0]) == pytest.approx(
        [math.log(2), math.log(3)]
    )


def test_log_ratios_reject_unpaired_samples():
    with pytest.raises(ValueError):
        analyze.log_ratios([1.0, 2.0], [1.0])


def test_bootstrap_is_seeded_and_sorted():
    x = noisy(1.0, 30, 3)
    a = analyze.bootstrap_medians(x, 2000, "s")
    assert a == analyze.bootstrap_medians(x, 2000, "s")
    assert a != analyze.bootstrap_medians(x, 2000, "t")
    assert a == sorted(a)


def test_lower_bound_agrees_with_count_below_threshold():
    rng = random.Random(9)
    boot = sorted(rng.gauss(0, 1) for _ in range(1000))
    for level in (0.05, 0.01, 0.0025):
        for thr in (-2.0, -1.0, -0.5, 0.0):
            below = sum(b < thr for b in boot)
            holds = analyze.lower_bound(boot, level) >= thr
            assert holds == (below <= math.floor(level * len(boot)))


def test_clear_twentyfold_speedup_holds_against_ten():
    (r,) = analyze.holm([hyp("W1", 20.0, 10.0)], 0.05, 4000, 1)
    assert r.status == "proven"
    assert r.estimate == pytest.approx(20.0, rel=0.05)
    assert 10.0 <= r.bound < r.estimate


def test_ninefold_speedup_misses_ten():
    (r,) = analyze.holm([hyp("W1", 9.0, 10.0)], 0.05, 4000, 1)
    assert r.status == "missed"
    assert r.bound < 10.0


def test_holm_levels_step_down_in_p_order():
    hs = [
        hyp("a", 30.0, 10.0, seed=1),
        hyp("b", 3.0, 1.0, seed=3),
        hyp("c", 1.5, 1.0, seed=5),
    ]
    rs = {r.name: r for r in analyze.holm(hs, 0.05, 4000, 7)}
    assert sorted(r.level for r in rs.values()) == pytest.approx(
        [0.05 / 3, 0.05 / 2, 0.05]
    )
    assert all(r.status == "proven" for r in rs.values())


CLEAR = [1.0] * 30


def boot_with(below: int, total: int = 1000) -> list[float]:
    return sorted([-1.0] * below + [1.0] * (total - below))


def test_holm_stops_at_first_failure_and_blocks_the_rest():
    # p1 = 0.03 > 0.05/2 fails; p2 = 0.04 would pass alone at 0.05 but is blocked.
    entries = [
        (Hypothesis("first", "time", 1.0, CLEAR, True), boot_with(30)),
        (Hypothesis("second", "time", 1.0, CLEAR, True), boot_with(40)),
    ]
    rs = {r.name: r for r in analyze.step_down(entries, 0.05)}
    assert rs["first"].status == "missed" and rs["first"].level == pytest.approx(0.025)
    assert rs["second"].status == "missed"
    assert analyze.lower_bound(boot_with(40), 0.05) >= 0.0


def test_holm_rejects_in_sequence_when_each_step_passes():
    entries = [
        (Hypothesis("first", "time", 1.0, CLEAR, True), boot_with(20)),
        (Hypothesis("second", "time", 1.0, CLEAR, True), boot_with(45)),
    ]
    rs = {r.name: r for r in analyze.step_down(entries, 0.05)}
    assert rs["first"].status == "proven" and rs["first"].level == pytest.approx(0.025)
    assert rs["second"].status == "proven" and rs["second"].level == pytest.approx(0.05)


def test_invalid_is_never_claimed_and_does_not_block_valid_ones():
    hs = [hyp("bad", 100.0, 10.0, valid=False), hyp("good", 20.0, 10.0, seed=4)]
    rs = {r.name: r for r in analyze.holm(hs, 0.05, 4000, 7)}
    assert rs["bad"].status == "INVALID"
    assert rs["good"].status == "proven"
    assert rs["good"].level == pytest.approx(0.05 / 2)


def test_rss_reports_candidate_over_base_upper_bound():
    base = noisy(100e6, 30, 1)
    cand = [b * 0.5 for b in base]
    h = Hypothesis("W1 rss", "rss", 1.0, analyze.log_ratios(base, cand), True)
    (r,) = analyze.holm([h], 0.05, 4000, 1)
    assert r.status == "proven"
    assert r.estimate == pytest.approx(0.5)
    assert r.bound == pytest.approx(0.5)


def test_rss_above_one_misses():
    base = noisy(100e6, 30, 1)
    cand = [b * r for b, r in zip(base, noisy(1.1, 30, 2))]
    h = Hypothesis("W1 rss", "rss", 1.0, analyze.log_ratios(base, cand), True)
    (r,) = analyze.holm([h], 0.05, 4000, 1)
    assert r.status == "missed"
    assert r.bound > 1.0


def sample(wall, rss=50_000_000, evidence=None, reps=None):
    reps = reps or max(1, math.ceil(0.12 / wall))
    return {
        "wall": wall * reps,
        "cpu": wall * reps,
        "reps": reps,
        "peak_rss": rss,
        "output_bytes": 1000,
        "evidence": evidence or {"n": 1},
        "load1": 1.0,
        "imported_while_timed": [],
    }


def record(workload, size, base_walls, cand_walls=None, equal=True):
    blocks = []
    orders = run.block_orders(protocol.BLOCKS, f"{workload}:{size}")
    for i, w in enumerate(base_walls):
        b = {"index": i, "order": orders[i], "A": sample(w)}
        if cand_walls is not None:
            b["B"] = sample(cand_walls[i])
            b["correct"] = equal
        blocks.append(b)
    libs = {"A": "pptx"} | ({"B": "rusty_pptx"} if cand_walls is not None else {})
    return {
        "workload": workload,
        "size": size,
        "libs": libs,
        "blocks": blocks,
        "truncated": False,
    }


GATED = {f"{g.workload} {k}" for g in protocol.GATES for k in ("time", "rss")}


def test_every_preregistered_gate_is_emitted_missing_ones_invalid():
    runs = [
        record("W1", 200, noisy(2.0, 30, 1), noisy(0.1, 30, 2)),
        record("W1", 10, noisy(0.1, 30, 1), noisy(0.01, 30, 2)),
        record("W7", 300, noisy(0.05, 30, 1), noisy(0.05, 30, 2), equal=False),
    ]
    hs = {h.name: h for h in analyze.hypotheses_from_runs(runs)}
    assert set(hs) == GATED and len(hs) == 18
    assert hs["W1 time"].valid and hs["W1 time"].threshold == 10.0
    assert len(hs["W1 time"].samples) == 30
    assert hs["W7 time"].threshold == 1.0
    assert not hs["W7 time"].valid and not hs["W7 rss"].valid
    assert not hs["W2 time"].valid and "missing" in hs["W2 time"].reason


def test_missing_gates_stay_in_the_family():
    runs = [record("W1", 200, noisy(2.0, 30, 1), noisy(0.05, 30, 2))]
    rs = {
        r.name: r
        for r in analyze.holm(
            analyze.hypotheses_from_runs(runs, settings=official_settings()),
            0.05,
            2000,
            1,
        )
    }
    assert len(rs) == 18
    assert rs["W1 time"].status == "proven"
    assert rs["W1 time"].level == pytest.approx(0.05 / 18)
    assert rs["W4 time"].status == "INVALID"


def test_failed_block_makes_workload_invalid():
    rec = record("W1", 200, noisy(2.0, 30, 1), noisy(0.1, 30, 2))
    rec["blocks"][3]["B"] = {"failed": "TimeoutExpired: hang"}
    rec["blocks"][3]["correct"] = False
    hs = {h.name: h for h in analyze.hypotheses_from_runs([rec])}
    assert not hs["W1 time"].valid and "block 3" in hs["W1 time"].reason


def test_workload_level_error_is_invalid():
    rec = {
        "workload": "W2",
        "size": 300,
        "libs": {"A": "pptx", "B": "rusty_pptx"},
        "blocks": [],
        "truncated": False,
        "error": "calibrate: RuntimeError",
    }
    hs = {h.name: h for h in analyze.hypotheses_from_runs([rec])}
    assert not hs["W2 time"].valid and "calibrate" in hs["W2 time"].reason


@pytest.mark.parametrize("n", [5, 10])
def test_fewer_than_thirty_blocks_never_certify(n):
    (r,) = analyze.holm([hyp("W1", 50.0, 10.0, n=n)], 0.05, 4000, 1)
    assert r.status == "unproven" and "n=" in r.reason


def test_thirty_blocks_can_certify():
    (r,) = analyze.holm([hyp("W1", 50.0, 10.0, n=30)], 0.05, 4000, 1)
    assert r.status == "proven"


@pytest.mark.parametrize(
    "n, level, k", [(5, 0.05, 1), (5, 0.01, 0), (10, 0.05 / 18, 1), (30, 0.05 / 18, 8)]
)
def test_sign_bound_is_the_exact_binomial_order_statistic(n, level, k):
    xs = [float(i) for i in range(1, n + 1)]
    got = analyze.sign_lower_bound(xs, level)
    assert got == (xs[k - 1] if k else -math.inf)


def test_reported_bound_is_never_above_the_sign_bound():
    h = hyp("W1", 20.0, 10.0, spread=0.3)
    (r,) = analyze.holm([h], 0.05, 4000, 1)
    sign = math.exp(analyze.sign_lower_bound(sorted(h.samples), r.level))
    assert r.bound <= sign + 1e-12


@pytest.mark.parametrize(
    "flag, reason",
    [("truncated", "truncated"), ("short", "timed region"), ("load", "load")],
)
def test_protocol_violations_make_a_clear_win_unproven(flag, reason):
    rec = record("W1", 200, noisy(2.0, 30, 1), noisy(0.05, 30, 2))
    if flag == "truncated":
        rec["truncated"] = True
        rec["blocks"] = rec["blocks"][:20]
    elif flag == "short":
        rec["blocks"][0]["A"]["wall"] = 0.05
    else:
        rec["blocks"][0]["B"]["load1"] = protocol.LOAD_CEILING + 1
    rs = {
        r.name: r
        for r in analyze.holm(analyze.hypotheses_from_runs([rec]), 0.05, 2000, 1)
    }
    assert rs["W1 time"].status == "unproven" and reason in rs["W1 time"].reason


def test_summary_reports_per_operation_time():
    r = record("W6w", 100_000, [0.2] * 5)
    for b in r["blocks"]:
        b["A"] = sample(0.02, reps=10)
    s = analyze.summarize(r, "A")
    assert s.blocks == 5
    assert s.per_op_wall == pytest.approx(0.02)
    assert s.q1 == pytest.approx(0.02) and s.q3 == pytest.approx(0.02)


def test_render_baseline_lists_every_run():
    runs = [record("W1", 200, [2.0, 2.1, 1.9]), record("W2", 300, [0.4, 0.41, 0.39])]
    md = analyze.render_baseline(runs)
    assert "| W1 | 200 |" in md and "| W2 | 300 |" in md


def test_render_comparison_marks_status():
    runs = [record("W1", 200, noisy(2.0, 30, 1), noisy(0.1, 30, 2))]
    md = analyze.render_comparison(runs, 0.05, 2000, 1, settings=official_settings())
    assert "| W1 time |" in md and "| proven |" in md


def test_replace_section_swaps_only_marked_block():
    doc = "a\n<!-- BEGIN baseline -->\nold\n<!-- END baseline -->\nb\n"
    out = analyze.replace_section(doc, "baseline", "new")
    assert out == "a\n<!-- BEGIN baseline -->\nnew\n<!-- END baseline -->\nb\n"
    with pytest.raises(ValueError):
        analyze.replace_section("no markers", "baseline", "x")


def test_render_baseline_shows_errors_failures_and_short_blocks():
    ok = record("W2", 300, [0.4] * 3)
    ok["blocks"][1]["A"] = {"failed": "ChildFailure: hang", "load1": 1.0}
    ok["blocks"][2]["A"]["wall"] = 0.05
    ok["blocks"][0]["A"]["load1"] = 3.5
    err = {
        "workload": "W4",
        "size": 50,
        "libs": {"A": "pptx"},
        "blocks": [],
        "truncated": False,
        "error": "calibrate/warm-up: RuntimeError: boom",
    }
    md = analyze.render_baseline([ok, err])
    assert "1 failed" in md and "NO (50 ms)" in md and "3.50" in md
    assert "ERROR: calibrate/warm-up" in md


@pytest.mark.parametrize("legacy", [False, True])
def test_import_inside_timed_region_makes_unproven(legacy):
    rec = record("W1", 200, [2.0] * 30, [0.1] * 30)
    rec["blocks"][0]["B"]["imported_while_timed"] = ["late.mod"]
    if legacy:
        rec["blocks"][0].update(
            correct=False, mismatch=["side B imported_while_timed: ['late.mod']"]
        )
    results = analyze.holm(analyze.hypotheses_from_runs([rec]), 0.05, 100, 1)
    assert all(
        r.status == "unproven" and "late.mod" in r.reason
        for r in results
        if r.name.startswith("W1 ")
    )


@pytest.mark.parametrize("invalid", [None, "W1", "W0", "W7-open"])
def test_fail_on_invalid_exit_code(tmp_path, invalid):
    runs = all_gated_runs()
    if invalid == "W1":
        runs[0]["error"] = "calibration failed"
    elif invalid:
        runs.append(
            {
                "workload": invalid,
                "size": protocol.HEADLINE[invalid],
                "error": "failed",
                "blocks": [],
            }
        )
    path = tmp_path / "run.json"
    path.write_text(json.dumps({"meta": {}, "runs": runs}))
    assert analyze.main([str(path), "--fail-on-invalid"]) == (invalid == "W1")


def all_gated_runs():
    return [
        record(g.workload, protocol.HEADLINE[g.workload], [2.0] * 30, [0.1] * 30)
        for g in protocol.GATES
    ]


def test_w2_lite_family_is_separate():
    runs = all_gated_runs()
    args = (0.05, 100, 1)
    gated = analyze.holm(
        analyze.hypotheses_from_runs(runs, settings=official_settings()), *args
    )
    runs.append(record("W2-lite", 300, [2.0] * 30, [0.3] * 30))
    assert (
        analyze.holm(
            analyze.hypotheses_from_runs(runs, settings=official_settings()), *args
        )
        == gated
    )
    table = analyze.render_comparison(runs, *args, settings=official_settings())
    row = next(line for line in table.splitlines() if "| W2-lite time |" in line)
    assert "speedup ≥ 5 |" in row and "| 0.0500 | proven |" in row
    assert "W2-lite rss" not in table


def test_status_vocabulary():
    hs = [
        hyp("win", 20.0, 10.0),
        hyp("short", 20.0, 10.0, n=2),
        hyp("miss", 9.0, 10.0),
        hyp("bad", 20.0, 10.0, valid=False),
    ]
    assert [r.status for r in analyze.holm(hs, 0.05, 100, 1)] == [
        "proven",
        "unproven",
        "missed",
        "INVALID",
    ]


def official_settings(**overrides):
    return {
        "official": True,
        "blocks": 30,
        "warmups": 3,
        "budget_seconds": 600.0,
        "min_timed_seconds": 0.1,
        "order_seed": 1119,
        "calibration_reps": 5,
        "calibration_margin": 1.25,
        "child_timeout_seconds": 1800.0,
        "max_load": 2.0,
        "evidence_per_repetition": True,
    } | overrides


@pytest.mark.parametrize("damage", ["duplicate", "order", "truncated-order"])
def test_analysis_rejects_a_forged_block_schedule(damage):
    rec = record("W1", 200, [2.0] * 30, [0.1] * 30)
    if damage == "duplicate":
        rec["blocks"] = [rec["blocks"][0]] * 30
    elif damage == "order":
        rec["blocks"][1]["order"] = "BA" if rec["blocks"][1]["order"] == "AB" else "AB"
    else:
        rec["truncated"] = True
        rec["blocks"] = rec["blocks"][:12]
        rec["blocks"][11]["order"] = (
            "BA" if rec["blocks"][11]["order"] == "AB" else "AB"
        )
    result = analyze.hypotheses_from_runs([rec])[0]
    assert not result.valid and "schedule" in result.reason


@pytest.mark.parametrize(
    "problem",
    ["no warmups", "not official", "missing load", "missing timed-import evidence"],
)
def test_cli_cannot_certify_without_official_settings_and_samples(
    problem, tmp_path, capsys
):
    runs = all_gated_runs()
    settings = official_settings()
    if problem == "no warmups":
        settings["warmups"] = 0
    elif problem == "not official":
        settings["official"] = False
    elif problem == "missing load":
        runs[0]["blocks"][0]["A"].pop("load1")
    else:
        runs[0]["blocks"][0]["A"].pop("imported_while_timed")
    path = tmp_path / "run.json"
    path.write_text(json.dumps({"meta": {}, "protocol": settings, "runs": runs}))
    assert analyze.main([str(path), "--fail-on-invalid"]) == 0
    row = next(
        line for line in capsys.readouterr().out.splitlines() if "| W1 time |" in line
    )
    assert "| unproven |" in row


@pytest.mark.parametrize("same_interpreter", [False, True])
def test_analyzer_refuses_to_replace_a_failed_run_with_a_duplicate(
    tmp_path, same_interpreter
):
    runs = all_gated_runs()
    failed = dict(runs[0], error="calibration failed")
    first = tmp_path / "first.json"
    first.write_text(json.dumps({"meta": {"python": "3.13.18"}, "runs": [failed]}))
    second = tmp_path / "second.json"
    second.write_text(
        json.dumps(
            {
                "meta": {"python": "3.13.18" if same_interpreter else "3.9.25"},
                "runs": runs,
            }
        )
    )
    dest = tmp_path / "render.md"
    dest.write_text("<!-- BEGIN baseline -->\nprior evidence\n<!-- END baseline -->\n")
    with pytest.raises(SystemExit) as exc:
        analyze.main(
            [str(first), str(second), "--fail-on-invalid", "--render", str(dest)]
        )
    assert exc.value.code
    assert "prior evidence" in dest.read_text()


def test_void_half_pair_is_excluded_from_both_summaries():
    rec = record("W1", 200, [0.2, 20.0], [0.15, 0.1])
    rec["blocks"][1].pop("correct")
    rec["blocks"][1]["B"] = {"load1": 3.0, "started_above_ceiling": True}
    rec["blocks"][1]["void_reason"] = "load wait timed out"
    assert analyze.summarize(rec, "A").per_op_wall == pytest.approx(0.2)
    assert analyze.summarize(rec, "A").blocks == analyze.summarize(rec, "B").blocks == 1
    assert "1 void" in analyze.render_baseline([rec])
