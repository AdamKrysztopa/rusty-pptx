"""The FP8 measurement script plans its pairs and writes a receipt that tells a failed sample from a
good one."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import zipfile

import pytest

from tests.lanes import MEASURED_PLATFORMS

REPO = pathlib.Path(__file__).resolve().parent.parent


def run(*args, timeout=600):
    return subprocess.run(
        [sys.executable, "-m", "bench.fast_zip_write", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def test_dry_run_plans_balanced_pairs_for_both_baselines_and_runs_nothing():
    done = run(
        "--dry-run",
        "--decks",
        "deck300",
        "media",
        "--pairs-deck",
        "10",
        "--pairs-media",
        "6",
    )
    assert done.returncode == 0, done.stderr
    plan = json.loads(done.stdout)["plan"]
    assert [(r["deck"], r["baseline"], r["pairs"]) for r in plan] == [
        ("deck300", "C", 10),
        ("deck300", "O", 10),
        ("media", "C", 6),
        ("media", "O", 6),
    ]
    for row in plan:
        assert len(row["orders"]) == row["pairs"]
        assert row["orders"].count("AB") == row["orders"].count("BA")


def test_the_oracle_interpreter_comes_from_the_repository_resolver():
    from bench import fast_zip_write as bench

    sys.path.insert(0, str(REPO / "scripts"))
    import oracle_envs

    assert bench.oracle_python() == oracle_envs.venv_python(oracle_envs.ORACLE_VENV)


def oracle_minor():
    sys.path.insert(0, str(REPO / "scripts"))
    import oracle_envs

    found = oracle_envs.interpreter_of(oracle_envs.ORACLE_VENV)
    return found, found == f"{sys.version_info[0]}.{sys.version_info[1]}"


measured = pytest.mark.skipif(
    sys.platform not in MEASURED_PLATFORMS, reason="the load average is Unix-only"
)


@measured
@pytest.mark.skipif(not oracle_minor()[1], reason="the CPython minors differ")
def test_a_deck10_receipt_has_valid_paired_samples(tmp_path):
    out = tmp_path / "receipt.json"
    done = run(
        "--decks",
        "deck10",
        "--pairs-deck",
        "2",
        "--out",
        str(out),
        "--scratch",
        str(tmp_path),
    )
    assert done.returncode == 0, done.stdout + done.stderr
    receipt = json.loads(out.read_text("utf-8"))
    deck = receipt["decks"]["deck10"]
    assert deck["fast_failures"] == 0
    assert set(deck["baselines"]) == {"C", "O"}
    for name, block in deck["baselines"].items():
        assert block["summary"]["valid_pairs"] == 2, name
        assert block["summary"]["speedup"]["min"] > 0
        for pair in block["samples"]:
            assert pair["fast"]["check"]["only_core_changed"]
            assert pair["fast"]["check"]["source_order_kept"]
            assert pair["fast"]["check"]["title_ok"]
            assert pair["baseline"]["check"]["title_ok"]
            assert pair["fast"]["rss"] > 0 and pair["baseline"]["rss"] > 0
    assert receipt["versions"]["python_pptx"] == "1.0.2"
    assert deck["sha256"]
    assert list(tmp_path.glob("fp8-bench-*")) == []


def good_sample(**changes):
    sample = {
        "kind": "ok",
        "wall_ns": 10,
        "rss": 5,
        "open_ns": 1,
        "edit_ns": 1,
        "save_ns": 1,
        "high_load": False,
        "check": {"title_ok": True, "content_ok": True},
    }
    return {**sample, **changes}


def test_a_failed_sample_is_not_counted_as_a_valid_pair():
    from bench import fast_zip_write as bench

    ok = good_sample()
    crashed = {"kind": "crash", "high_load": False}
    wrong = good_sample(check={"title_ok": False, "content_ok": True})
    summary = bench.summarise(
        [(ok, good_sample(wall_ns=50)), (crashed, ok), (ok, wrong)]
    )
    assert summary["pairs"] == 3 and summary["valid_pairs"] == 1
    assert summary["speedup"]["min"] == pytest.approx(5.0)


@pytest.mark.parametrize("side", ["fast", "baseline"])
def test_a_pair_with_unexpected_members_is_not_valid(side):
    from bench import fast_zip_write as bench

    dropped = good_sample(check={"title_ok": True, "content_ok": False})
    ok = good_sample(wall_ns=100)
    pair = (dropped, ok) if side == "fast" else (ok, dropped)
    assert bench.summarise([pair])["valid_pairs"] == 0


def zip_of(path, members):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return path


CORE_XML = (
    '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
    'metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
    "<dc:title>{}</dc:title></cp:coreProperties>"
)


def test_a_baseline_save_that_drops_a_member_fails_the_content_check(tmp_path):
    from bench import fast_zip_write as bench

    core = CORE_XML.format(bench.TITLE)
    members = {
        bench.CORE: core,
        "ppt/slides/slide1.xml": "<a/>",
        "ppt/slides/slide2.xml": "<b/>",
    }
    src = zip_of(tmp_path / "src.pptx", members)
    reference = bench.member_digests(zip_of(tmp_path / "ref.pptx", members))
    kept = zip_of(tmp_path / "kept.pptx", members)
    dropped = zip_of(
        tmp_path / "dropped.pptx",
        {k: v for k, v in members.items() if k != "ppt/slides/slide2.xml"},
    )
    assert bench.check_output(src, kept, "C", reference)["content_ok"]
    check = bench.check_output(src, dropped, "C", reference)
    assert check["title_ok"] and not check["content_ok"]
    assert not bench.check_output(src, dropped, "F", {})["content_ok"]


def test_a_receipt_with_a_baseline_without_valid_pairs_fails():
    from bench import fast_zip_write as bench

    ok = good_sample()
    deck = {
        "fast_failures": 0,
        "baselines": {
            "C": {"summary": bench.summarise([(ok, ok)] * 2)},
            "O": {
                "summary": bench.summarise(
                    [(ok, {"kind": "crash", "high_load": False})] * 2
                )
            },
        },
    }
    assert bench.receipt_failures({"deck300": deck}) == [
        "deck300 baseline O: 0 of 2 pairs are valid"
    ]
    deck["baselines"]["O"]["summary"] = bench.summarise([(ok, ok)] * 2)
    assert bench.receipt_failures({"deck300": deck}) == []
    deck["baselines"]["C"]["summary"] = bench.summarise(
        [(ok, ok), (ok, {"kind": "crash", "high_load": False})]
    )
    assert bench.receipt_failures({"deck300": deck}) == [
        "deck300 baseline C: 1 of 2 pairs are valid"
    ]


def environment(**changes):
    found = {
        "source_hash": "abc",
        "profile": "release",
        "opt_level": "3",
        "test_hooks": False,
        "entry_point": True,
        "python_minor": [3, 13],
    }
    oracle = {"python_pptx": "1.0.2", "python_minor": [3, 13]}
    return found | changes.pop("candidate", {}), oracle | changes.pop("oracle", {})


@pytest.mark.parametrize(
    ("changes", "mentions"),
    [
        ({}, None),
        ({"candidate": {"source_hash": "stale"}}, "source hash"),
        ({"candidate": {"profile": "debug", "opt_level": "0"}}, "release"),
        ({"candidate": {"opt_level": "1"}}, "release"),
        ({"candidate": {"test_hooks": True}}, "test hooks"),
        ({"candidate": {"entry_point": False}}, "_fast_zip_rewrite"),
        ({"candidate": {"python_minor": [3, 9]}}, "CPython"),
        ({"oracle": {"python_pptx": "1.0.1"}}, "python-pptx"),
    ],
)
def test_an_unverified_environment_is_refused(changes, mentions):
    from bench import fast_zip_write as bench

    candidate, oracle = environment(**changes)
    problems = bench.environment_problems(candidate, oracle, "abc")
    if mentions is None:
        assert problems == []
    else:
        assert len(problems) == 1 and mentions in problems[0], problems


def test_a_run_in_a_bad_environment_samples_nothing(monkeypatch, tmp_path, capsys):
    from bench import fast_zip_write as bench

    candidate, oracle = environment(candidate={"source_hash": "stale"})
    monkeypatch.setattr(
        bench, "collect_environment", lambda: (candidate, oracle, "abc")
    )
    monkeypatch.setattr(
        bench, "sample", lambda *a: pytest.fail("a sample ran in a bad environment")
    )
    args = bench.argparse.Namespace(
        decks=["deck10"],
        pairs_deck=1,
        pairs_media=1,
        out=None,
        scratch=str(tmp_path),
        dry_run=False,
    )
    assert bench.run(args) == 2
    assert "source hash" in capsys.readouterr().err
    assert list(tmp_path.glob("fp8-bench-*")) == []


@measured
@pytest.mark.skipif(oracle_minor()[1], reason="the CPython minors match")
def test_a_candidate_of_another_minor_than_the_oracle_is_refused(tmp_path):
    done = run("--decks", "deck10", "--scratch", str(tmp_path))
    assert done.returncode == 2, done.stdout + done.stderr
    assert "CPython" in done.stderr
    assert done.stdout == ""
    assert list(tmp_path.iterdir()) == []
