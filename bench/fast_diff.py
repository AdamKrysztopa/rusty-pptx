"""FAST diff diagnostic, not evidence (official numbers wait for the release-wheel measurement).

    uv run python -m bench.fast_diff [--pairs 10] [--out report.json]

`rusty_pptx.fast.diff` against the same comparison written with python-pptx 1.0.2
(`bench/fast_diff_oracle.py`, run in `.venv-oracle`), on `bench/fixtures/deck300.pptx` and a
compat-edited copy. The copy is made once, outside every timed interval, by a fixed script; its
expected operation counts are recorded with both hashes. Before any timing is accepted, both sides
must produce the same normalised report, with the counts the script implies. Each sample is a fresh
`python -I` process; the pairs alternate AB and BA. Deck text stays in the scratch directory; the
output holds counts, digests, hashes and timings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

DECK300 = REPO / "bench" / "fixtures" / "deck300.pptx"
ORACLE_PY = REPO / ".venv-oracle" / "bin" / "python"
ORACLE_CHILD = REPO / "bench" / "fast_diff_oracle.py"
TIMEOUT = 600
TARGET_SPEEDUP = 20.0
TARGET_RSS = 1.0


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def geomean(values: list[float]) -> float:
    return math.exp(statistics.fmean(math.log(v) for v in values))


def kind(shape) -> str:
    return shape.shape_type.name if shape.shape_type is not None else "UNKNOWN"


def walk(shapes):
    """Every shape of a tree, depth first."""
    for shape in shapes:
        yield shape
        if kind(shape) == "GROUP":
            yield from walk(shape.shapes)


def has_body(shape) -> bool:
    element = shape._element
    return element.tag.endswith("}sp") and element.txBody is not None


RECIPES = (
    "shape moved",
    "shape renamed",
    "shape removed",
    "single-run edit",
    "cross-run edit",
    "cell edit",
)


def make_edited(source: Path, target: Path) -> tuple[dict, dict]:
    """The edited copy of `source`, the operation counts the script implies and, per recipe, the
    ids of the slides it edited. Slides are picked by index residue so no two kinds of edit land on
    the same slide."""
    from rusty_pptx import Presentation

    prs = Presentation(str(source))
    slides = list(prs.slides)
    recipes: dict[str, list[int]] = {name: [] for name in RECIPES}
    expect = {
        "slides added": 2,
        "slides removed": 0,
        "slides moved": 2,
        "shapes removed": 0,
        "field left": 0,
        "field name": 0,
        "frame text": 0,
        "cell text": 0,
        "cross-run edits": 0,
    }
    for index, slide in enumerate(slides):
        residue = index % 10
        flat = list(walk(slide.shapes))
        if residue == 1:
            box = next(
                (s for s in flat if kind(s) == "TEXT_BOX" and s.left is not None), None
            )
            if box is not None:
                box.left = box.left + 12345
                expect["field left"] += 1
                recipes["shape moved"].append(slide.slide_id)
        elif residue == 2:
            named = next((s for s in flat if kind(s) == "AUTO_SHAPE"), None)
            if named is not None:
                named.name = f"{named.name} renamed"
                expect["field name"] += 1
                recipes["shape renamed"].append(slide.slide_id)
        elif residue == 4:
            framed = next(
                (
                    s
                    for s in slide.shapes
                    if has_body(s)
                    and s.text_frame.paragraphs
                    and s.text_frame.paragraphs[0].runs
                ),
                None,
            )
            if framed is not None:
                run = framed.text_frame.paragraphs[0].runs[0]
                run.text = run.text + "!"
                expect["frame text"] += 1
                recipes["single-run edit"].append(slide.slide_id)
        elif residue == 5:
            for shape in slide.shapes:
                if not has_body(shape) or not shape.text_frame.paragraphs:
                    continue
                runs = shape.text_frame.paragraphs[0].runs
                if len(runs) >= 2 and runs[0].text and runs[1].text:
                    runs[0].text = runs[0].text[:-1] + "XY"
                    runs[1].text = "Z" + runs[1].text[1:]
                    expect["frame text"] += 1
                    expect["cross-run edits"] += 1
                    recipes["cross-run edit"].append(slide.slide_id)
                    break
        elif residue == 6:
            for shape in slide.shapes:
                if kind(shape) == "TABLE":
                    shape.table.cell(0, 0).text = f"edited {index}"
                    expect["cell text"] += 1
                    recipes["cell edit"].append(slide.slide_id)
                    break
        elif residue == 3:
            victim = next((s for s in slide.shapes if kind(s) == "AUTO_SHAPE"), None)
            if victim is not None:
                victim._element.getparent().remove(victim._element)
                expect["shapes removed"] += 1
                recipes["shape removed"].append(slide.slide_id)
    blank = prs.slide_layouts[6]
    for _ in range(2):
        prs.slides.add_slide(blank)
    ids = prs.slides._sldIdLst
    entries = list(ids)
    for at in (7, 17):
        prs.part.drop_rel(entries[at].rId)
        ids.remove(entries[at])
        expect["slides removed"] += 1
    entries = list(ids)
    for at, to in ((28, 250), (58, 10)):
        entry = entries[at]
        ids.remove(entry)
        ids.insert(to, entry)
    prs.save(str(target))
    return expect, recipes


def child(argv: list, timeout: float = TIMEOUT) -> dict:
    from tests import child_watch

    verdict = child_watch.run(argv, timeout)
    if verdict.kind != "ok":
        raise RuntimeError(f"{argv[-3:]}: {verdict.kind} {verdict.stderr[-1500:]}")
    return json.loads(verdict.stdout)


def candidate_argv(a: Path, b: Path, mode: str, out: Path | None = None) -> list:
    argv = [
        sys.executable,
        "-I",
        str(Path(__file__).resolve()),
        "--child",
        mode,
        str(a),
        str(b),
    ]
    return argv + ([str(out)] if out else [])


def oracle_argv(a: Path, b: Path, mode: str, out: Path | None = None) -> list:
    argv = [str(ORACLE_PY), "-I", str(ORACLE_CHILD), mode, str(a), str(b)]
    return argv + ([str(out)] if out else [])


def candidate_report(diff) -> dict:
    """The normalised report of a `DeckDiff`: the one walk both sides time."""

    def addr(a):
        return None if a is None else [a[0], a[1], list(a[2])]

    changes = []
    for key, change in diff.shape_changes:
        texts = [
            [
                None if t.cell is None else list(t.cell),
                t.before_present,
                t.after_present,
                t.coarse,
                [
                    [
                        s.before_start,
                        s.before_end,
                        s.after_start,
                        s.after_end,
                        s.before_text,
                        s.after_text,
                    ]
                    for s in t.spans
                ],
            ]
            for t in change.text_changes
        ]
        changes.append(
            [
                addr(key[0]),
                addr(key[1]),
                change.kind,
                change.before_shape_id,
                change.after_shape_id,
                change.before_name,
                change.after_name,
                [list(f) for f in change.fields],
                texts,
            ]
        )
    return {
        "added": [[s.index, s.slide_id] for s in diff.added_slides],
        "removed": [[s.index, s.slide_id] for s in diff.removed_slides],
        "moved": [
            [m.before.index, m.before.slide_id, m.after.index, m.after.slide_id]
            for m in diff.moved_slides
        ],
        "changes": changes,
    }


def run_candidate_child(mode: str, a: str, b: str, out: str | None) -> dict:
    from rusty_pptx import fast

    from bench.fast_diff_report import counts, digest
    from bench.run import peak_rss_bytes

    started = time.perf_counter_ns()
    report = candidate_report(fast.diff(a, b))
    elapsed = time.perf_counter_ns() - started
    if mode == "report":
        Path(out).write_text(json.dumps(report, sort_keys=True))
    return {
        "wall_ns": elapsed,
        "rss": peak_rss_bytes(),
        "digest": digest(report),
        "counts": counts(report),
    }


def environment() -> dict:
    import rusty_pptx._native as native

    native_file = Path(native.__file__)
    return {
        "python": platform.python_version(),
        "oracle_python": child(
            [
                str(ORACLE_PY),
                "-I",
                "-c",
                "import platform, pptx; print(__import__('json').dumps([platform.python_version(), pptx.__version__]))",
            ]
        ),
        "machine": platform.machine(),
        "system": platform.platform(),
        "cpus": os.cpu_count(),
        "load_1m": os.getloadavg()[0],
        "native_sha256": sha256(native_file),
        "native_file": native_file.name,
    }


def check_reads(check: dict) -> dict:
    """What reading the decks did to their packages. Nothing may change except the slide part
    renames python-pptx performs on `.slides`: slide `n` ends up at `/ppt/slides/slide<n>.xml`, so
    the renames are predicted from the stored part names and must match exactly."""
    reads = {}
    for side, found in check.items():
        predicted = sorted(
            [name, f"/ppt/slides/slide{at}.xml"]
            for at, name in enumerate(found["stored"], 1)
            if name != f"/ppt/slides/slide{at}.xml"
        )
        reads[side] = {
            "parts_changed": found["changed"],
            "slide_parts_renamed": len(predicted),
            "unexpected_renames": [r for r in found["renamed"] if r not in predicted],
            "missing_renames": [r for r in predicted if r not in found["renamed"]],
        }
    if any(
        r["parts_changed"] or r["unexpected_renames"] or r["missing_renames"]
        for r in reads.values()
    ):
        raise RuntimeError(f"reading a deck changed its package: {reads}")
    return reads


def recipe_witnesses(report: dict, recipes: dict) -> dict:
    """Per recipe, the changes the report holds on the slides that recipe edited. Every recipe must
    have edited something and the report must show exactly one matching change per edited slide."""

    def on(change, ids):
        slide = (change[1] or change[0])[1]
        return slide in ids

    found = {}
    for name, ids in recipes.items():
        ids = set(ids)
        hits = 0
        for change in report["changes"]:
            if not on(change, ids):
                continue
            kind, fields, texts = change[2], change[7], change[8]
            if name == "shape moved":
                hits += kind == "modified" and any(f[0] == "left" for f in fields)
            elif name == "shape renamed":
                hits += kind == "modified" and any(f[0] == "name" for f in fields)
            elif name == "shape removed":
                hits += kind == "removed"
            elif name in ("single-run edit", "cross-run edit"):
                hits += any(t[0] is None for t in texts)
            else:
                hits += any(t[0] is not None for t in texts)
        found[name] = {"edited": len(ids), "observed": hits}
    wrong = {
        name: w
        for name, w in found.items()
        if w["edited"] == 0 or w["observed"] != w["edited"]
    }
    if wrong:
        raise RuntimeError(f"recipes not witnessed (edited, observed): {wrong}")
    return found


def verify(a: Path, b: Path, expect: dict, recipes: dict, scratch: Path) -> dict:
    """Both sides report the same thing, and what the script implies."""
    mine, theirs = scratch / "candidate.json", scratch / "oracle.json"
    ours = child(candidate_argv(a, b, "report", mine))
    other = child(oracle_argv(a, b, "report", theirs))
    if ours["digest"] != other["digest"]:
        raise RuntimeError(f"reports differ; see {mine} and {theirs}")
    counts = ours["counts"]
    exact = {
        "slides added": expect["slides added"],
        "slides removed": expect["slides removed"],
        "slides moved": expect["slides moved"],
        "shapes removed": expect["shapes removed"],
        "field left": expect["field left"],
        "field name": expect["field name"],
        "frame text": expect["frame text"],
        "cell text": expect["cell text"],
    }
    wrong = {
        k: (counts.get(k, 0), v) for k, v in exact.items() if counts.get(k, 0) != v
    }
    if wrong:
        raise RuntimeError(
            f"counts differ from the script (observed, expected): {wrong}"
        )
    empty = [k for k, v in exact.items() if v == 0 or not counts.get(k)]
    if empty:
        raise RuntimeError(f"a class of change is missing: {empty}")
    witnesses = recipe_witnesses(json.loads(mine.read_text()), recipes)
    reads = check_reads(child(oracle_argv(a, b, "check")))
    return {
        "digest": ours["digest"],
        "counts": counts,
        "recipes": witnesses,
        "oracle_reads": reads,
    }


def measure(a: Path, b: Path, pairs: int, verified_digest: str) -> dict:
    """Timings keyed by round. A ratio comes only from a round both sides finished, and a run is
    accepted only when every round finished and every timed digest is the verified one."""
    rounds: list[dict] = []
    failures = []
    for pair in range(pairs):
        order = ["candidate", "oracle"]
        if pair % 2:
            order.reverse()
        done = {}
        for side in order:
            argv = (candidate_argv if side == "candidate" else oracle_argv)(
                a, b, "time"
            )
            try:
                done[side] = child(argv)
            except RuntimeError as error:
                failures.append({"pair": pair, "side": side, "error": str(error)[:400]})
        rounds.append(done)
    complete = [r for r in rounds if len(r) == 2]
    mismatches = [
        {"round": at, "side": side}
        for at, r in enumerate(rounds)
        for side, s in r.items()
        if s["digest"] != verified_digest
    ]
    speedups = [r["oracle"]["wall_ns"] / r["candidate"]["wall_ns"] for r in complete]
    rss = [r["candidate"]["rss"] / r["oracle"]["rss"] for r in complete]
    accepted = len(complete) == pairs and not mismatches

    def column(side, field, scale, places):
        return [
            round(r[side][field] / scale, places) if side in r else None for r in rounds
        ]

    return {
        "pairs_requested": pairs,
        "pairs_complete": len(complete),
        "failed_samples": failures,
        "digest_mismatches": mismatches,
        "accepted": accepted,
        "wall_ms": {
            side: column(side, "wall_ns", 1e6, 3) for side in ("candidate", "oracle")
        },
        "peak_rss_mb": {
            side: column(side, "rss", 1e6, 1) for side in ("candidate", "oracle")
        },
        "speedup_geomean": geomean(speedups) if speedups else None,
        "speedup_min_paired": min(speedups) if speedups else None,
        "rss_ratio_geomean": geomean(rss) if rss else None,
        "rss_ratio_max_paired": max(rss) if rss else None,
        "meets_speedup_target": accepted and min(speedups) >= TARGET_SPEEDUP,
        "meets_rss_target": accepted and max(rss) <= TARGET_RSS,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", type=int, default=10)
    parser.add_argument("--out")
    parser.add_argument("--child", nargs="*")
    args = parser.parse_args()
    if args.child:
        mode, a, b, *rest = args.child
        json.dump(
            run_candidate_child(mode, a, b, rest[0] if rest else None), sys.stdout
        )
        return
    from tests import child_watch

    child_watch.require_measure()
    scratch = Path(tempfile.mkdtemp(prefix="fast-diff-"))
    try:
        edited = scratch / "deck300-edited.pptx"
        expect, recipes = make_edited(DECK300, edited)
        verified = verify(DECK300, edited, expect, recipes, scratch)
        report = {
            "environment": environment(),
            "a": {"path": str(DECK300.relative_to(REPO)), "sha256": sha256(DECK300)},
            "b": {"path": "deck300-edited (scratch)", "sha256": sha256(edited)},
            "script_counts": expect,
            "verified": verified,
            "measurement": measure(DECK300, edited, args.pairs, verified["digest"]),
        }
        report["environment"]["load_1m_after"] = os.getloadavg()[0]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    text = json.dumps(report, indent=1)
    if args.out:
        Path(args.out).write_text(text)
    m = report["measurement"]
    print(
        f"pairs {m['pairs_complete']}/{m['pairs_requested']}",
        f"speedup geomean {m['speedup_geomean']} min {m['speedup_min_paired']}",
        f"rss ratio geomean {m['rss_ratio_geomean']} max {m['rss_ratio_max_paired']}",
        f"targets: speedup {m['meets_speedup_target']} rss {m['meets_rss_target']}",
        f"accepted {m['accepted']}",
    )
    if not m["accepted"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
