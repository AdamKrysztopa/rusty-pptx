"""FAST export diagnostic: `fast.to_json`, `fast.extract_text` and `fast.to_markdown` against python-pptx.

    uv run python -m bench.fast_exports \
        --candidate-python .venv-candidate/bin/python --oracle-python .venv-oracle/bin/python \
        [--pairs 10] [--out receipt.json] [--dry-run]

Each sample is one fresh `python -I` process, run under the lanes' memory ceiling and a timeout.
The candidate child times `fast.<export>(path)`; the oracle child opens the deck with python-pptx,
walks it like the export and builds the same value (JSON bytes, a tuple of slide records, a
Markdown string). The clock covers opening the path through the finished result; imports,
verification and receipt output stay outside it, and the result is alive when the peak RSS is
read. A tile diagnostic, not evidence: FP14 owns the official numbers.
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
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from bench import receipts

DECKS = (
    REPO / "bench" / "fixtures" / "deck300.pptx",
    REPO / "tests" / "fast" / "fixtures" / "charts.pptx",
)
WORKLOADS = ("json", "text", "markdown")
TARGETS = {
    "json": {"speedup_min": 20.0},
    "text": {"speedup_min": 30.0},
    "markdown": {},
}
RSS_RATIO_MAX = 0.5
TIMEOUT = 600
SCRIPT = Path(__file__).resolve()
CANDIDATE_DEFAULT = REPO / ".venv-candidate" / "bin" / "python"
ORACLE_DEFAULT = REPO / ".venv-oracle" / "bin" / "python"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def candidate_call(workload: str, path: str):
    from rusty_pptx import fast

    return {
        "json": lambda: fast.to_json(path),
        "text": lambda: fast.extract_text(path),
        "markdown": lambda: fast.to_markdown(path),
    }[workload]


def oracle_call(workload: str, path: str):
    tests = REPO / "tests" / "fast"
    tree = load_module("bench_oracle_tree", tests / "oracle_tree.py")
    exports = load_module("bench_oracle_exports", tests / "oracle_exports.py")

    def as_json():
        return json.dumps(
            tree.bench_tree(path),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")

    return {
        "json": as_json,
        "text": lambda: exports.bench_text(path),
        "markdown": lambda: exports.bench_markdown(path),
    }[workload]


def size_of(workload: str, result) -> dict:
    if workload == "text":
        records = plain_records(result)
        return {
            "records": len(records),
            "characters": sum(len(r["text"]) for r in records),
        }
    data = result if isinstance(result, bytes) else result.encode("utf-8")
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def plain_records(result) -> list[dict]:
    out = []
    for r in result:
        if isinstance(r, dict):
            out.append(r)
        else:
            out.append(
                {
                    "index": r.index,
                    "slide_id": r.slide_id,
                    "title": r.title,
                    "text": r.text,
                    "notes": r.notes,
                    "hidden": r.hidden,
                }
            )
    return out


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
        from rusty_pptx import _native

        info["native"] = getattr(_native, "__file__", None)
    except ImportError:
        pass
    return info


def child(side: str, workload: str, path: str, verify: str | None) -> dict:
    from bench.run import peak_rss_bytes

    call = (candidate_call if side == "candidate" else oracle_call)(workload, path)
    if verify:
        result = call()
        if workload == "json":
            payload = json.loads(result)
        elif workload == "text":
            payload = plain_records(result)
        else:
            payload = result
        Path(verify).write_text(json.dumps(payload), encoding="utf-8")
        return {"verified": True}
    start = time.perf_counter_ns()
    result = call()
    wall = time.perf_counter_ns() - start
    rss = peak_rss_bytes()
    out = {"wall_ns": wall, "rss": rss, **size_of(workload, result)}
    del result
    return out


def run_child(python: Path, *args: str) -> dict:
    from tests import child_watch

    verdict = child_watch.run(
        [str(python), "-I", str(SCRIPT), "--child", *args], TIMEOUT
    )
    if verdict.kind != "ok":
        raise RuntimeError(f"{' '.join(args)}: {verdict.kind} {verdict.stderr[-1500:]}")
    return json.loads(verdict.stdout)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def geomean(values: list[float]) -> float:
    return math.exp(statistics.fmean(math.log(v) for v in values))


def spread(values: list[float]) -> dict:
    ordered = sorted(values)
    return {"median": statistics.median(ordered), "min": ordered[0], "max": ordered[-1]}


def summarise(workload: str, pairs: list[dict]) -> dict:
    speed = [p["oracle"]["wall_ns"] / p["candidate"]["wall_ns"] for p in pairs]
    rss = [p["candidate"]["rss"] / p["oracle"]["rss"] for p in pairs]
    target = TARGETS[workload]
    summary = {
        "wall_ms": {
            "candidate": spread([p["candidate"]["wall_ns"] / 1e6 for p in pairs]),
            "oracle": spread([p["oracle"]["wall_ns"] / 1e6 for p in pairs]),
        },
        "rss_mb": {
            "candidate": spread([p["candidate"]["rss"] / 1e6 for p in pairs]),
            "oracle": spread([p["oracle"]["rss"] / 1e6 for p in pairs]),
        },
        "speedup": {"geomean": geomean(speed), "min": min(speed)},
        "rss_ratio": {"geomean": geomean(rss), "max": max(rss)},
        "output": {
            k: v
            for k, v in pairs[0]["candidate"].items()
            if k not in ("wall_ns", "rss")
        },
        "oracle_output": {
            k: v for k, v in pairs[0]["oracle"].items() if k not in ("wall_ns", "rss")
        },
        "targets": {"rss_ratio_max": RSS_RATIO_MAX, **target},
    }
    if "speedup_min" in target:
        summary["speedup_target_met"] = min(speed) >= target["speedup_min"]
    summary["rss_target_met"] = max(rss) <= RSS_RATIO_MAX
    return summary


def differences(workload: str, candidate, oracle) -> str | None:
    """Why the candidate and oracle outputs differ for a settled reason or not at all."""
    from tests.fast import support

    if workload == "json":
        return support.first_difference(
            support.normal(candidate), support.normal(oracle)
        )
    if workload == "text":
        return support.first_difference(candidate, oracle)
    return None if candidate == oracle else "markdown differs"


def preflight(candidate_python: Path, oracle_python: Path, deck: Path) -> dict:
    notes = {}
    with tempfile.TemporaryDirectory() as scratch:
        for workload in WORKLOADS:
            files = {
                side: str(Path(scratch) / f"{side}-{workload}.json")
                for side in ("candidate", "oracle")
            }
            run_child(
                candidate_python, "candidate", workload, str(deck), files["candidate"]
            )
            run_child(oracle_python, "oracle", workload, str(deck), files["oracle"])
            got = json.loads(Path(files["candidate"]).read_text("utf-8"))
            expected = json.loads(Path(files["oracle"]).read_text("utf-8"))
            found = differences(workload, got, expected)
            if found:
                raise RuntimeError(f"{deck.name} {workload}: {found}")
            if workload == "json":
                notes["candidate_diagnostics"] = [d["code"] for d in got["diagnostics"]]
                notes["oracle_diagnostics"] = (
                    "none: the oracle tree has no diagnostics list"
                )
    return notes


def plan(pairs: int, decks: tuple[Path, ...]) -> list[dict]:
    rows = []
    for deck in decks:
        for workload in WORKLOADS:
            rows.append(
                {
                    "deck": deck.name,
                    "workload": workload,
                    "orders": receipts.block_orders(pairs, f"{deck.name}:{workload}"),
                }
            )
    return rows


def environment() -> dict:
    return {
        "python": platform.python_version(),
        "machine": platform.machine(),
        "system": platform.platform(),
        "cpus": os.cpu_count(),
        "load_1m": os.getloadavg()[0],
    }


def measure(
    candidate_python: Path,
    oracle_python: Path,
    pairs: int,
    decks: tuple[Path, ...],
    same_minor: bool,
) -> dict:
    infos = {
        "candidate": run_child(candidate_python, "info"),
        "oracle": run_child(oracle_python, "info"),
    }
    if same_minor and infos["candidate"]["minor"] != infos["oracle"]["minor"]:
        raise RuntimeError(f"interpreter minors differ: {infos}")
    report = {
        "environment": environment(),
        "interpreters": infos,
        "same_minor_required": same_minor,
        "results": [],
    }
    for deck in decks:
        notes = preflight(candidate_python, oracle_python, deck)
        for workload in WORKLOADS:
            samples = []
            for order in receipts.block_orders(pairs, f"{deck.name}:{workload}"):
                pair = {}
                for side in order:
                    name, python = (
                        ("candidate", candidate_python)
                        if side == "A"
                        else ("oracle", oracle_python)
                    )
                    pair[name] = run_child(python, name, workload, str(deck))
                samples.append(pair)
            report["results"].append(
                {
                    "deck": deck.name,
                    "deck_sha256": sha256(deck),
                    "workload": workload,
                    "pairs": pairs,
                    "notes": notes,
                    **summarise(workload, samples),
                    "load_1m_after": os.getloadavg()[0],
                    "raw": samples,
                }
            )
    report["environment"]["load_1m_after"] = os.getloadavg()[0]
    return report


def print_table(report: dict) -> None:
    for r in report["results"]:
        target = r["targets"].get("speedup_min")
        print(
            f"{r['deck']:>16} {r['workload']:>8}"
            f"  oracle/FP4 wall {r['speedup']['geomean']:.1f}x (min {r['speedup']['min']:.1f}x"
            + (f", target {target:g}x" if target else "")
            + f")  FP4/oracle RSS {r['rss_ratio']['geomean']:.2f} (max {r['rss_ratio']['max']:.2f},"
            f" target {RSS_RATIO_MAX})"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-python", type=Path, default=CANDIDATE_DEFAULT)
    parser.add_argument("--oracle-python", type=Path, default=ORACLE_DEFAULT)
    parser.add_argument("--pairs", type=int, default=10)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--deck",
        action="append",
        type=Path,
        help="a deck to measure instead of the two required ones (repeatable)",
    )
    parser.add_argument(
        "--allow-different-minors",
        action="store_true",
        help="plumbing checks only: the numbers of such a run mean nothing",
    )
    parser.add_argument("--child", nargs="+", metavar="ARG")
    args = parser.parse_args()
    if args.child:
        side, *rest = args.child
        if side == "info":
            json.dump(child_info(), sys.stdout)
            return
        workload, path, *verify = rest
        json.dump(
            child(side, workload, path, verify[0] if verify else None), sys.stdout
        )
        return
    if args.pairs < 1:
        parser.error("--pairs must be at least 1")
    decks = tuple(args.deck) if args.deck else DECKS
    if args.dry_run:
        print(
            json.dumps(
                {
                    "candidate_python": str(args.candidate_python),
                    "oracle_python": str(args.oracle_python),
                    "pairs": args.pairs,
                    "decks": [
                        {"name": d.name, "exists": d.exists(), "sha256": sha256(d)}
                        for d in decks
                        if d.exists()
                    ],
                    "plan": plan(args.pairs, decks),
                    "targets": TARGETS,
                    "rss_ratio_max": RSS_RATIO_MAX,
                    "timeout_s": TIMEOUT,
                },
                indent=1,
            )
        )
        return
    report = measure(
        args.candidate_python,
        args.oracle_python,
        args.pairs,
        decks,
        not args.allow_different_minors,
    )
    if args.out:
        args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print_table(report)


if __name__ == "__main__":
    main()
