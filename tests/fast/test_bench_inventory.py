"""The inventory benchmark runner: its plan, its refusals and one real pair on small decks."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

from tests.fast import support

RUNNER = [str(support.REPO / "bench" / "fast_inventory.py")]


def run(
    *args: str, timeout: int = 900, env: dict | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", *RUNNER, *args],
        capture_output=True,
        text=True,
        cwd=support.REPO,
        timeout=timeout,
        env=env,
        check=False,
    )


def test_a_dry_run_lists_the_decks_jobs_orders_and_targets_and_starts_nothing():
    done = run("--dry-run", "--pairs", "4")
    assert done.returncode == 0, done.stderr
    plan = json.loads(done.stdout)
    assert plan["pairs"] == 4
    assert plan["decks"] == ["deck300", "small", "large"]
    assert [(r["deck"], r["job"]) for r in plan["plan"]] == [
        (deck, job)
        for deck in ("deck300", "small", "large")
        for job in ("inventory", "metadata", "thumbnail", "extract")
    ]
    for row in plan["plan"]:
        assert sorted(row["orders"]) == ["AB", "AB", "BA", "BA"]
    assert plan["speedup_min"] == 50.0
    assert plan["speedup_jobs"] == ["inventory", "metadata"]
    assert plan["rss_growth_max_bytes"] == 4 << 20


def test_the_order_of_a_pair_is_seeded_and_repeatable():
    first = json.loads(run("--dry-run", "--pairs", "6").stdout)["plan"]
    second = json.loads(run("--dry-run", "--pairs", "6").stdout)["plan"]
    assert first == second
    assert len({tuple(r["orders"]) for r in first}) > 1


def test_zero_pairs_is_refused():
    assert run("--dry-run", "--pairs", "0").returncode != 0


def test_the_reference_names_follow_the_extractor_rules():
    from bench import fast_inventory as bench

    assert bench.output_names(
        [
            "/ppt/a/pic.png",
            "/ppt/b/pic.png",
            "/ppt/c/PIC.png",
            "/ppt/d/pic~2.png",
            "/ppt/e/noext",
            "/ppt/f/noext",
            "/ppt/g/my image.png",
        ]
    ) == [
        "pic.png",
        "pic~2.png",
        "PIC~3.png",
        "pic%7E2.png",
        "noext",
        "noext~2",
        "my%20image.png",
    ]


def test_the_verdicts_name_the_two_questions_the_plan_asks():
    from bench import fast_inventory as bench

    def row(deck, job, speed, rss_mb):
        return {
            "deck": deck,
            "job": job,
            "speedup": {"min": speed, "geomean": speed},
            "rss_mb": {"candidate": {"median": rss_mb}},
        }

    ok = [
        row("large", "inventory", 60.0, 30.0),
        row("large", "metadata", 50.0, 30.0),
        row("small", "inventory", 1.0, 28.0),
        row("small", "metadata", 1.0, 28.0),
    ]
    got = bench.verdicts(ok)
    assert (
        got["speedup_50x"]["inventory"]["met"] and got["speedup_50x"]["metadata"]["met"]
    )
    assert got["rss_growth"]["inventory"]["met"] is True
    slow = [row("large", "inventory", 49.9, 30.0), *ok[1:]]
    assert bench.verdicts(slow)["speedup_50x"]["inventory"]["met"] is False
    grown = [row("large", "metadata", 60.0, 40.0)]
    grown += [row("small", "metadata", 1.0, 30.0)]
    assert bench.verdicts(grown)["rss_growth"]["metadata"]["met"] is False


def measured(monkeypatch, tmp_path, fail=None, pairs=2):
    """`measure` over the three required decks with a child that never starts a process: the
    candidate answers in 1 ms and the oracle in 100 ms, so every pair is a 100x pair. `fail(side,
    job, deck, nth)` names the children that die."""
    from bench import fast_inventory as bench

    decks = {}
    for name in ("deck300", "small", "large"):
        decks[name] = tmp_path / f"{name}.pptx"
        decks[name].write_bytes(name.encode())
    calls = {}

    def child(python, *args):
        if args[0] == "info":
            return {"minor": [3, 13]}
        side, job, path = args[:3]
        deck = pathlib.Path(path).stem
        nth = calls[side, job, deck] = calls.get((side, job, deck), 0) + 1
        if fail and fail(side, job, deck, nth):
            raise bench.SampleFailed("timeout", f"{side} {job} {deck}")
        fast = side == "candidate"
        return {
            "wall_ns": 1_000_000 if fast else 100_000_000,
            "rss": 30_000_000 if fast else 90_000_000,
            "fields": 15,
        }

    monkeypatch.setattr(bench, "run_child", child)
    monkeypatch.setattr(bench, "preflight", lambda *args: None)
    return bench.measure(
        pathlib.Path("candidate"), pathlib.Path("oracle"), pairs, decks, tmp_path, True
    )


def test_a_clean_run_is_complete_and_meets_the_speedup(monkeypatch, tmp_path):
    report = measured(monkeypatch, tmp_path)
    assert report["killed"] == []
    verdicts = report["verdicts"]
    assert verdicts["complete"] is True
    for job in ("inventory", "metadata"):
        assert verdicts["speedup_50x"][job]["met"] is True
        assert verdicts["speedup_50x"][job]["complete"] is True


def test_a_failed_pair_makes_the_verdict_incomplete_and_never_met(
    monkeypatch, tmp_path
):
    report = measured(
        monkeypatch,
        tmp_path,
        fail=lambda side, job, deck, nth: (
            (side, job, deck, nth) == ("candidate", "inventory", "large", 2)
        ),
    )
    assert len(report["killed"]) == 1
    assert report["verdicts"]["speedup_50x"]["inventory"]["met"] is False
    row = next(
        r for r in report["results"] if (r["deck"], r["job"]) == ("large", "inventory")
    )
    assert (row["pairs"], row["planned_pairs"]) == (1, 2)
    assert row["raw"], "the surviving pair is kept"
    verdicts = report["verdicts"]
    assert verdicts["complete"] is False
    assert verdicts["speedup_50x"]["inventory"]["complete"] is False
    assert verdicts["speedup_50x"]["inventory"]["met"] is False
    assert verdicts["speedup_50x"]["metadata"]["met"] is True
    assert verdicts["rss_growth"]["inventory"]["met"] is False
    assert verdicts["rss_growth"]["metadata"]["met"] is True


def test_a_row_with_every_sample_killed_makes_the_verdict_incomplete(
    monkeypatch, tmp_path
):
    report = measured(
        monkeypatch,
        tmp_path,
        fail=lambda side, job, deck, nth: (job, deck) == ("metadata", "small"),
    )
    assert report["verdicts"]["complete"] is False
    assert report["verdicts"]["rss_growth"]["metadata"]["met"] is False


COUNTING_CHILD = r"""
import base64, json, sys, zipfile
sys.path.insert(0, sys.argv[1])
from bench import fast_inventory as bench

