"""FAST full-parse diagnostic, not evidence (official numbers wait for a quiet window).

    uv run python -m bench.fast_diag [--pairs 10] [--out report.json]

Phase split of `rusty_pptx.fast.parse` (open / extract / materialise), `gc.collect()` time with the
deck alive, object-count delta, and A/B of `to_tree(fast.parse(p))` against python-pptx's
`deck_tree(p)` (`.venv-oracle`), each side in a fresh process, wall and peak RSS. B is also taken
without the oracle walker's before/after part snapshot (B-bare). Run on deck300 and charts.pptx.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import platform
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DECK300 = REPO / "bench" / "fixtures" / "deck300.pptx"
CHARTS = REPO / "tests" / "fast" / "fixtures" / "charts.pptx"
ORACLE_PY = REPO / ".venv-oracle" / "bin" / "python"
TRIGGERS = {
    "materialise share of parse() wall": 0.50,
    "gc share of parse() wall": 0.20,
    "A/B below": 10.0,
    "RSS ratio above": 1.0,
}


def peak_rss() -> int:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss if platform.system() == "Darwin" else rss * 1024


def child_phases(path: str) -> dict:
    from rusty_pptx import _native

    gc.collect()
    before = len(gc.get_objects())
    start = time.perf_counter_ns()
    deck, (open_ns, extract_ns, materialise_ns) = _native._fast_parse_timed(path)
    wall = time.perf_counter_ns() - start
    after = len(gc.get_objects())
    start = time.perf_counter_ns()
    gc.collect()
    gc_ns = time.perf_counter_ns() - start
    keep = deck
    return {
        "wall_ns": wall,
        "open_ns": open_ns,
        "extract_ns": extract_ns,
        "materialise_ns": materialise_ns,
        "gc_ns": gc_ns,
        "objects": after - before,
        "slides": len(keep.slides),
    }


def child_candidate(path: str) -> dict:
    sys.path.insert(0, str(REPO))
    from rusty_pptx import fast

    from tests.fast.tree import to_tree

    start = time.perf_counter_ns()
    deck = fast.parse(path)
    parsed = time.perf_counter_ns()
    to_tree(deck)
    done = time.perf_counter_ns()
    return {
        "wall_ns": done - start,
        "parse_ns": parsed - start,
        "rss": peak_rss(),
    }


def child_oracle(path: str, snapshot: bool) -> dict:
    sys.path.insert(0, str(REPO / "tests" / "fast"))
    import oracle_tree

    if not snapshot:

        def nothing(prs):
            return {}

        oracle_tree.snapshot = nothing
    start = time.perf_counter_ns()
    oracle_tree.deck_tree(path)
    return {"wall_ns": time.perf_counter_ns() - start, "rss": peak_rss()}


def spawn(python: str, mode: str, path: Path) -> dict:
    done = subprocess.run(
        [python, "-I", str(Path(__file__).resolve()), "--child", mode, str(path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    if done.returncode:
        raise RuntimeError(f"{mode} {path.name}: {done.stderr[-1500:]}")
    return json.loads(done.stdout)


def spread(values: list[float]) -> dict:
    ordered = sorted(values)
    return {
        "median": statistics.median(ordered),
        "min": ordered[0],
        "max": ordered[-1],
    }


def measure(path: Path, pairs: int) -> dict:
    here = sys.executable
    runs = {"phases": [], "A": [], "B": [], "B-bare": []}
    for pair in range(pairs):
        order = [("A", here, "candidate"), ("B", str(ORACLE_PY), "oracle")]
        if pair % 2:
            order.reverse()
        for label, python, mode in order:
            runs[label].append(spawn(python, mode, path))
        runs["B-bare"].append(spawn(str(ORACLE_PY), "oracle-bare", path))
        runs["phases"].append(spawn(here, "phases", path))
    ratio = [b["wall_ns"] / a["wall_ns"] for a, b in zip(runs["A"], runs["B"])]
    bare = [b["wall_ns"] / a["wall_ns"] for a, b in zip(runs["A"], runs["B-bare"])]
    rss = [a["rss"] / b["rss"] for a, b in zip(runs["A"], runs["B"])]
    phases = runs["phases"]
    total = [p["wall_ns"] for p in phases]
    return {
        "path": str(path.relative_to(REPO)),
        "pairs": pairs,
        "wall_ms": {
            "A": spread([a["wall_ns"] / 1e6 for a in runs["A"]]),
            "B": spread([b["wall_ns"] / 1e6 for b in runs["B"]]),
            "B-bare": spread([b["wall_ns"] / 1e6 for b in runs["B-bare"]]),
            "A parse only": spread([a["parse_ns"] / 1e6 for a in runs["A"]]),
        },
        "A/B": spread(ratio),
        "A/B-bare": spread(bare),
        "rss_mb": {
            "A": spread([a["rss"] / 1e6 for a in runs["A"]]),
            "B": spread([b["rss"] / 1e6 for b in runs["B"]]),
            "A/B ratio": spread(rss),
        },
        "phases_ms": {
            key: spread([p[key] / 1e6 for p in phases])
            for key in ("wall_ns", "open_ns", "extract_ns", "materialise_ns", "gc_ns")
        },
        "materialise_share": statistics.median(
            p["materialise_ns"] / t for p, t in zip(phases, total)
        ),
        "gc_share": statistics.median(p["gc_ns"] / t for p, t in zip(phases, total)),
        "objects": phases[0]["objects"],
        "raw": runs,
    }


def environment() -> dict:
    return {
        "python": platform.python_version(),
        "machine": platform.machine(),
        "system": platform.platform(),
        "load_1m": os.getloadavg()[0],
        "cpus": os.cpu_count(),
        "triggers": TRIGGERS,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", type=int, default=10)
    parser.add_argument("--out")
    parser.add_argument("--child", nargs=2, metavar=("MODE", "PATH"))
    args = parser.parse_args()
    if args.child:
        mode, path = args.child
        result = {
            "phases": child_phases,
            "candidate": child_candidate,
            "oracle": lambda p: child_oracle(p, True),
            "oracle-bare": lambda p: child_oracle(p, False),
        }[mode](path)
        json.dump(result, sys.stdout)
        return
    report = {
        "environment": environment(),
        "results": [measure(p, args.pairs) for p in (DECK300, CHARTS)],
    }
    report["environment"]["load_1m_after"] = os.getloadavg()[0]
    text = json.dumps(report, indent=1)
    if args.out:
        Path(args.out).write_text(text)
    for r in report["results"]:
        print(
            r["path"],
            f"A/B {r['A/B']['median']:.1f}x (bare {r['A/B-bare']['median']:.1f}x)",
            f"RSS A/B {r['rss_mb']['A/B ratio']['median']:.2f}",
            f"materialise {r['materialise_share']:.0%} gc {r['gc_share']:.0%}",
            f"objects {r['objects']}",
        )


if __name__ == "__main__":
    main()
