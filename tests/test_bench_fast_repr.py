"""`bench.fast_repr`: its plan, one real pair, and the arithmetic of its summary."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from rusty_pptx import fast

from bench import fast_repr
from tests.fast import support
from tests.fast.tree import to_tree

DECK10 = support.REPO / "bench" / "fixtures" / "deck10.pptx"


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "bench.fast_repr", *args],
        cwd=support.REPO,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


SCHEDULE = {
    "P": ["E", "L", "J-msgspec", "J-pydantic"],
    "PT-hold": ["E", "L", "J-msgspec", "J-pydantic", "O"],
    "PT-stream": ["E", "L", "O"],
    "P1": ["E", "L", "O"],
    "RET": ["E", "L"],
    "GC": ["E", "L", "J-msgspec", "J-pydantic"],
    "ATTR": ["E", "J-msgspec", "J-pydantic"],
    "PHASE": ["E"],
}


def expected_schedule(decks, pairs):
    """The plan written out from the table above, not from `fast_repr.plan`."""
    out = []
    for deck in decks:
        for workload, variants in SCHEDULE.items():
            if workload == "ATTR" and deck not in ("deck10", "deck300", "charts"):
                continue
            for pair in range(pairs[deck]):
                order = variants if pair % 2 == 0 else variants[::-1]
                out += [(deck, workload, pair, v) for v in order]
    return out


def test_dry_run_lists_every_sample_of_the_plan_and_runs_none():
    done = run("--decks", "deck300", "charts", "--dry-run")
    assert done.returncode == 0, done.stderr
    lines = [tuple(line.split("\t")) for line in done.stdout.splitlines()]
    want = expected_schedule(["deck300", "charts"], {"deck300": 10, "charts": 10})
    assert len(want) == 500
    assert lines == [(d, w, f"pair {p}", v) for d, w, p, v in want]
    assert "500 samples" in done.stderr


@pytest.mark.parametrize(
    "deck,pairs", [("deck10", 1), ("deck300", 10), ("deck1000", 6), ("deck5000", 4)]
)
def test_the_plan_is_the_schedule_of_the_table_on_every_deck(deck, pairs):
    got = fast_repr.plan(
        [deck], set(fast_repr.CANDIDATES) | {"O"}, None, list(fast_repr.WORKLOADS)
    )
    assert got == expected_schedule([deck], {deck: pairs})
    streamed = [(p, v) for d, w, p, v in got if w == "PT-stream"]
    assert {v for _, v in streamed} == {"E", "L", "O"}
    assert len(streamed) == 3 * pairs


def test_one_pair_on_deck10_gives_a_well_formed_result_file(tmp_path):
    out = tmp_path / "pair.json"
    done = run(
        "--decks", "deck10", "--pairs", "1", "--variants", "E,L,O", "--out", str(out)
    )
    assert done.returncode == 0, done.stderr
    report = json.loads(out.read_text())
    assert report["environment"]["candidate_python"].startswith("3.")
    samples = report["samples"]
    assert samples and all(s["status"] == "ok" for s in samples), [
        s for s in samples if s["status"] != "ok"
    ]
    seen = {(s["workload"], s["variant"]) for s in samples}
    assert {("PT-hold", "E"), ("PT-hold", "L"), ("PT-hold", "O")} <= seen
    assert {("P1", "O"), ("PT-stream", "O"), ("RET", "L"), ("GC", "E")} <= seen
    for s in samples:
        result = s["result"]
        assert result["rss"] > 0 and result["footprint_peak"] > 0
        if s["workload"] in ("P", "PT-hold", "PT-stream", "P1", "RET", "PHASE"):
            assert result["wall_ns"] > 0
        if s["workload"] == "GC":
            assert result["produce_ns"] > 0 and result["gc_ns"] > 0
        assert isinstance(s["loaded"], bool) and s["load_1m"] >= 0
    summary = fast_repr.summarise(report)
    entry = summary["decks"]["deck10"]
    assert entry["failed"] == []
    hold = entry["speedup_vs_python_pptx"]["PT-hold E"]
    assert hold["n"] == 1 and hold["geomean"] > 1
    assert entry["lazy_vs_eager"]["PT-hold wall E/L"]["n"] == 1
    assert entry["eager_phases"]["materialise_share"] > 0
    assert entry["gc_and_objects"]["E"]["objects"] > 0


def test_a_child_over_the_ceiling_is_a_reported_result_not_a_retry(monkeypatch):
    from tests import child_watch

    seen = []

    def killed(argv, timeout, **kw):
        seen.append(argv)
        return child_watch.Verdict("memory", -9, "", "", 1.0, "process 1 held 9000 MB")

    monkeypatch.setattr(child_watch, "run", killed)
    record = fast_repr.sample(sys.executable, sys.executable, ("deck10", "P", 0, "E"))
    assert len(seen) == 1
    assert record["status"] == "memory" and "9000" in record["why"]
    assert "result" not in record


def sample(workload, variant, pair, deck="deck300", **result):
    return {
        "deck": deck,
        "workload": workload,
        "pair": pair,
        "variant": variant,
        "load_1m": 1.0,
        "loaded": False,
        "status": "ok",
        "seconds": 1.0,
        "result": result,
    }


def synthetic(e_over_l=(1.2, 1.5), l_rss=1.0, e_rss=1.2) -> dict:
    samples = []
    for pair, ratio in enumerate(e_over_l):
        samples += [
            sample("PT-hold", "O", pair, wall_ns=1000, rss=100),
            sample("PT-hold", "E", pair, wall_ns=100 * ratio, rss=100 * e_rss),
            sample("PT-hold", "L", pair, wall_ns=100, rss=100 * l_rss),
            sample("GC", "E", pair, gc_ns=30, wall_ns=100, objects_result=10),
            sample("PHASE", "E", pair, wall_ns=100, materialise_ns=60, objects=5),
            sample("P", "E", pair, wall_ns=100, rss=100),
            sample(
                "P", "J-msgspec", pair, wall_ns=50, rss=90, emit_ns=20, decode_ns=30
            ),
            sample("PT-hold", "J-msgspec", pair, wall_ns=50 * ratio, rss=90),
            sample(
                "ATTR",
                "E",
                pair,
                ns_per_read={"run.text": 10.0 + 10 * pair, "shape.left": 30.0},
            ),
        ]
    return {"environment": {}, "samples": samples}


def test_summary_arithmetic_on_a_synthetic_file():
    summary = fast_repr.summarise(synthetic())
    entry = summary["decks"]["deck300"]
    speed = entry["speedup_vs_python_pptx"]["PT-hold E"]
    assert speed["min"] == pytest.approx(1000 / 150)
    assert speed["geomean"] == pytest.approx((1000 / 120 * 1000 / 150) ** 0.5)
    rss = entry["rss_ratio_vs_python_pptx"]["PT-hold E"]
    assert rss["max"] == pytest.approx(1.2)
    versus = entry["lazy_vs_eager"]["PT-hold wall E/L"]
    assert (versus["min"], versus["max"]) == (pytest.approx(1.2), pytest.approx(1.5))
    assert entry["eager_phases"]["materialise_share"] == pytest.approx(0.6)
    assert entry["gc_and_objects"]["E"]["gc_share_of_pt_hold"] == pytest.approx(
        30 / 135
    )
    j = entry["json_vs_eager"]
    assert j["P J-msgspec wall/E"]["geomean"] == pytest.approx(0.5)
    assert j["J-msgspec decode_ns median"] == 30
    assert entry["attr_ns"]["E"] == {"run.text": 15.0, "shape.left": 30.0}
    assert entry["attr_ns"]["J-msgspec"] is None


def decision(summary):
    return summary["decisions"]["per_deck"]["deck300"]


def test_the_rule_recommends_lazy_only_when_min_ratio_and_rss_both_hold():
    met = decision(fast_repr.summarise(synthetic()))
    assert met["lazy rule met on this interpreter"] is True
    slow = decision(fast_repr.summarise(synthetic(e_over_l=(1.05, 1.5))))
    assert slow["lazy rule met on this interpreter"] is False
    heavy = decision(fast_repr.summarise(synthetic(l_rss=1.5, e_rss=1.2)))
    assert heavy["lazy rule met on this interpreter"] is False


def test_triggers_and_the_json_flag_fire_on_the_numbers_they_name():
    fired = decision(fast_repr.summarise(synthetic()))
    assert fired["trigger materialise over 50% of parse wall"] is True
    assert fired["trigger gc over 20% of PT-hold"] is True
    assert fired["E RSS ratio above 1.0 on PT-hold or PT-stream"] is True
    assert fired["a J variant beats E by 1.5x on PT-hold"] is True
    quiet = synthetic(e_rss=0.5)
    for s in quiet["samples"]:
        if s["workload"] == "GC":
            s["result"]["gc_ns"] = 1
        if s["workload"] == "PHASE":
            s["result"]["materialise_ns"] = 10
        if s["variant"] == "J-msgspec":
            s["result"]["wall_ns"] = 90
    calm = decision(fast_repr.summarise(quiet))
    assert calm["trigger materialise over 50% of parse wall"] is False
    assert calm["trigger gc over 20% of PT-hold"] is False
    assert calm["E RSS ratio above 1.0 on PT-hold or PT-stream"] is False
    assert calm["a J variant beats E by 1.5x on PT-hold"] is False


def test_a_failed_sample_is_listed_and_dropped_from_the_ratios():
    report = synthetic()
    report["samples"][1]["status"] = "memory"
    report["samples"][1]["why"] = "over the ceiling"
    entry = fast_repr.summarise(report)["decks"]["deck300"]
    assert entry["failed"][0]["status"] == "memory"
    assert entry["speedup_vs_python_pptx"]["PT-hold E"]["n"] == 1


def test_pooled_files_add_pairs_to_the_same_samples(tmp_path):
    files = []
    for number in range(2):
        path = tmp_path / f"{number}.json"
        path.write_text(json.dumps(synthetic()))
        files.append(str(path))
    pooled = fast_repr.pool(files)
    assert len(pooled["samples"]) == 2 * len(synthetic()["samples"])
    entry = fast_repr.summarise(pooled)["decks"]["deck300"]
    assert entry["speedup_vs_python_pptx"]["PT-hold E"]["n"] == 4
    assert entry["lazy_vs_eager"]["PT-hold wall E/L"]["n"] == 4
    done = run("--summarise", *files)
    assert done.returncode == 0, done.stderr
    assert (
        json.loads(done.stdout)["decks"]["deck300"]["speedup_vs_python_pptx"][
            "PT-hold E"
        ]["n"]
        == 4
    )


def lazy_failed_once(**kwargs) -> dict:
    report = synthetic(**kwargs)
    first = next(
        s
        for s in report["samples"]
        if s["workload"] == "PT-hold" and s["variant"] == "L"
    )
    first["status"] = "memory"
    first["why"] = "over the ceiling"
    return report


def test_a_failed_pair_cannot_turn_a_rejection_into_a_recommendation():
    report = lazy_failed_once(e_over_l=(1.05, 1.5))
    got = decision(fast_repr.summarise(report))
    assert got["complete"] is False
    assert got["lazy rule met on this interpreter"] is False
    assert got["lazy rule violated on the surviving pairs"] is False
    assert got["min E/L on PT-hold"] == pytest.approx(1.5)


def test_a_missing_planned_sample_makes_the_deck_incomplete():
    report = synthetic()
    report["environment"]["planned"] = {
        "deck300|PT-hold|E": 3,
        "deck300|PT-hold|L": 2,
        "deck300|PT-hold|O": 2,
    }
    got = decision(fast_repr.summarise(report))
    assert got["complete"] is False
    assert got["lazy rule met on this interpreter"] is False
    report["environment"]["planned"]["deck300|PT-hold|E"] = 2
    assert decision(fast_repr.summarise(report))["complete"] is True


def test_a_rejection_on_the_surviving_pairs_stands_when_the_deck_is_incomplete():
    report = synthetic(e_over_l=(1.05, 1.5, 1.5))
    for s in report["samples"]:
        if s["workload"] == "PT-hold" and s["variant"] == "O" and s["pair"] == 2:
            s["status"] = "timeout"
    got = decision(fast_repr.summarise(report))
    assert got["complete"] is False
    assert got["lazy rule violated on the surviving pairs"] is True


def summary_of(report: dict, python: str) -> dict:
    report["environment"].update(candidate_python=python, oracle_python=python)
    return fast_repr.summarise(report)


def test_the_recommendation_needs_every_pair_on_both_interpreters():
    both = [
        summary_of(synthetic(), "3.13.18"),
        summary_of(synthetic(), "3.9.25"),
    ]
    assert fast_repr.recommend(both)["lazy"] == "recommended"
    one = fast_repr.recommend(both[:1])
    assert one["lazy"] == "undetermined" and "interpreter" in " ".join(one["reasons"])
    cut = [summary_of(synthetic(), "3.13.18"), summary_of(lazy_failed_once(), "3.9.25")]
    got = fast_repr.recommend(cut)
    assert got["lazy"] == "undetermined"
    slow = [
        summary_of(synthetic(), "3.13.18"),
        summary_of(synthetic(e_over_l=(1.05, 1.5)), "3.9.25"),
    ]
    assert fast_repr.recommend(slow)["lazy"] == "rejected"


def test_pooling_files_of_two_interpreters_is_refused(tmp_path):
    files = []
    for number, python in enumerate(("3.13.18", "3.9.25")):
        report = synthetic()
        report["environment"].update(candidate_python=python, oracle_python=python)
        path = tmp_path / f"{number}.json"
        path.write_text(json.dumps(report))
        files.append(str(path))
    with pytest.raises(ValueError, match="3.9.25"):
        fast_repr.pool(files)


def dicts(tree) -> int:
    return sum(1 for _ in support.walk(tree))


def finished(workload, variant, deck="deck10") -> dict:
    python = support.oracle_python() if variant == "O" else sys.executable
    record = fast_repr.sample(python, python, (deck, workload, 0, variant))
    assert record["status"] == "ok", record
    return record["result"]


@pytest.mark.parametrize("variant", ["E", "L", "O"])
def test_every_variant_walks_the_nodes_an_independent_count_finds(variant):
    tree = to_tree(fast.parse(DECK10))
    whole = dicts(tree)
    middle = dicts(tree["slides"][len(tree["slides"]) // 2])
    assert whole > 1000 and middle > 20
    assert finished("PT-hold", variant)["nodes"] == whole
    assert finished("PT-stream", variant)["nodes"] == whole
    assert finished("P1", variant)["nodes"] == middle


ORACLE_DRIVER = """
import json, sys, weakref
sys.path[:0] = [{repo!r}, {repo!r} + "/tests/fast"]
import oracle_tree
from bench import fast_repr

