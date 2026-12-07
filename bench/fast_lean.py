"""Lean reader diagnostic, not evidence (official numbers wait for a quiet window).

    uv run python -m bench.fast_lean --media PATH [--decks deck300,charts] [--pairs 10] [--out r.json]

Sides, each in a fresh `-I` process, alternating order, peak RSS read at child exit and every
child killed above 2 GB:

- A: `to_tree(fast.parse(path))`, the lean reader;
- B: python-pptx building the same tree (`tests/fast/oracle_tree.py`, in `.venv-oracle`);
- C: `to_tree(_fast_parse_via_package(path))`.

`--media` is a deck with large media parts (`bench.workloads.build_media_deck`), built outside git.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ORACLE_PY = REPO / ".venv-oracle" / "bin" / "python"
CHARTS = REPO / "tests" / "fast" / "fixtures" / "charts.pptx"
PAIRS = {"media": 10, "deck300": 10, "charts": 10, "deck1000": 6, "deck5000": 4}
INPUTS = ("path", "bytes", "file")
WORKERS = (1, 2, 4, 8)
SIDES = (("A", "lean"), ("B", "oracle"), ("C", "package"))
LIMIT_BYTES = 2 << 30
PASS_SPEEDUP = 10.0
PASS_RSS_RATIO = 0.5


def child_tree(mode: str, path: str, kind: str, workers: str) -> dict:
    sys.path.insert(0, str(REPO))
    from rusty_pptx import _native, fast

    from bench.run import peak_rss_bytes
    from tests.fast.tree import to_tree

    read = {"lean": fast.parse, "package": _native._fast_parse_via_package}[mode]
    start = time.perf_counter_ns()
    if kind == "bytes":
        deck = read(Path(path).read_bytes())
    elif kind == "file":
        with open(path, "rb") as handle:
            deck = read(handle)
    else:
        deck = read(path)
    parsed = time.perf_counter_ns()
    to_tree(deck)
    done = time.perf_counter_ns()
    return {
        "wall_ns": done - start,
        "parse_ns": parsed - start,
        "rss": peak_rss_bytes(),
    }


def child_oracle(mode: str, path: str, kind: str, workers: str) -> dict:
    """python-pptx's tree for the same input form as the candidate sides, without the mutation
    snapshots (`child_oracle_check` runs those, untimed)."""
    sys.path.insert(0, str(REPO))
    sys.path.insert(0, str(REPO / "tests" / "fast"))
    import io

    import oracle_tree
    from pptx import Presentation

    from bench.run import peak_rss_bytes

    start = time.perf_counter_ns()
    if kind == "bytes":
        oracle_tree.tree_of(Presentation(io.BytesIO(Path(path).read_bytes())))
    elif kind == "file":
        with open(path, "rb") as handle:
            oracle_tree.tree_of(Presentation(handle))
    else:
        oracle_tree.tree_of(Presentation(path))
    return {"wall_ns": time.perf_counter_ns() - start, "rss": peak_rss_bytes()}


def child_oracle_check(mode: str, path: str, kind: str, workers: str) -> dict:
    sys.path.insert(0, str(REPO / "tests" / "fast"))
    import oracle_tree

    found = oracle_tree.deck_tree(path)
    return {"changed": found["changed_parts"], "renamed": found["renamed_parts"]}


def child_phases(mode: str, path: str, kind: str, workers: str) -> dict:
    from rusty_pptx import _native

    start = time.perf_counter_ns()
    deck, (index_ns, extract_ns, materialise_ns) = _native._fast_parse_timed(
        path, workers=int(workers) if workers else None
    )
    wall = time.perf_counter_ns() - start
    return {
        "wall_ns": wall,
        "index_ns": index_ns,
        "extract_ns": extract_ns,
        "materialise_ns": materialise_ns,
        "slides": len(deck.slides),
    }


CHILDREN = {
    "lean": child_tree,
    "package": child_tree,
    "oracle": child_oracle,
    "oracle-check": child_oracle_check,
    "phases": child_phases,
}


def spawn(
    python: str, mode: str, path: Path, kind: str = "path", workers: str = ""
) -> dict:
    sys.path.insert(0, str(REPO))
    from tests import child_watch

    verdict = child_watch.run(
        [
            python,
            "-I",
            str(Path(__file__).resolve()),
            "--child",
            mode,
            str(path),
            kind,
            workers,
        ],
        900,
    )
    if verdict.kind != "ok":
        raise RuntimeError(
            f"{mode} {path.name}: {verdict.kind} {verdict.why} {verdict.stderr[-800:]}"
        )
    return json.loads(verdict.stdout.strip().splitlines()[-1])


def python_for(mode: str) -> str:
    return str(ORACLE_PY) if mode.startswith("oracle") else sys.executable


def geomean(values: list[float]) -> float:
    return math.exp(statistics.fmean(math.log(v) for v in values))


def spread(values: list[float]) -> dict:
    ordered = sorted(values)
    return {
        "geomean": geomean(ordered),
        "median": statistics.median(ordered),
        "min": ordered[0],
        "max": ordered[-1],
    }


def load() -> dict:
    return {"load_1m": os.getloadavg()[0]}


def compare(path: Path, pairs: int, kinds=("path",)) -> dict:
    """A against B and C, each in the same input form, over `pairs` pairs. Each side runs once
    first and is discarded, so that the first pair does not pay for a cold file cache; the
    oracle's mutation check runs once, untimed, and must find nothing."""
    sides = [(f"{label}-{k}", mode, k) for k in kinds for label, mode in SIDES]
    runs: dict[str, list] = {label: [] for label, _, _ in sides}
    check = spawn(str(ORACLE_PY), "oracle-check", path)
    if check["changed"] or check["renamed"]:
        raise RuntimeError(f"{path.name}: the oracle walk changed the package: {check}")
    cold = {label: spawn(python_for(mode), mode, path, k) for label, mode, k in sides}
    loads = []
    for pair in range(pairs):
        order = list(sides)
        if pair % 2:
            order.reverse()
        for label, mode, k in order:
            runs[label].append(spawn(python_for(mode), mode, path, k))
        loads.append(os.getloadavg()[0])
    out = {
        "path": path.name,
        "pairs": pairs,
        "load_1m_per_pair": loads,
        "oracle mutation check": check,
        "cold first run": cold,
        "raw": runs,
    }
    for k in kinds:
        a, b, c = runs[f"A-{k}"], runs[f"B-{k}"], runs[f"C-{k}"]
        out[f"A-{k}"] = {
            "wall_ms": spread([r["wall_ns"] / 1e6 for r in a]),
            "rss_mb": spread([r["rss"] / 1e6 for r in a]),
            "speedup B/A": spread([y["wall_ns"] / x["wall_ns"] for x, y in zip(a, b)]),
            "rss ratio A/B": spread([x["rss"] / y["rss"] for x, y in zip(a, b)]),
            "wall C/A": spread([y["wall_ns"] / x["wall_ns"] for x, y in zip(a, c)]),
            "rss A/C": spread([x["rss"] / y["rss"] for x, y in zip(a, c)]),
        }
        for label, side in (("B", b), ("C", c)):
            out[f"{label}-{k}"] = {
                "wall_ms": spread([r["wall_ns"] / 1e6 for r in side]),
                "rss_mb": spread([r["rss"] / 1e6 for r in side]),
            }
    return out


