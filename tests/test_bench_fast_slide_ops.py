"""The FP12 measurement script plans its pairs and writes a receipt that tells a failed sample
from a good one."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

from tests.lanes import MEASURED_PLATFORMS

REPO = pathlib.Path(__file__).resolve().parent.parent


def run(*args, timeout=900):
    return subprocess.run(
        [sys.executable, "-m", "bench.fast_slide_ops", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def test_dry_run_plans_balanced_pairs_for_the_three_workloads_and_runs_nothing():
    done = run("--dry-run")
    assert done.returncode == 0, done.stderr
    plan = json.loads(done.stdout)["plan"]
    assert [(r["workload"], r["op"], r["pairs"]) for r in plan] == [
        ("S10", "select", 6),
        ("P300", "split", 4),
        ("M10", "merge", 6),
    ]
    for row in plan:
        assert len(row["orders"]) == row["pairs"]
        assert row["orders"].count("AB") == row["orders"].count("BA")


def test_an_unknown_workload_is_refused():
    done = run("--dry-run", "--workloads", "S99")
    assert done.returncode != 0
    assert "unknown workload" in done.stderr


def test_the_full_workloads_are_the_ones_the_plan_names():
    from bench import fast_slide_ops as bench

    spec = bench.SPECS["full"]
    assert spec["S10"]["indices"] == list(range(0, 300, 30))
    assert spec["S10"]["deck"] == spec["P300"]["deck"] == "deck300"
    assert (spec["M10"]["decks"], spec["M10"]["slides"]) == (10, 30)


@pytest.mark.parametrize("flag", ["--pairs-select", "--pairs-split", "--pairs-merge"])
@pytest.mark.parametrize("value", ["0", "-2"])
def test_a_run_without_pairs_is_refused(flag, value):
    done = run("--dry-run", flag, value)
    assert done.returncode != 0
    assert "at least 1" in done.stderr


def oracle_minor():
    sys.path.insert(0, str(REPO / "scripts"))
    import oracle_envs

    found = oracle_envs.interpreter_of(oracle_envs.ORACLE_VENV)
    return found == f"{sys.version_info[0]}.{sys.version_info[1]}"


measured = pytest.mark.skipif(
    sys.platform not in MEASURED_PLATFORMS, reason="the load average is Unix-only"
)


@measured
@pytest.mark.skipif(not oracle_minor(), reason="the CPython minors differ")
def test_a_smoke_receipt_has_valid_paired_samples_for_every_operation(tmp_path):
    out = tmp_path / "receipt.json"
    done = run(
        "--size",
        "smoke",
        "--pairs-select",
        "2",
        "--pairs-split",
        "2",
        "--pairs-merge",
        "2",
        "--out",
        str(out),
        "--scratch",
        str(tmp_path),
    )
    assert done.returncode == 0, done.stdout + done.stderr
    receipt = json.loads(out.read_text("utf-8"))
    assert set(receipt["workloads"]) == {"S4", "P10", "M3"}
    for name, block in receipt["workloads"].items():
        assert block["summary"]["valid_pairs"] == 2, name
        assert block["summary"]["speedup"]["min"] > 0
        assert block["inputs"] and all(i["sha256"] for i in block["inputs"])
        for pair in block["samples"]:
            for side in ("fast", "baseline"):
                assert pair[side]["check"]["content_ok"], (name, side)
                assert pair[side]["check"]["slides"] == block["expected_slides"]
                assert pair[side]["check"]["notes"] == block["expected_notes"]
                assert pair[side]["check"]["images"] == block["expected_images"]
                assert pair[side]["rss"] > 0
            assert pair["fast"]["check"]["package_ok"]
            assert pair["fast"]["check"]["as_preflight"]
    assert receipt["workloads"]["M3"]["expected_notes"] > 0
    assert receipt["workloads"]["M3"]["expected_images"] > 0
    assert receipt["versions"]["python_pptx"] == "1.0.2"
    assert list(tmp_path.glob("fp12-bench-*")) == []


def sample(**changes):
    base = {
        "variant": "O",
        "kind": "ok",
        "wall_ns": 10,
        "rss": 5,
        "high_load": False,
        "check": {"content_ok": True, "package_ok": True, "as_preflight": True},
    }
    return {**base, **changes}


def test_a_failed_or_wrong_sample_is_not_counted_as_a_valid_pair():
    from bench import fast_slide_ops as bench

    fast = sample(variant="F")
    wrong = sample(check={"content_ok": False, "package_ok": True})
    torn = {"content_ok": True, "package_ok": False, "as_preflight": True}
    drifted = {"content_ok": True, "package_ok": True, "as_preflight": False}
    summary = bench.summarise(
        [
            (fast, sample(wall_ns=50)),
            (fast, {"variant": "O", "kind": "crash", "high_load": False}),
            (fast, wrong),
            (sample(variant="F", check=torn), sample()),
            (sample(variant="F", check=drifted), sample()),
        ]
    )
    assert summary["pairs"] == 5 and summary["valid_pairs"] == 1
    assert summary["speedup"]["min"] == pytest.approx(5.0)


def block(planned, attempted, good):
    summary = {"pairs": attempted, "valid_pairs": good}
    return {"S10": {"planned_pairs": planned, "summary": summary}}


@pytest.mark.parametrize(
    ("workloads", "passes"),
    [
        (block(6, 6, 6), True),
        (block(6, 6, 5), False),
        (block(6, 5, 5), False),
        (block(0, 0, 0), False),
        ({}, False),
    ],
)
def test_the_receipt_needs_every_planned_pair_and_at_least_one(workloads, passes):
    from bench import fast_slide_ops as bench

    assert (bench.receipt_failures(workloads) == []) is passes


@pytest.fixture(scope="module")
def merge_case(tmp_path_factory):
    """Three small inputs with a picture and notes, and what their merge must hold."""
    from bench import fast_slide_ops as bench
    from tests.fast import slide_support as ss

    folder = tmp_path_factory.mktemp("bench-case")
    decks = ss.build_decks(folder, sdk_clean=True)
    inputs = [decks["other"], decks["theme"]]
    return bench, inputs, bench.expected_outputs({"op": "merge"}, inputs)


def test_the_content_check_sees_lost_notes_pictures_and_text(merge_case, tmp_path):
    from rusty_pptx import fast

    from tests.fast import slide_support as ss

    bench, inputs, expected = merge_case
    good = tmp_path / "good.pptx"
    fast.merge(inputs, good)
    checked = bench.check_output({"op": "merge"}, expected, good, "O")
    assert checked["content_ok"] and checked["notes"] == 2 and checked["images"] == 1

    members = ss.read_members(good)
    media = [n for n in members if n.startswith("ppt/media/")]
    assert media
    plants = {
        "empty pictures": {name: b"" for name in media},
        "other note": {
            n: b.replace(b"other notes", b"")
            for n, b in members.items()
            if n.startswith("ppt/notesSlides/") and n.endswith(".xml")
        },
        "slide text": {
            "ppt/slides/slide1.xml": members["ppt/slides/slide1.xml"].replace(
                b"Other one", b"Other 1"
            )
        },
    }
    for label, changed in plants.items():
        bad = tmp_path / f"{label}.pptx"
        ss.rewrite_members(good, bad, {**members, **changed})
        assert not bench.check_output({"op": "merge"}, expected, bad, "O")[
            "content_ok"
        ], label


@measured
@pytest.mark.skipif(not oracle_minor(), reason="the CPython minors differ")
def test_the_baseline_carries_what_the_fast_merge_carries(merge_case, tmp_path):
    bench, inputs, expected = merge_case
    spec = {"op": "merge", "inputs": [str(p) for p in inputs]}
    out = tmp_path / "baseline.pptx"
    verdict = bench.produce("O", spec, out)
    assert verdict.kind == "ok", verdict.stderr
    assert bench.check_output(spec, expected, out, "O")["content_ok"]


COUNT_OPENS = """
import sys
sys.path.insert(0, sys.argv[1])
import pptx
from bench import fast_slide_ops
opened, real = [], pptx.Presentation
pptx.Presentation = lambda path: (opened.append(path), real(path))[1]
fast_slide_ops.baseline_split(sys.argv[2], sys.argv[3], pptx)
print(len(opened))
"""


def test_the_split_baseline_opens_its_source_once(merge_case, tmp_path):
    from tests.fast import support

    bench, inputs, _ = merge_case
    out = tmp_path / "out"
    done = subprocess.run(
        [
            support.oracle_python(),
            "-I",
            "-c",
            COUNT_OPENS,
            str(REPO),
            str(inputs[0]),
            str(out),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=300,
    )
    assert int(done.stdout) == 1
    source = bench.records(inputs[0])
    found = [bench.records(f) for f in sorted(out.glob("slide-*.pptx"))]
    assert [len(one) for one in found] == [1] * len(source)
    assert [one[0]["shapes"] for one in found] == [s["shapes"] for s in source]
