"""FAST batch search diagnostic: `fast.search` over many decks against python-pptx.

    uv run python -m bench.fast_batch --generate --oracle-python .venv-oracle/bin/python
    uv run python -m bench.fast_batch \
        --candidate-python .venv-candidate/bin/python --oracle-python .venv-oracle/bin/python \
        [--pairs 10] [--out receipt.json] [--dry-run]

`--generate` writes 100 distinct 100-slide decks (`bench.fixtures.build_deck(100, seed)`, seeds
0 to 99) to `bench/fixtures/fast-batch/`, one at a time and outside any timing, and an ordered
manifest of seeds, paths, SHA-256 hashes and slide counts. The payloads stay out of git.

A measured block runs four variants, one fresh `python -I` child at a time, in the forward or
reverse order `bench.receipts.block_orders` seeds:

    A1  fast.search(paths, pattern, workers=1)        A4  the same with workers=4
    O1  python-pptx, serial open and guarded walk     O4  the same on four threads

Every side opens each path and returns every hit as the seven-field record. The clock covers
opening the first path through the finished hit list; the list is alive when the peak RSS is
read, and imports, verification and receipt output stay outside it. A tile diagnostic, not
evidence: FP14 owns the official numbers.

The targets are judged only when every planned sample ran and returned the preflight's hits;
otherwise the receipt is written with what there is and the run exits non-zero.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import platform
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from bench import receipts

FIXTURES = REPO / "bench" / "fixtures" / "fast-batch"
MANIFEST = FIXTURES / "manifest.json"
DECKS = 100
SLIDES = 100
PATTERN = "café budget"
VARIANTS = ("A1", "A4", "O1", "O4")
CANDIDATE_WORKERS = {"A1": 1, "A4": 4}
ORACLE_THREADS = {"O1": 1, "O4": 4}
TARGETS = {"search_speedup_min": 50.0, "scaling_min": 3.0}
TIMEOUT = 900
PINNED_MINOR = [3, 13]
PINNED_PPTX = "1.0.2"
SCRIPT = Path(__file__).resolve()
CANDIDATE_DEFAULT = REPO / ".venv-candidate" / "bin" / "python"
ORACLE_DEFAULT = REPO / ".venv-oracle" / "bin" / "python"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest(records: list[list]) -> str:
    h = hashlib.sha256()
    for record in records:
        h.update(json.dumps(record, ensure_ascii=False).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def record_of(hit) -> list:
    return [
        hit.source,
        hit.slide_index,
        hit.slide_id,
        list(hit.path),
        hit.start,
        hit.end,
        hit.text,
    ]


def child_info() -> dict:
    info = {
        "python": platform.python_version(),
        "minor": list(sys.version_info[:2]),
        "executable": sys.executable,
    }
    try:
        from importlib import metadata

        for name in ("rusty-pptx", "python-pptx"):
            try:
                info[name] = metadata.version(name)
            except metadata.PackageNotFoundError:
                pass
        from rusty_pptx import _native, fast

        info["native"] = getattr(_native, "__file__", None)
        info["source_hash"] = getattr(_native, "__source_hash__", None)
        try:
            fast.search([], "a", regex=True)
            regex = True
        except NotImplementedError:
            regex = False
        info["features"] = {
            "fast-regex": regex,
            "test-hooks": bool(getattr(_native, "__test_hooks__", False)),
        }
    except ImportError:
        pass
    return info


def oracle_deck(path: str, source: int, pattern: str, search) -> list[list]:
    prs = search.Presentation(path)
    return [
        [source, index, slide_id, list(address), start, end, text]
        for index, slide_id, address, start, end, text in search.literal_hits(
            prs, pattern, True
        )
    ]


def oracle_search(paths: list[str], pattern: str, threads: int, search) -> list[list]:
    if threads == 1:
        found = [oracle_deck(p, i, pattern, search) for i, p in enumerate(paths)]
    else:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=threads) as pool:
            found = list(
                pool.map(
                    lambda item: oracle_deck(item[1], item[0], pattern, search),
                    enumerate(paths),
                )
            )
    return [record for deck in found for record in deck]


def child_measure(variant: str, paths: list[str], pattern: str, verify: str | None):
    from bench.run import peak_rss_bytes

    # Every import happens here, outside the clock.
    if variant in CANDIDATE_WORKERS:
        from rusty_pptx import fast

        def call():
            return fast.search(paths, pattern, workers=CANDIDATE_WORKERS[variant])

    else:
        search = load_module(
            "bench_oracle_search", REPO / "tests" / "fast" / "oracle_search.py"
        )

        def call():
            return oracle_search(paths, pattern, ORACLE_THREADS[variant], search)

    def records(result):
        return (
            [record_of(h) for h in result] if variant in CANDIDATE_WORKERS else result
        )

    if verify:
        out = records(call())
        Path(verify).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        return {"verified": True}
    start = time.perf_counter_ns()
    result = call()
    wall = time.perf_counter_ns() - start
    rss = peak_rss_bytes()
    out = records(result)
    return {
        "wall_ns": wall,
        "rss": rss,
        "hits": len(out),
        "digest": digest(out),
    }


def child_count(paths: list[str]) -> dict:
    from rusty_pptx import fast

    counts = [len(fast.parse(p).slides) for p in paths]
    return {"slides": counts}


def child_generate(seed: int, slides: int, out: str) -> dict:
    from bench import fixtures

    data = fixtures.build_deck(slides, seed)
    Path(out).write_bytes(data)
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def run_child(python: Path, *args: str) -> dict:
    from tests import child_watch

    verdict = child_watch.run(
        [str(python), "-I", str(SCRIPT), "--child", *args], TIMEOUT
    )
    if verdict.kind != "ok":
        raise RuntimeError(f"{' '.join(args)}: {verdict.kind} {verdict.stderr[-1500:]}")
    return json.loads(verdict.stdout)


def generate(
    oracle_python: Path, fixtures: Path, decks: int, slides: int
) -> list[dict]:
    fixtures.mkdir(parents=True, exist_ok=True)
    rows = []
    for seed in range(decks):
        path = fixtures / f"deck-{seed:03d}.pptx"
        made = run_child(oracle_python, "generate", str(seed), str(slides), str(path))
        rows.append(
            {
                "seed": seed,
                "path": path.name,
                "sha256": made["sha256"],
                "slides": slides,
            }
        )
    (fixtures / "manifest.json").write_text(
        json.dumps({"decks": rows, "slides_each": slides}, indent=1), encoding="utf-8"
    )
    return rows


def read_manifest(fixtures: Path) -> list[dict]:
    manifest = fixtures / "manifest.json"
    if not manifest.exists():
        raise SystemExit(
            f"no manifest at {manifest}: run --generate first (it writes the decks too)"
        )
    rows = json.loads(manifest.read_text("utf-8"))["decks"]
    for row in rows:
        path = fixtures / row["path"]
        if not path.exists() or sha256(path) != row["sha256"]:
            raise SystemExit(f"{path} is missing or differs from the manifest")
    return rows


def geomean(values: list[float]) -> float:
    return math.exp(statistics.fmean(math.log(v) for v in values))


def spread(values: list[float]) -> dict:
    ordered = sorted(values)
    return {"median": statistics.median(ordered), "min": ordered[0], "max": ordered[-1]}


def ratio_summary(values: list[float]) -> dict:
    return {"geomean": geomean(values), "min": min(values), "max": max(values)}


def preflight(
    candidate_python: Path,
    oracle_python: Path,
    fixtures: Path,
    rows: list[dict],
    pattern: str,
) -> dict:
    """The decks have the slides the manifest says, every variant returns the same ordered hits,
    and there are some."""
    import tempfile

    paths = [str(fixtures / r["path"]) for r in rows]
    counts = run_child(candidate_python, "count", *paths)["slides"]
    wanted = [r["slides"] for r in rows]
    if counts != wanted:
        raise RuntimeError(f"slide counts differ from the manifest: {counts[:5]}...")
    with tempfile.TemporaryDirectory() as scratch:
        seen = {}
        for variant in VARIANTS:
            python = candidate_python if variant in CANDIDATE_WORKERS else oracle_python
            target = str(Path(scratch) / f"{variant}.json")
            run_child(python, "measure", variant, pattern, target, *paths)
            seen[variant] = json.loads(Path(target).read_text("utf-8"))
    reference = seen["O1"]
    for variant, got in seen.items():
        if got != reference:
            at = next(
                (i for i, (a, b) in enumerate(zip(got, reference)) if a != b),
                min(len(got), len(reference)),
            )
            raise RuntimeError(
                f"{variant} differs from O1: {len(got)} hits against {len(reference)},"
                f" first difference at {at}"
            )
    if not reference:
        raise RuntimeError(f"the pattern {pattern!r} has no hits in these decks")
    per_deck = [0] * len(rows)
    for record in reference:
        per_deck[record[0]] += 1
    return {
        "decks": len(rows),
        "slides": sum(counts),
        "hits": len(reference),
        "decks_without_hits": per_deck.count(0),
        "digest": digest(reference),
    }


def plan(pairs: int) -> list[dict]:
    return [
        {"block": i, "order": order, "variants": block_variants(order)}
        for i, order in enumerate(receipts.block_orders(pairs, "fast-batch:search"))
    ]


def block_variants(order: str) -> list[str]:
    return list(VARIANTS) if order == "AB" else list(reversed(VARIANTS))


def candidate_revision(info: dict) -> dict:
    """The checkout the run was made from, and whether the candidate wheel was built from it."""
    import subprocess

    from tests.oracle import harness

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True
        ).stdout.strip()

    return {
        "head": git("rev-parse", "HEAD"),
        "dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
        "wheel_matches_worktree": info.get("source_hash") == harness.source_hash(REPO),
    }


def pin_problems(infos: dict) -> list[str]:
    problems = [
        f"{side} runs Python {info['minor']}, not {PINNED_MINOR}"
        for side, info in infos.items()
        if info["minor"] != PINNED_MINOR
    ]
    found = infos["oracle"].get("python-pptx")
    if found != PINNED_PPTX:
        problems.append(f"the oracle has python-pptx {found}, not {PINNED_PPTX}")
    return problems


def environment() -> dict:
    return {
        "python": platform.python_version(),
        "machine": platform.machine(),
        "system": platform.platform(),
        "cpus": os.cpu_count(),
        "load_1m": os.getloadavg()[0],
    }


def measure_blocks(
    candidate_python: Path,
    oracle_python: Path,
    fixtures: Path,
    rows: list[dict],
    pattern: str,
    pairs: int,
) -> tuple[list[dict], list[dict]]:
    paths = [str(fixtures / r["path"]) for r in rows]
    blocks, failures = [], []
    for step in plan(pairs):
        samples, load = {}, os.getloadavg()[0]
        for variant in step["variants"]:
            python = candidate_python if variant in CANDIDATE_WORKERS else oracle_python
            try:
                samples[variant] = run_child(
                    python, "measure", variant, pattern, "", *paths
                )
            except (RuntimeError, ValueError) as error:
                failures.append(
                    {
                        "block": step["block"],
                        "variant": variant,
                        "cause": str(error)[:1500],
                    }
                )
        blocks.append(
            {
                **step,
                "load_1m_before": load,
                "load_1m_after": os.getloadavg()[0],
                "samples": samples,
            }
        )
    return blocks, failures


def sample_problems(blocks: list[dict], checked: dict, pairs: int) -> list[str]:
    """Every planned sample that is missing or does not return what the preflight returned."""
    problems = [] if len(blocks) == pairs else [f"{len(blocks)} of {pairs} blocks ran"]
    wanted = (checked["hits"], checked["digest"])
    for block in blocks:
        for variant in VARIANTS:
            where = f"block {block['block']} {variant}"
            sample = block["samples"].get(variant)
            if sample is None:
                problems.append(f"{where}: no sample")
            elif (sample["hits"], sample["digest"]) != wanted:
                problems.append(
                    f"{where}: {sample['hits']} hits with digest {sample['digest'][:12]},"
                    f" not the preflight's {wanted[0]} with {wanted[1][:12]}"
                )
    return problems


def summarise(blocks: list[dict], decks: int, checked: dict, pairs: int) -> dict:
    problems = sample_problems(blocks, checked, pairs)
    verdict = {"valid": not problems, "problems": problems}
    whole = [b for b in blocks if set(b["samples"]) == set(VARIANTS)]
    if not whole:
        return {"complete_blocks": 0, **verdict}

    def met(values, target):
        return None if problems else min(values) >= TARGETS[target]

    def wall(variant):
        return [b["samples"][variant]["wall_ns"] for b in whole]

    def per_block(top, bottom, key="wall_ns"):
        return [b["samples"][top][key] / b["samples"][bottom][key] for b in whole]

    speed_o1_a4 = per_block("O1", "A4")
    speed_o1_a1 = per_block("O1", "A1")
    scaling = per_block("A1", "A4")
    rss_a4 = per_block("A4", "O1", "rss")
    rss_a1 = per_block("A1", "O1", "rss")
    digests = {v: {b["samples"][v]["digest"] for b in whole} for v in VARIANTS}
    out = {
        **verdict,
        "complete_blocks": len(whole),
        "search_speedup_O1_over_A4": ratio_summary(speed_o1_a4),
        "speedup_O1_over_A1": ratio_summary(speed_o1_a1),
        "scaling_A1_over_A4": ratio_summary(scaling),
        "scaling_O1_over_O4": ratio_summary(per_block("O1", "O4")),
        "rss_ratio_A4_over_O1": ratio_summary(rss_a4),
        "rss_ratio_A1_over_O1": ratio_summary(rss_a1),
        "wall_ms": {v: spread([w / 1e6 for w in wall(v)]) for v in VARIANTS},
        "peak_rss_mb": {
            v: spread([b["samples"][v]["rss"] / 1e6 for b in whole]) for v in VARIANTS
        },
        "decks_per_second": {
            v: spread([decks / (w / 1e9) for w in wall(v)]) for v in VARIANTS
        },
        "targets": TARGETS,
        "search_speedup_target_met": met(speed_o1_a4, "search_speedup_min"),
        "scaling_target_met": met(scaling, "scaling_min"),
        "hits": {v: {b["samples"][v]["hits"] for b in whole} for v in VARIANTS},
        "one_digest_per_variant": all(len(d) == 1 for d in digests.values()),
        "all_variants_share_a_digest": len({next(iter(d)) for d in digests.values()})
        == 1,
    }
    out["hits"] = {v: sorted(s) for v, s in out["hits"].items()}
    return out


def print_table(report: dict) -> None:
    s = report["summary"]
    for problem in s["problems"]:
        print(f"INVALID {problem}")
    if not s.get("complete_blocks"):
        print("no complete block")
        return
    print(f"blocks {s['complete_blocks']}, load {report['environment']['load_1m']:.1f}")
    for key, label in (
        ("search_speedup_O1_over_A4", "O1/A4 wall (target 50x)"),
        ("speedup_O1_over_A1", "O1/A1 wall"),
        ("scaling_A1_over_A4", "A1/A4 wall (target 3x)"),
        ("scaling_O1_over_O4", "O1/O4 wall"),
        ("rss_ratio_A4_over_O1", "A4/O1 RSS"),
        ("rss_ratio_A1_over_O1", "A1/O1 RSS"),
    ):
        r = s[key]
        print(
            f"{label:>26}: geomean {r['geomean']:.2f}  min {r['min']:.2f}  max {r['max']:.2f}"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-python", type=Path, default=CANDIDATE_DEFAULT)
    parser.add_argument("--oracle-python", type=Path, default=ORACLE_DEFAULT)
    parser.add_argument("--pairs", type=int, default=10)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    parser.add_argument("--decks", type=int, default=DECKS)
    parser.add_argument("--slides", type=int, default=SLIDES)
    parser.add_argument("--pattern", default=PATTERN)
    parser.add_argument(
        "--allow-different-minors",
        action="store_true",
        help="plumbing checks only: skips the Python and python-pptx pins, and the numbers"
        " of such a run mean nothing",
    )
    parser.add_argument("--child", nargs="+", metavar="ARG")
    args = parser.parse_args()
    if args.child:
        kind, *rest = args.child
        if kind == "info":
            json.dump(child_info(), sys.stdout)
        elif kind == "count":
            json.dump(child_count(rest), sys.stdout)
        elif kind == "generate":
            json.dump(child_generate(int(rest[0]), int(rest[1]), rest[2]), sys.stdout)
        else:
            variant, pattern, verify, *paths = rest
            json.dump(
                child_measure(variant, paths, pattern, verify or None), sys.stdout
            )
        return
    if args.pairs < 1 or args.decks < 1 or args.slides < 1:
        parser.error("--pairs, --decks and --slides must be at least 1")
    if args.generate:
        rows = generate(args.oracle_python, args.fixtures, args.decks, args.slides)
        print(f"{len(rows)} decks of {args.slides} slides in {args.fixtures}")
        return
    if args.dry_run:
        manifest = args.fixtures / "manifest.json"
        print(
            json.dumps(
                {
                    "candidate_python": str(args.candidate_python),
                    "oracle_python": str(args.oracle_python),
                    "fixtures": str(args.fixtures),
                    "manifest_exists": manifest.exists(),
                    "decks": args.decks,
                    "slides_each": args.slides,
                    "pattern": args.pattern,
                    "notes": True,
                    "variants": list(VARIANTS),
                    "pairs": args.pairs,
                    "plan": plan(args.pairs),
                    "targets": TARGETS,
                    "timeout_s": TIMEOUT,
                },
                indent=1,
                ensure_ascii=False,
            )
        )
        return
    infos = {
        "candidate": run_child(args.candidate_python, "info"),
        "oracle": run_child(args.oracle_python, "info"),
    }
    pins = [] if args.allow_different_minors else pin_problems(infos)
    if pins:
        raise SystemExit(f"not the pinned versions: {'; '.join(pins)}")
    rows = read_manifest(args.fixtures)
    checked = preflight(
        args.candidate_python, args.oracle_python, args.fixtures, rows, args.pattern
    )
    blocks, failures = measure_blocks(
        args.candidate_python,
        args.oracle_python,
        args.fixtures,
        rows,
        args.pattern,
        args.pairs,
    )
    report = {
        "environment": {**environment(), "load_1m_after": os.getloadavg()[0]},
        "interpreters": infos,
        "candidate_revision": candidate_revision(infos["candidate"]),
        "pattern": args.pattern,
        "notes": True,
        "manifest_sha256": hashlib.sha256(
            (args.fixtures / "manifest.json").read_bytes()
        ).hexdigest(),
        "decks": [
            {k: r[k] for k in ("seed", "path", "sha256", "slides")} for r in rows
        ],
        "preflight": checked,
        "summary": summarise(blocks, len(rows), checked, args.pairs),
        "failed_samples": failures,
        "blocks": blocks,
    }
    if args.out:
        args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False), "utf-8")
    print_table(report)
    if not report["summary"]["valid"]:
        raise SystemExit("no verdict: not every planned sample matched the preflight")


if __name__ == "__main__":
    main()
