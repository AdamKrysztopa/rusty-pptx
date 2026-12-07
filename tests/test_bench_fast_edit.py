"""The FP9 measurement script plans its pairs and writes a receipt that tells a failed or unequal
sample from a good one."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import zipfile

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


def run(*args, timeout=900):
    return subprocess.run(
        [sys.executable, "-m", "bench.fast_edit", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def test_dry_run_plans_balanced_pairs_and_runs_nothing():
    done = run("--dry-run", "--decks", "deck300", "deck10", "--pairs", "10")
    assert done.returncode == 0, done.stderr
    plan = json.loads(done.stdout)["plan"]
    assert [(r["deck"], r["pairs"]) for r in plan] == [("deck300", 10), ("deck10", 10)]
    for row in plan:
        assert len(row["orders"]) == row["pairs"]
        assert row["orders"].count("AB") == row["orders"].count("BA")


def test_a_deck10_receipt_has_valid_paired_samples_that_did_the_same_edit(tmp_path):
    out = tmp_path / "receipt.json"
    done = run(
        "--decks",
        "deck10",
        "--pairs",
        "2",
        "--out",
        str(out),
        "--scratch",
        str(tmp_path),
    )
    assert done.returncode == 0, done.stdout + done.stderr
    receipt = json.loads(out.read_text("utf-8"))
    deck = receipt["decks"]["deck10"]
    assert deck["summary"]["valid_pairs"] == 2
    assert deck["preflight"]["replacements"] > 0
    assert deck["preflight"]["proper_subset"]
    for pair in deck["samples"]:
        fast, oracle = pair["fast"], pair["oracle"]
        assert fast["replacements"] == oracle["replacements"] > 0
        assert fast["check"]["text_digest"] == oracle["check"]["text_digest"]
        assert fast["rss"] > 0 and oracle["rss"] > 0
        assert fast["open_ns"] + fast["replace_ns"] + fast["save_ns"] <= fast["wall_ns"]
    assert receipt["versions"]["python_pptx"] == "1.0.2"
    assert deck["sha256"]
    assert list(tmp_path.glob("fp9-bench-*")) == []


MEMBERS = ["ppt/slides/slide1.xml", "ppt/slides/slide2.xml"]
EXPECTED = {"matches": 3, "paragraphs": 2, "members": MEMBERS}


def good(**over):
    base = {
        "kind": "ok",
        "wall_ns": 10,
        "rss": 5,
        "open_ns": 1,
        "replace_ns": 1,
        "save_ns": 1,
        "high_load": False,
        "replacements": 3,
        "per_slide_total": 3,
        "addresses": 2,
        "check": {
            "occurrences_match_count": True,
            "text_digest": "same",
            "changed_names": MEMBERS,
            "proper_subset": True,
            "changed_in_scope": True,
        },
    }
    return {**base, **over}


def checked(**over):
    return {**good()["check"], **over}


def test_a_failed_or_unequal_sample_is_not_counted_as_a_valid_pair():
    from bench import fast_edit as bench

    slow = good(wall_ns=100)
    crashed = {"kind": "crash", "high_load": False}
    other_text = good(check=checked(text_digest="other"))
    other_count = good(replacements=4, per_slide_total=4)
    nothing = good(replacements=0, per_slide_total=0)
    everything = good(check=checked(proper_subset=False))
    pairs = [
        (good(), slow),
        (crashed, slow),
        (good(), other_text),
        (good(), other_count),
        (nothing, nothing),
        (everything, slow),
    ]
    summary = bench.summarise(pairs, EXPECTED)
    assert summary["pairs"] == 6 and summary["valid_pairs"] == 1
    assert summary["speedup"]["min"] == pytest.approx(10.0)
    assert summary["target"]["speedup_met"] is True
    assert summary["target"]["rss_met"] is True


@pytest.mark.parametrize(
    "over",
    [
        {"replacements": 0, "per_slide_total": 0},
        {"per_slide_total": 0},
        {"addresses": 0},
        {"addresses": 3},
        {"replacements": 4, "per_slide_total": 4},
        {
            "check": checked(
                changed_names=[*MEMBERS, "ppt/slideLayouts/slideLayout1.xml"]
            )
        },
        {"check": checked(changed_names=MEMBERS[:1])},
        {"check": checked(changed_names=[])},
        {"check": checked(changed_in_scope=False)},
        {"check": checked(occurrences_match_count=False)},
    ],
)
@pytest.mark.parametrize("side", [0, 1])
def test_a_pair_is_rejected_when_either_side_did_other_work_than_expected(over, side):
    from bench import fast_edit as bench

    pair = [good(), good(wall_ns=100)]
    pair[side] = {**pair[side], **over}
    assert bench.summarise([tuple(pair)], EXPECTED)["valid_pairs"] == 0
    assert bench.summarise([(good(), good(wall_ns=100))], EXPECTED)["valid_pairs"] == 1


def test_the_target_disposition_follows_the_minimum_speedup_and_maximum_rss_ratio():
    from bench import fast_edit as bench

    fast = good(wall_ns=10, rss=20)
    slow = good(wall_ns=99, rss=10)
    summary = bench.summarise(
        [(fast, slow), (good(wall_ns=10), good(wall_ns=200))], EXPECTED
    )
    assert summary["target"]["speedup_met"] is False
    assert summary["target"]["rss_met"] is False
    assert summary["rss_ratio"]["max"] == pytest.approx(2.0)


@pytest.mark.parametrize("pairs", ["0", "-3"])
def test_a_run_with_no_pairs_is_refused(pairs):
    done = run("--decks", "deck10", "--pairs", pairs)
    assert done.returncode != 0
    assert "at least 1" in done.stderr
    dry = run("--dry-run", "--pairs", pairs)
    assert dry.returncode != 0


def test_the_expected_work_is_found_by_scanning_the_run_texts(tmp_path):
    from bench import fast_edit as bench

    def slide(*paragraphs):
        body = "".join(
            "<a:p>"
            + "".join(
                "<a:br/>" if t == "BREAK" else f"<a:r><a:t>{t}</a:t></a:r>"
                for t in runs
            )
            + "</a:p>"
            for runs in paragraphs
        )
        return f"<p:sld>{body}</p:sld>".encode()

    src = tmp_path / "deck.pptx"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr(
            "ppt/slides/slide1.xml",
            slide(["a tok b", "tok"], ["none"], ["to", "k"], ["to", "BREAK", "k"]),
        )
        z.writestr("ppt/slides/slide2.xml", slide(["tok tok"]))
        z.writestr("ppt/slides/slide3.xml", slide(["nothing"]))
        z.writestr("ppt/slideLayouts/slideLayout1.xml", slide(["tok"]))
        z.writestr("ppt/notesSlides/notesSlide1.xml", slide(["x tok"]))
    assert bench.expected_work(src, {"tok": "T"}) == {
        "matches": 6,
        "paragraphs": 4,
        "members": [
            "ppt/notesSlides/notesSlide1.xml",
            "ppt/slides/slide1.xml",
            "ppt/slides/slide2.xml",
        ],
    }
    with pytest.raises(AssertionError):
        bench.expected_work(src, {"a&b": "T"})


def test_the_committed_workloads_hold_the_work_their_receipt_claims():
    from bench import fast_edit as bench

    src, mapping = bench.WORKLOADS["deck300"]
    work = bench.expected_work(src, mapping)
    assert (work["matches"], len(work["members"])) == (11, 11)