def phases(path: Path, repeat: int, workers: str = "") -> dict:
    runs = [
        spawn(sys.executable, "phases", path, workers=workers) for _ in range(repeat)
    ]
    return {
        key: spread([r[key] / 1e6 for r in runs])
        for key in ("wall_ns", "index_ns", "extract_ns", "materialise_ns")
    }


def slope(a: dict) -> float:
    return math.log(a["deck5000"] / a["deck1000"]) / math.log(5)


def marks(media: dict) -> dict:
    a = media["A-path"]
    return {
        "minimum speedup": a["speedup B/A"]["min"],
        "speedup pass (>= 10)": a["speedup B/A"]["min"] >= PASS_SPEEDUP,
        "maximum rss ratio": a["rss ratio A/B"]["max"],
        "rss pass (<= 0.5)": a["rss ratio A/B"]["max"] <= PASS_RSS_RATIO,
    }


def decks_by_name(media: Path | None) -> dict[str, Path]:
    sys.path.insert(0, str(REPO))
    from bench import fixtures

    found = {"deck300": fixtures.ensure("deck300"), "charts": CHARTS}
    for name in ("deck1000", "deck5000"):
        found[name] = fixtures.ensure(name)
    if media:
        found["media"] = media
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--media", type=Path)
    parser.add_argument("--decks", default="media,deck300,charts,deck1000,deck5000")
    parser.add_argument(
        "--pairs", type=int, help="pairs for every deck, in place of the plan's"
    )
    parser.add_argument(
        "--sweep", action="store_true", help="workers sweep on deck1000"
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--child", nargs=4, metavar=("MODE", "PATH", "KIND", "WORKERS"))
    raise SystemExit(run(parser.parse_args()))


def run(args) -> int:
    if args.child:
        mode, path, kind, workers = args.child
        json.dump(CHILDREN[mode](mode, path, kind, workers), sys.stdout)
        return 0
    wanted = args.decks.split(",")
    decks = decks_by_name(args.media)
    report = {
        "environment": {
            "python": platform.python_version(),
            "machine": platform.machine(),
            "system": platform.platform(),
            "cpus": os.cpu_count(),
            "load_1m_start": os.getloadavg()[0],
        },
        "compare": {},
    }
    for name in wanted:
        kinds = INPUTS if name == "media" else ("path",)
        report["compare"][name] = compare(decks[name], args.pairs or PAIRS[name], kinds)
        print(
            name,
            json.dumps(
                {
                    k: v
                    for k, v in report["compare"][name].items()
                    if k.startswith("A-")
                },
                default=str,
            )[:400],
            flush=True,
        )
    walls = {
        n: report["compare"][n]["A-path"]["wall_ms"]["median"]
        for n in ("deck300", "deck1000", "deck5000")
        if n in report["compare"]
    }
    if "deck1000" in walls and "deck5000" in walls:
        report["scale"] = {"A wall ms": walls, "last-step slope": slope(walls)}
        package = {
            n: report["compare"][n]["C-path"]["wall_ms"]["median"] for n in walls
        }
        report["scale"]["C wall ms"] = package
        report["scale"]["C last-step slope"] = slope(package)
    if "media" in report["compare"]:
        report["media marks"] = marks(report["compare"]["media"])
    report["phases"] = {
        n: phases(decks[n], 6) for n in ("deck300", "deck5000") if n in wanted
    }
    if args.sweep and "deck1000" in decks:
        report["workers sweep deck1000"] = {
            w: phases(decks["deck1000"], 4, str(w)) for w in WORKERS
        }
    report["environment"]["load_1m_end"] = os.getloadavg()[0]
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text)
    print(json.dumps(report.get("media marks", {}), indent=1))
    return 0


if __name__ == "__main__":
    main()