{patch}
print(json.dumps(fast_repr.child_oracle({workload!r}, {deck!r})))
print(json.dumps(seen))
"""


def oracle_run(workload: str, patch: str) -> tuple[dict, dict]:
    code = ORACLE_DRIVER.format(
        repo=str(support.REPO), patch=patch, workload=workload, deck=str(DECK10)
    )
    done = subprocess.run(
        [support.oracle_python(), "-I", "-c", code],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    result, seen = done.stdout.strip().splitlines()[-2:]
    return json.loads(result), json.loads(seen)


def test_oracle_p1_opens_and_walks_the_middle_slide_and_nothing_else():
    patch = """
seen = {"header": 0}
def spy(real):
    def wrapped(*a, **k):
        seen["header"] += 1
        return real(*a, **k)
    return wrapped
oracle_tree.package_tree = spy(oracle_tree.package_tree)
oracle_tree.core_tree = spy(oracle_tree.core_tree)
"""
    result, seen = oracle_run("P1", patch)
    assert seen["header"] == 0
    tree = to_tree(fast.parse(DECK10))
    assert result["nodes"] == dicts(tree["slides"][len(tree["slides"]) // 2])


def test_oracle_stream_drops_its_header_tree_before_the_first_slide():
    patch = """
class Tracked(list):
    pass
