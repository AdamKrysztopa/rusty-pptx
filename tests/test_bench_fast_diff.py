"""The FAST diff benchmark's own checks: what it reads, what it accepts and what it refuses."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench import fast_diff
from tests import child_watch
from tests.fast import support

REPO = Path(__file__).resolve().parent.parent
ORACLE_WALK = """
import json, sys
sys.path.insert(0, {repo!r})
import pptx.slide
from bench import fast_diff_oracle
from pptx import Presentation

def forbidden(self):
    raise AssertionError("slide.slide_id searches the slide list")

pptx.slide.Slide.slide_id = property(forbidden)
prs = Presentation({deck!r})
stored = [int(entry.id) for entry in prs.part._element.sldIdLst]
read = [slide["id"] for slide in fast_diff_oracle.read_slides(prs)]
json.dump([stored, read], sys.stdout)
"""


def test_oracle_walk_takes_slide_ids_from_the_stored_list():
    code = ORACLE_WALK.format(repo=str(REPO), deck=str(support.DECK300))
    verdict = child_watch.run([support.oracle_python(), "-I", "-c", code], 300)
    assert verdict.kind == "ok", verdict.stderr[-1500:]
    stored, read = json.loads(verdict.stdout)
    assert stored and read == stored


def sample(wall_ns, rss=100, digest="D"):
    return {"wall_ns": wall_ns, "rss": rss, "digest": digest, "counts": {}}


def scripted_child(monkeypatch, plan):
    """`plan` maps (round, side) to a sample or None for a failed child."""
    seen = {"candidate": 0, "oracle": 0}

    def fake(argv, timeout=0):
        side = "candidate" if argv[0] == sys.executable else "oracle"
        at = seen[side]
        seen[side] += 1
        got = plan(at, side)
        if got is None:
            raise RuntimeError("child failed")
        return got

    monkeypatch.setattr(fast_diff, "child", fake)


def run_measure(pairs=4):
    return fast_diff.measure(Path("a.pptx"), Path("b.pptx"), pairs, "D")


def test_measure_pairs_only_the_rounds_both_sides_finished(monkeypatch):
    def plan(at, side):
        if (at, side) in {(0, "candidate"), (1, "oracle")}:
            return None
        return sample(1_000_000 if side == "candidate" else 40_000_000)

    scripted_child(monkeypatch, plan)
    result = run_measure()
    assert result["pairs_complete"] == 2
    assert len(result["failed_samples"]) == 2
    assert result["accepted"] is False
    assert result["meets_speedup_target"] is False
    assert result["meets_rss_target"] is False


def test_measure_keeps_every_timing_with_its_round(monkeypatch):
    def plan(at, side):
        if (at, side) == (1, "oracle"):
            return None
        return sample(1_000_000 if side == "candidate" else 40_000_000 + at)

    scripted_child(monkeypatch, plan)
    result = run_measure()
    assert result["wall_ms"]["candidate"] == [1.0, 1.0, 1.0, 1.0]
    assert result["wall_ms"]["oracle"] == [40.0, None, 40.0, 40.0]


def test_measure_refuses_a_timed_digest_that_is_not_the_verified_one(monkeypatch):
    def plan(at, side):
        wrong = (at, side) == (2, "oracle")
        return sample(
            1_000_000 if side == "candidate" else 40_000_000,
            digest="OTHER" if wrong else "D",
        )

    scripted_child(monkeypatch, plan)
    result = run_measure()
    assert result["digest_mismatches"] == [{"round": 2, "side": "oracle"}]
    assert result["accepted"] is False
    assert result["meets_speedup_target"] is False


def test_measure_accepts_a_clean_run(monkeypatch):
    scripted_child(
        monkeypatch,
        lambda at, side: sample(1_000_000 if side == "candidate" else 40_000_000),
    )
    result = run_measure()
    assert result["accepted"] is True
    assert result["pairs_complete"] == 4
    assert result["meets_speedup_target"] is True
    assert result["meets_rss_target"] is True


def reads(stored, renamed, changed=()):
    side = {"changed": list(changed), "stored": stored, "renamed": renamed}
    return {"a": side, "b": dict(side)}


def test_check_reads_accepts_exactly_the_canonical_slide_renames():
    stored = [
        "/ppt/slides/slide1.xml",
        "/ppt/slides/slide7.xml",
        "/ppt/slides/slide3.xml",
    ]
    renamed = [["/ppt/slides/slide7.xml", "/ppt/slides/slide2.xml"]]
    found = fast_diff.check_reads(reads(stored, renamed))
    assert found["a"]["slide_parts_renamed"] == 1


def test_check_reads_refuses_a_rename_that_is_not_a_slide_rename():
    stored = ["/ppt/slides/slide1.xml", "/ppt/slides/slide7.xml"]
    planted = [
        ["/ppt/media/image1.png", "/ppt/media/image9.png"],
        ["/ppt/slides/slide7.xml", "/ppt/slides/slide2.xml"],
    ]
    with pytest.raises(RuntimeError, match="image9"):
        fast_diff.check_reads(reads(stored, planted))


def test_check_reads_refuses_a_slide_renamed_to_the_wrong_name():
    stored = ["/ppt/slides/slide1.xml", "/ppt/slides/slide7.xml"]
    wrong = [["/ppt/slides/slide7.xml", "/ppt/slides/slide9.xml"]]
    with pytest.raises(RuntimeError, match="slide9"):
        fast_diff.check_reads(reads(stored, wrong))


def test_check_reads_refuses_a_slide_rename_that_did_not_happen():
    stored = ["/ppt/slides/slide1.xml", "/ppt/slides/slide7.xml"]
    with pytest.raises(RuntimeError, match="missing_renames"):
        fast_diff.check_reads(reads(stored, []))


def test_check_reads_refuses_a_changed_part():
    stored = ["/ppt/slides/slide1.xml"]
    with pytest.raises(RuntimeError, match="bytes /ppt/slides/slide1.xml"):
        fast_diff.check_reads(reads(stored, [], ["bytes /ppt/slides/slide1.xml"]))


def change(slide_id, kind, fields=(), texts=()):
    where = [0, slide_id, [0]]
    return [
        where if kind != "added" else None,
        where if kind != "removed" else None,
        kind,
        1,
        1,
        "n",
        "n",
        [list(f) for f in fields],
        [list(t) for t in texts],
    ]


EDITS = {
    "shape moved": [1],
    "shape renamed": [2],
    "shape removed": [3],
    "single-run edit": [4],
    "cross-run edit": [5],
    "cell edit": [6],
}


def full_report():
    return {
        "added": [],
        "removed": [],
        "moved": [],
        "changes": [
            change(1, "modified", [("left", 1, 2)]),
            change(2, "modified", [("name", "a", "b")]),
            change(3, "removed"),
            change(4, "modified", texts=[(None, True, True, False, [])]),
            change(5, "modified", texts=[(None, True, True, False, [])]),
            change(6, "modified", texts=[([0, 0], True, True, False, [])]),
        ],
    }


def test_recipe_witnesses_accepts_one_change_per_edited_slide():
    found = fast_diff.recipe_witnesses(full_report(), EDITS)
    assert {name: w["observed"] for name, w in found.items()} == dict.fromkeys(EDITS, 1)


def test_recipe_witnesses_refuses_a_recipe_with_no_observed_change():
    report = full_report()
    report["changes"] = [c for c in report["changes"] if (c[1] or c[0])[1] != 5]
    with pytest.raises(RuntimeError, match="cross-run edit"):
        fast_diff.recipe_witnesses(report, EDITS)


def test_recipe_witnesses_refuses_a_recipe_that_edited_nothing():
    edits = {**EDITS, "cross-run edit": []}
    with pytest.raises(RuntimeError, match="cross-run edit"):
        fast_diff.recipe_witnesses(full_report(), edits)


def test_recipe_witnesses_does_not_count_a_paragraph_edit_as_a_cell_edit():
    report = full_report()
    report["changes"][5] = change(6, "modified", texts=[(None, True, True, False, [])])
    with pytest.raises(RuntimeError, match="cell edit"):
        fast_diff.recipe_witnesses(report, EDITS)


def test_an_empty_report_is_witnessed_by_nothing():
    empty = {"added": [], "removed": [], "moved": [], "changes": []}
    with pytest.raises(RuntimeError, match="not witnessed"):
        fast_diff.recipe_witnesses(empty, EDITS)