job, path = sys.argv[2:4]
opens, reads, selections, encodes = [], [], [], []
real = zipfile.ZipFile


class Counting(real):
    def __init__(self, *args, **kwargs):
        opens.append(str(args[0]))
        super().__init__(*args, **kwargs)

    def read(self, name, *args, **kwargs):
        reads.append(name if isinstance(name, str) else name.filename)
        return super().read(name, *args, **kwargs)




def spy(name):
    original = getattr(base64, name)

    def run(*args, **kwargs):
        encodes.append(name)
        return original(*args, **kwargs)

    return run


load = bench.load_module


def counted(*args):
    module = load(*args)
    if hasattr(module, "media_parts"):
        wrapped = module.media_parts

        def media_parts(pkg):
            selections.append(1)
            return wrapped(pkg)

        module.media_parts = media_parts
    return module


bench.load_module = counted
call = bench.oracle_job(job, path, None)
zipfile.ZipFile = Counting
for name in ("b64encode", "b64decode"):
    setattr(base64, name, spy(name))
result = call()
print(json.dumps({
    "zip_opens": len(opens),
    "reads": reads,
    "selections": len(selections),
    "encodes": encodes,
    "result": type(result).__name__,
}))
"""


def counted_reference(job, deck):
    done = subprocess.run(
        [
            support.oracle_python(),
            "-I",
            "-c",
            COUNTING_CHILD,
            str(support.REPO),
            job,
            str(deck),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-1500:]
    return json.loads(done.stdout)


def test_the_thumbnail_reference_opens_the_archive_once_and_reads_two_members(fp6_deck):
    counted = counted_reference("thumbnail", fp6_deck)
    assert counted["zip_opens"] == 1
    assert counted["reads"] == ["_rels/.rels", "docProps/thumbnail.jpeg"]
    assert counted["encodes"] == []
    assert counted["result"] == "bytes"


def test_the_thumbnail_reference_validates_the_root_relationship(tmp_path, fp6_deck):
    import zipfile

    from tests.fast import fp6_support

    broken = tmp_path / "no-main.pptx"
    broken.write_bytes(
        fp6_support.rewrite(
            fp6_deck,
            lambda info, body: (
                (
                    info,
                    body.replace(
                        b"officeDocument/2006/relationships/officeDocument", b"x"
                    ),
                )
                if info.filename == "_rels/.rels"
                else (info, body)
            ),
        )
    )
    assert zipfile.is_zipfile(broken)
    done = subprocess.run(
        [
            support.oracle_python(),
            "-I",
            "-c",
            COUNTING_CHILD,
            str(support.REPO),
            "thumbnail",
            str(broken),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode != 0, "a package with no main part is refused"


def test_the_inventory_reference_selects_media_once(fp6_deck):
    counted = counted_reference("inventory", fp6_deck)
    assert counted["selections"] == 1


def test_one_real_pair_on_small_decks_writes_a_receipt_without_deck_content(
    tmp_path, fp6_deck
):
    out = tmp_path / "receipt.json"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    done = run(
        "--pairs",
        "1",
        "--deck",
        str(fp6_deck),
        "--deck",
        str(support.CHARTS),
        "--candidate-python",
        sys.executable,
        "--oracle-python",
        support.oracle_python(),
        "--allow-different-minors",
        "--out",
        str(out),
        env={**os.environ, "TMPDIR": str(scratch)},
    )
    assert done.returncode == 0, done.stderr[-3000:]
    receipt = json.loads(out.read_text("utf-8"))
    assert receipt["killed"] == []
    assert [(r["deck"], r["job"]) for r in receipt["results"]] == [
        (deck, job)
        for deck in ("fp6", "charts")
        for job in ("inventory", "metadata", "thumbnail", "extract")
    ]
    for r in receipt["results"]:
        assert r["pairs"] == 1 and len(r["raw"]) == 1
        assert r["speedup"]["min"] > 0 and r["rss_ratio"]["max"] > 0
        assert r["wall_ms"]["candidate"]["median"] > 0
        assert r["rss_mb"]["oracle"]["median"] > 0
        assert r["deck_sha256"] and r["output"]
    extract = next(
        r for r in receipt["results"] if (r["deck"], r["job"]) == ("fp6", "extract")
    )
    assert extract["output"]["files"] == extract["oracle_output"]["files"] == 4
    assert extract["output"]["bytes"] == extract["oracle_output"]["bytes"] > 300_000
    assert set(receipt["verdicts"]) == {"speedup_50x", "rss_growth", "complete"}
    assert list(scratch.iterdir()) == [], "the run removes what it creates"