seen = {"header_alive_at_slide": []}
held = []
real_package = oracle_tree.package_tree
def package(prs):
    parts, relationships = real_package(prs)
    parts = Tracked(parts)
    held.append(weakref.ref(parts))
    return parts, relationships
oracle_tree.package_tree = package
real_slide = oracle_tree.Walker.slide_tree
def slide_tree(self, index, slide):
    seen["header_alive_at_slide"].append(held[0]() is not None)
    return real_slide(self, index, slide)
oracle_tree.Walker.slide_tree = slide_tree
"""
    result, seen = oracle_run("PT-stream", patch)
    assert len(seen["header_alive_at_slide"]) == 10
    assert seen["header_alive_at_slide"] == [False] * 10
    assert result["nodes"] == dicts(to_tree(fast.parse(DECK10)))


def test_oracle_hold_keeps_its_header_tree_to_the_end():
    patch = """
class Tracked(list):
    pass
seen = {"header_alive_at_slide": []}
held = []
real_package = oracle_tree.package_tree
def package(prs):
    parts, relationships = real_package(prs)
    parts = Tracked(parts)
    held.append(weakref.ref(parts))
    return parts, relationships
oracle_tree.package_tree = package
real_slide = oracle_tree.Walker.slide_tree
def slide_tree(self, index, slide):
    seen["header_alive_at_slide"].append(held[0]() is not None)
    return real_slide(self, index, slide)
