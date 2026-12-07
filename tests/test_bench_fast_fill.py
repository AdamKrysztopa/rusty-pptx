"""The FP11 measurement script plans its pairs, and its receipt tells a failed, unequal or wrong
sample from a good one."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import zipfile

import pytest

from tests.fast import support

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "bench" / "fast_fill.py"
FILLS = 6
PER_FILL = {
    "replacements": 9,
    "row_templates_expanded": 1,
    "rows_inserted": 3,
    "charts_updated": 1,
}


def run(*args, timeout=900):
    return subprocess.run(
        [sys.executable, "-m", "bench.fast_fill", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def test_dry_run_plans_balanced_pairs_and_the_work_each_sample_must_do():
    done = run("--dry-run", "--pairs", "10", "--fills", "7")
    assert done.returncode == 0, done.stderr
    plan = json.loads(done.stdout)["plan"]
    assert len(plan["orders"]) == 10
    assert plan["orders"].count("AB") == plan["orders"].count("BA")
    assert plan["expected_totals"] == {
        **{k: v * 7 for k, v in PER_FILL.items()},
        "workbooks": 7,
    }


@pytest.mark.parametrize("flag", ["--pairs", "--fills", "--slides", "--workers"])
@pytest.mark.parametrize("value", ["0", "-3"])
def test_a_run_with_nothing_to_do_is_refused(flag, value):
    done = run("--dry-run", flag, value)
    assert done.returncode != 0
    assert "at least 1" in done.stderr


def test_a_small_receipt_holds_valid_pairs_that_were_verified_output_by_output(
    tmp_path,
):
    out = tmp_path / "receipt.json"
    done = run(
        "--pairs",
        "2",
        "--fills",
        str(FILLS),
        "--slides",
        "5",
        "--workers",
        "2",
        "--out",
        str(out),
        "--scratch",
        str(tmp_path),
    )
    assert done.returncode == 0, done.stdout + done.stderr
    receipt = json.loads(out.read_text("utf-8"))
    summary = receipt["summary"]
    assert summary["pairs"] == summary["valid_pairs"] == summary["controls_ok"] == 2
    assert summary["outputs_verified"] == 6 * FILLS
    for pair in receipt["samples"]:
        for key in ("fn", "o1", "f1"):
            sample = pair[key]
            assert sample["counts"] == {
                **{k: v * FILLS for k, v in PER_FILL.items()},
                "workbooks": FILLS,
            }
            assert sample["verify"]["verified"] == FILLS
            assert sample["rss"] > 0 and sample["output_bytes"] > 0
        assert pair["fn"]["verify"]["digest"] == pair["o1"]["verify"]["digest"]
    assert receipt["versions"]["python_pptx"] == "1.0.2"
    assert receipt["template"]["sha256"]
    assert list(tmp_path.glob("fp11-bench-*")) == []


def good(**over):
    base = {
        "kind": "ok",
        "wall_ns": 10,
        "rss": 5,
        "high_load": False,
        "counts": {**{k: v * 2 for k, v in PER_FILL.items()}, "workbooks": 2},
        "verify": {"verified": 2, "failure_count": 0, "digest": "same"},
    }
    return {**base, **over}


def test_a_failed_unequal_or_wrong_sample_is_not_counted_as_a_valid_pair():
    from bench import fast_fill as bench

    slow = good(wall_ns=100)
    wrong_text = good(verify={"verified": 2, "failure_count": 0, "digest": "other"})
    pairs = [
        (good(), slow),
        ({"kind": "crash", "high_load": False}, slow),
        (good(), wrong_text),
        (good(), good(verify={"verified": 1, "failure_count": 1, "digest": "same"})),
        (good(), good(counts={**good()["counts"], "rows_inserted": 5})),
        (good(), good(rss=0)),
    ]
    summary = bench.summarise(pairs, [good()] * 6, 2)
    assert summary["pairs"] == 6 and summary["valid_pairs"] == 1
    assert summary["speedup_fn_vs_o1"]["min"] == pytest.approx(10.0)
    assert summary["complete"] is False
    assert summary["target"]["speedup_met"] is False
    assert summary["target"]["rss_met"] is False


def test_a_target_is_met_only_when_every_pair_and_control_passed():
    from bench import fast_fill as bench

    pair = (good(), good(wall_ns=100))
    whole = bench.summarise([pair, pair], [good(), good()], 2)
    assert whole["complete"] is True
    assert (whole["target"]["speedup_met"], whole["target"]["rss_met"]) == (True, True)
    for pairs, controls in (
        ([pair, (good(), {"kind": "crash", "high_load": False})], [good(), good()]),
        ([pair, pair], [good(), {"kind": "timeout", "high_load": False}]),
        ([pair, pair], [good()]),
    ):
        part = bench.summarise(pairs, controls, 2)
        assert part["complete"] is False
        assert part["target"]["speedup_met"] is False
        assert part["target"]["rss_met"] is False


@pytest.mark.parametrize(
    "over",
    [
        {"counts": {**good()["counts"], "replacements": 0}},
        {"counts": {**good()["counts"], "row_templates_expanded": 1}},
        {"counts": {**good()["counts"], "charts_updated": 1}},
        {"counts": {**good()["counts"], "workbooks": 0}},
        {"verify": {"verified": 0, "failure_count": 2, "digest": "same"}},
        {"verify": {"verified": 2, "failure_count": 1, "digest": "same"}},
    ],
)
@pytest.mark.parametrize("side", [0, 1])
def test_a_pair_is_rejected_when_either_side_did_other_work_than_expected(over, side):
    from bench import fast_fill as bench

    pair = [good(), good(wall_ns=100)]
    pair[side] = {**pair[side], **over}
    assert bench.summarise([tuple(pair)], [good()], 2)["valid_pairs"] == 0
    assert (
        bench.summarise([(good(), good(wall_ns=100))], [good()], 2)["valid_pairs"] == 1
    )


def test_the_target_disposition_follows_the_minimum_speedup_and_maximum_rss_ratio():
    from bench import fast_fill as bench

    summary = bench.summarise(
        [
            (good(wall_ns=10, rss=20), good(wall_ns=99, rss=10)),
            (good(wall_ns=10), good(wall_ns=200)),
        ],
        [good(), good()],
        2,
    )
    assert summary["target"]["speedup_met"] is False
    assert summary["target"]["rss_met"] is False
    assert summary["rss_ratio_fn_over_o1"]["max"] == pytest.approx(2.0)


WRONG_REFS = (
    ("Sheet1!$B$2:$B$4", "Sheet1!$Z$20:$Z$22"),
    ("Sheet1!$C$1", "Sheet1!$B$1"),
    ("Sheet1!$A$2:$A$4", "Sheet1!$A$2:$A$3"),
)


def repoint(src: pathlib.Path, dst: pathlib.Path, ref: tuple[str, str]) -> None:
    """`src` with one worksheet reference of its chart changed; caches and cells stay."""
    old, new = (f"<c:f>{r}</c:f>".encode() for r in ref)
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst, "w") as b:
        for info in a.infolist():
            body = a.read(info)
            if info.filename == "ppt/charts/chart1.xml":
                assert old in body
                body = body.replace(old, new, 1)
            b.writestr(info, body)


def test_the_verifier_names_the_outputs_that_do_not_hold_their_record(tmp_path):
    from rusty_pptx import fast

    from bench import fast_fill as bench

    src = bench.build_template(tmp_path / "template.pptx", 4)
    out = tmp_path / "out"
    out.mkdir()
    for i in range(3):
        fast.fill_template(str(src), str(out / f"out-{i}.pptx"), bench.record(i))
    stale = bench.record(99)
    (out / "out-1.pptx").unlink()
    fast.fill_template(str(src), str(out / "out-1.pptx"), stale)
    (out / "out-2.pptx").write_bytes(b"not a package")
    for i, ref in enumerate(WRONG_REFS, start=3):
        right = out / "right.pptx"
        fast.fill_template(str(src), str(right), bench.record(i))
        repoint(right, out / f"out-{i}.pptx", ref)
        right.unlink()
    total = str(3 + len(WRONG_REFS))

    done = subprocess.run(
        [support.oracle_python(), "-I", str(SCRIPT), "--verify", str(out), total, "4"],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    verdict = json.loads(done.stdout.strip().splitlines()[-1])
    assert verdict["verified"] == 1
    failed = {(f["output"], f["field"]) for f in verdict["failures"]}
    assert (1, "slide") in failed and (1, "table") in failed
    assert (2, "reopen") in failed
    assert not any(f["output"] == 0 for f in verdict["failures"])
    for i in range(3, 3 + len(WRONG_REFS)):
        assert {field for output, field in failed if output == i} == {"refs"}
