"""FP9 diagnostic: open, replace text, save, with `fast.replace_text` and with python-pptx.

    uv run python -m bench.fast_edit [--decks deck300] [--pairs 10] [--out receipt.json]
        [--scratch DIR] [--dry-run]

Variants: F is `_native._fast_replace_text_timed(src, dst, mapping)`; O is python-pptx 1.0.2
(`Presentation(src)`, the guarded API walk of `tests.fast.edit_reference` and `save(dst)`). Each
sample is one fresh `-I` child under `tests.child_watch`, with a fresh output path, in the order
`bench.receipts.block_orders` gives. Outputs are checked outside the child: the replacement text
is in the slide and notes parts as often as the edit says, both sides' outputs hold the same text,
and the edit changed a proper subset of the members. A diagnostic, not evidence: the official
numbers wait for the T31 quiet window.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ORACLE_PY = REPO / ".venv-oracle" / "bin" / "python"
CHILD_TIMEOUT = 600
HIGH_LOAD = 2.0
TARGET_SPEEDUP = 10.0
TARGET_RSS_RATIO = 1.0
WORKLOADS = {
    "deck300": (
        REPO / "bench" / "fixtures" / "deck300.pptx",
        {"café budget": "café forecast"},
    ),
    "deck10": (
        REPO / "bench" / "fixtures" / "deck10.pptx",
        {"budget": "forecast"},
    ),
}
EDITED = re.compile(r"ppt/(slides/slide|notesSlides/notesSlide)\d+\.xml")
RUN_TEXT = re.compile(rb"<a:t>([^<]*)</a:t>")
PARAGRAPH = re.compile(rb"<a:p>.*?</a:p>", re.DOTALL)
RUN = re.compile(rb"<a:r>.*?</a:r>", re.DOTALL)


def child(variant: str, src: str, dst: str, mapping_json: str) -> dict:
    sys.path.insert(0, str(REPO))
    from bench.run import peak_rss_bytes

    mapping = json.loads(mapping_json)
    clock = time.perf_counter_ns
    if variant == "F":
        from rusty_pptx import _native
    else:
        import pptx

        from tests.fast.edit_reference import replace_text
    started = clock()
    if variant == "F":
        report, (open_ns, replace_ns, save_ns) = _native._fast_replace_text_timed(
            src, dst, mapping
        )
        replacements = report.replacements
        per_slide = sum(report.per_slide_counts)
        addresses = len(report.addresses_touched)
    else:
        t0 = clock()
        prs = pptx.Presentation(src)
        t1 = clock()
        result = replace_text(prs, mapping)
        t2 = clock()
        prs.save(dst)
        t3 = clock()
        open_ns, replace_ns, save_ns = t1 - t0, t2 - t1, t3 - t2
        replacements = result["replacements"]
        per_slide = sum(result["per_slide_counts"])
        addresses = len(result["addresses"])
    wall = clock() - started
    return {
        "wall_ns": wall,
        "open_ns": open_ns,
        "replace_ns": replace_ns,
        "save_ns": save_ns,
        "rss": peak_rss_bytes(),
        "replacements": replacements,
        "per_slide_total": per_slide,
        "addresses": addresses,
    }


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def edited_members(z: zipfile.ZipFile) -> list[str]:
    return sorted(n for n in z.namelist() if EDITED.fullmatch(n))


def text_digest(path: Path) -> str:
    """The run texts of every slide and notes part, in member order."""
    digest = hashlib.sha256()
    with zipfile.ZipFile(path) as z:
        for name in edited_members(z):
            digest.update(name.encode())
            for text in RUN_TEXT.findall(z.read(name)):
                digest.update(text)
                digest.update(b"\0")
    return digest.hexdigest()


def occurrences(path: Path, needle: str) -> int:
    wanted = needle.encode("utf-8")
    with zipfile.ZipFile(path) as z:
        return sum(
            text.count(wanted)
            for name in edited_members(z)
            for text in RUN_TEXT.findall(z.read(name))
        )


def check_output(src: Path, dst: Path, record: dict, replacement: str) -> dict:
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst) as b:
        before = {i.filename: a.read(i) for i in a.infolist()}
        after = {i.filename: b.read(i) for i in b.infolist()}
        scope = set(edited_members(a))
    changed = sorted(
        k for k in set(before) | set(after) if before.get(k) != after.get(k)
    )
    return {
        "replacement_occurrences": occurrences(dst, replacement),
        "occurrences_match_count": occurrences(dst, replacement)
        - occurrences(src, replacement)
        == record["replacements"],
        "text_digest": text_digest(dst),
        "changed_names": changed,
        "changed_members": len(changed),
        "slide_and_notes_members": len(scope),
        "changed_in_scope": all(c in scope for c in changed),
        "proper_subset": 0 < len(changed) < len(scope),
        "output_bytes": dst.stat().st_size,
    }


def segments(paragraph: bytes) -> list[bytes]:
    """The texts of a paragraph's stretches of consecutive runs; a break, a field or any other
    element between two runs ends a stretch."""
    out, current, end = [], [], None
    for run in RUN.finditer(paragraph):
        if end is not None and b"<a:" in paragraph[end : run.start()]:
            out.append(b"".join(current))
            current = []
        current.extend(RUN_TEXT.findall(run.group()))
        end = run.end()
    out.append(b"".join(current))
    return out


def expected_work(src: Path, mapping: dict) -> dict:
    """What the edit must do to `src`, found by scanning the stored text of each stretch of runs
    and nothing else: the key's occurrences in the slide and notes parts, the paragraphs that
    hold one and the members that change. A key in a field's text, or in a notes part outside
    the body, fails the preflight rather than passing on both sides' agreement."""
    assert len(mapping) == 1, "one key"
    (key,) = (k.encode("utf-8") for k in mapping)
    assert key and not re.search(rb"[<>&]", key), mapping
    matches, paragraphs, members = 0, 0, []
    with zipfile.ZipFile(src) as z:
        for name in edited_members(z):
            found = 0
            for paragraph in PARAGRAPH.findall(z.read(name)):
                here = sum(text.count(key) for text in segments(paragraph))
                found += here
                paragraphs += here > 0
            if found:
                members.append(name)
                matches += found
    return {"matches": matches, "paragraphs": paragraphs, "members": sorted(members)}