oracle_tree.Walker.slide_tree = slide_tree
"""
    _, seen = oracle_run("PT-hold", patch)
    assert seen["header_alive_at_slide"] == [True] * 10


def live_objects(make) -> int:
    """Tracked objects `make()` leaves alive, counted in this process after a collection."""
    import gc

    gc.collect()
    before = len(gc.get_objects())
    keep = make()
    gc.collect()
    count = len(gc.get_objects()) - before
    del keep
    return count


@pytest.mark.parametrize("variant", ["E", "L"])
def test_retaining_one_shape_pins_a_few_objects_not_the_setup(variant):
    got = finished("RET", variant)
    retained = got["objects_after"] - got["objects_start"]
    assert 0 <= retained < 50, retained


def test_the_gc_sample_counts_the_representation_whose_footprint_it_reads():
    from rusty_pptx import _native

    eager = live_objects(lambda: fast.parse(DECK10))

    def lazy_slides():
        handle = _native._fast_open(DECK10)
        return handle, [handle.slide(i) for i in range(len(handle))]

    lazy = live_objects(lazy_slides)
    assert eager > 500 and lazy > 500
    for variant, expected in (("E", eager), ("L", lazy)):
        got = finished("GC", variant)["objects_rep"]
        assert abs(got - expected) <= 0.05 * expected + 10, (variant, got, expected)


def test_bytes_per_object_is_the_footprint_a_drop_gives_back_over_the_objects_dropped():
    samples = [
        sample(
            "GC",
            "E",
            pair,
            objects_rep=1000,
            footprint_start=10_000_000,
            footprint_rep=11_000_000,
            footprint_mid=11_000_000,
            footprint_after=10_700_000,
            gc_ns=10,
        )
        for pair in range(2)
    ]
    cost = fast_repr.summarise({"environment": {}, "samples": samples})["decks"][
        "deck300"
    ]["gc_and_objects"]["E"]
    assert cost["bytes_per_object"] == pytest.approx(300.0)
    assert cost["footprint_alive_over_start"] == 1_000_000
    assert cost["released_by_drop"] == 300_000


def with_gc_sample(gc_wall: int, hold_wall: int, gc_ns: int = 30) -> dict:
    report = synthetic(e_over_l=(1.2, 1.2))
    for s in report["samples"]:
        if s["workload"] == "GC" and s["variant"] == "E":
            s["result"].update(gc_ns=gc_ns, wall_ns=gc_wall)
        if s["workload"] == "PT-hold" and s["variant"] == "E":
            s["result"]["wall_ns"] = hold_wall
    return report


def test_the_gc_trigger_divides_by_the_pt_hold_wall_not_the_gc_samples_own():
    long_gc_sample = decision(fast_repr.summarise(with_gc_sample(1000, 100)))
    assert long_gc_sample["trigger gc over 20% of PT-hold"] is True
    long_hold = decision(fast_repr.summarise(with_gc_sample(100, 1000)))
    assert long_hold["trigger gc over 20% of PT-hold"] is False
    share = fast_repr.summarise(with_gc_sample(1000, 100))["decks"]["deck300"]
    assert share["gc_and_objects"]["E"]["gc_share_of_pt_hold"] == pytest.approx(0.3)