def sample(variant: str, src: Path, mapping: dict, scratch: Path, index: int) -> dict:
    from tests import child_watch

    dst = scratch / f"out-{variant}-{index}.pptx"
    load = os.getloadavg()[0]
    python = str(ORACLE_PY) if variant == "O" else sys.executable
    verdict = child_watch.run(
        [python, "-I", str(Path(__file__).resolve()), "--child", variant]
        + [str(src), str(dst), json.dumps(mapping, ensure_ascii=False)],
        CHILD_TIMEOUT,
    )
    record = {
        "variant": variant,
        "load_before": load,
        "high_load": load >= HIGH_LOAD,
        "kind": verdict.kind,
        "seconds": verdict.seconds,
    }
    if verdict.kind != "ok":
        record["stderr"] = verdict.stderr[-1500:]
        return record
    record.update(json.loads(verdict.stdout.strip().splitlines()[-1]))
    record["check"] = check_output(src, dst, record, next(iter(mapping.values())))
    dst.unlink()
    return record


def geometric_mean(values: list[float]) -> float:
    return math.exp(sum(math.log(v) for v in values) / len(values))


def spread(values: list[float]) -> dict:
    return {"median": statistics.median(values), "min": min(values), "max": max(values)}


def did_the_work(record: dict, expected: dict) -> bool:
    """One side did exactly the work `expected_work` found: its counts, its paragraphs and
    precisely the members that hold a match changed."""
    check = record["check"]
    return (
        record["replacements"] == expected["matches"] > 0
        and record["per_slide_total"] == expected["matches"]
        and record["addresses"] == expected["paragraphs"]
        and check["changed_names"] == expected["members"]
        and check["occurrences_match_count"]
        and check["proper_subset"]
        and check["changed_in_scope"]
    )


def good(f: dict, o: dict, expected: dict) -> bool:
    if f["kind"] != "ok" or o["kind"] != "ok":
        return False
    return (
        did_the_work(f, expected)
        and did_the_work(o, expected)
        and f["check"]["text_digest"] == o["check"]["text_digest"]
    )


def summarise(pairs: list[tuple[dict, dict]], expected: dict) -> dict:
    valid = [(f, o) for f, o in pairs if good(f, o, expected)]
    if not valid:
        return {"valid_pairs": 0, "pairs": len(pairs)}
    speed = [o["wall_ns"] / f["wall_ns"] for f, o in valid]
    rss = [f["rss"] / o["rss"] for f, o in valid]
    phases = ("open_ns", "replace_ns", "save_ns")
    return {
        "pairs": len(pairs),
        "valid_pairs": len(valid),
        "speedup": {
            "geomean": geometric_mean(speed),
            "min": min(speed),
            "max": max(speed),
        },
        "rss_ratio": {"geomean": geometric_mean(rss), "max": max(rss), "min": min(rss)},
        "wall_ns": {
            "fast": spread([f["wall_ns"] for f, _ in valid]),
            "oracle": spread([o["wall_ns"] for _, o in valid]),
        },
        "phases_ns": {
            p: {
                "fast": statistics.median(f[p] for f, _ in valid),
                "oracle": statistics.median(o[p] for _, o in valid),
            }
            for p in phases
        },
        "rss_bytes": {
            "fast": statistics.median(f["rss"] for f, _ in valid),
            "oracle": statistics.median(o["rss"] for _, o in valid),
        },
        "high_load_pairs": sum(f["high_load"] or o["high_load"] for f, o in valid),
        "per_pair_speedup": speed,
        "target": {
            "speedup_min_at_least": TARGET_SPEEDUP,
            "speedup_met": min(speed) >= TARGET_SPEEDUP,
            "rss_ratio_max_at_most": TARGET_RSS_RATIO,
            "rss_met": max(rss) <= TARGET_RSS_RATIO,
        },
    }


def plan(decks: list[str], pairs: int) -> list[dict]:
    from bench import receipts

    return [
        {
            "deck": name,
            "pairs": pairs,
            "orders": receipts.block_orders(pairs, f"fp9:{name}"),
        }
        for name in decks
    ]


def versions() -> dict:
    import rusty_pptx

    found = subprocess.run(
        [
            str(ORACLE_PY),
            "-I",
            "-c",
            "import pptx,sys; print(pptx.__version__, sys.version)",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split(None, 1)
    return {
        "python": sys.version,
        "oracle_python": found[1].strip(),
        "python_pptx": found[0],
        "rusty_pptx_source_hash": rusty_pptx._native.__source_hash__,
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
    }


def preflight(src: Path, mapping: dict, scratch: Path, expected: dict) -> dict:
    """The workload is positive, `fast.replace_text` does what the scan of the deck says, and
    that is a proper subset of the slide and notes members."""
    from rusty_pptx import fast

    dst = scratch / "preflight.pptx"
    report = fast.replace_text(src, dst, mapping)
    check = check_output(
        src, dst, {"replacements": report.replacements}, next(iter(mapping.values()))
    )
    dst.unlink()
    assert expected["matches"] > 0, "the workload replaces nothing"
    assert report.replacements == expected["matches"], (report, expected)
    assert len(report.addresses_touched) == expected["paragraphs"], (report, expected)
    assert check["changed_names"] == expected["members"], (check, expected)
    assert check["proper_subset"] and check["changed_in_scope"], check
    assert check["occurrences_match_count"], check
    return {"replacements": report.replacements, **check}


def run(args: argparse.Namespace) -> int:
    rows = plan(args.decks, args.pairs)
    if args.dry_run:
        print(json.dumps({"dry_run": True, "plan": rows}, indent=2))
        return 0
    scratch = (
        Path(args.scratch) if args.scratch else Path(os.environ.get("TMPDIR", "/tmp"))
    )
    scratch = scratch / f"fp9-bench-{os.getpid()}"
    scratch.mkdir(parents=True)
    receipt = {
        "mapping": {n: WORKLOADS[n][1] for n in args.decks},
        "versions": versions(),
        "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "load_at_start": os.getloadavg(),
        "decks": {},
    }
    try:
        for row in rows:
            name = row["deck"]
            src, mapping = WORKLOADS[name]
            expected = expected_work(src, mapping)
            preflight_record = preflight(src, mapping, scratch, expected)
            pairs = []
            for index, order in enumerate(row["orders"]):
                done = {}
                for letter in order:
                    variant = "F" if letter == "A" else "O"
                    done[letter] = sample(variant, src, mapping, scratch, index)
                pairs.append((done["A"], done["B"]))
            receipt["decks"][name] = {
                "sha256": sha256(src),
                "input_bytes": src.stat().st_size,
                "expected": expected,
                "preflight": preflight_record,
                "orders": row["orders"],
                "summary": summarise(pairs, expected),
                "samples": [{"fast": f, "oracle": o} for f, o in pairs],
            }
    finally:
        for left in scratch.glob("*"):
            left.unlink()
        scratch.rmdir()
    receipt["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    receipt["load_at_end"] = os.getloadavg()
    text = json.dumps(receipt, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    failed = not receipt["decks"] or any(
        d["summary"].get("valid_pairs", 0) != d["summary"]["pairs"]
        or not d["summary"]["pairs"]
        for d in receipt["decks"].values()
    )
    return 1 if failed else 0


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"--pairs must be at least 1, got {value}")
    return value


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "--child":
        print(json.dumps(child(*argv[1:5])))
        return 0
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--decks", nargs="+", default=["deck300"], choices=sorted(WORKLOADS)
    )
    ap.add_argument("--pairs", type=positive, default=10)
    ap.add_argument("--out")
    ap.add_argument("--scratch")
    ap.add_argument("--dry-run", action="store_true")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
