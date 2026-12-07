"""The live element walks (`iter`, `itertext`, `iterfind`, DIV-072) against the snapshot walks they
replaced and against lxml's own, on a 100,001-element tree. A secondary, reported measurement,
not a release gate; its bound is the plan's: a full walk with no edits stays within 1.5x of the
snapshot walk.

    uv run python -m bench.live_iter --out bench/results/live-iter-<date>.json \
        [--snapshot-python <python with the b529703 wheel installed>]

Each side runs in a fresh interpreter, three rounds interleaved, best of nine per round.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys

from bench.xml_parse import machine

BOUND = 1.5
BOUNDED = ("itertext_text", "itertext_tails")
ROUNDS, REPS = 3, 9
SIDES = {"lxml": "pptx.oxml", "live": "rusty_pptx.oxml", "snapshot": "rusty_pptx.oxml"}

CHILD = r"""
import collections, json, sys, time
from @MODULE@ import parse_xml

def fixture(text, tail):
    t = f"<t>{text}</t>{tail}"
    return "<r>" + text + "".join(f"<s>{text}" + t * 4 + f"</s>{tail}" for _ in range(20_000)) + "</r>"

walks = {
    "itertext_text": (fixture("x", ""), lambda r: r.itertext()),
    "itertext_tails": (fixture("x", "y"), lambda r: r.itertext()),
    "iter": (fixture("x", ""), lambda r: r.iter()),
    "iterfind": (fixture("x", ""), lambda r: r.iterfind("s/t")),
}
best = {}
for name, (xml, walk) in walks.items():
    root = parse_xml(xml)
    for _ in range(2):
        collections.deque(walk(root), maxlen=0)
    samples = []
    for _ in range(@REPS@):
        t = time.perf_counter()
        collections.deque(walk(root), maxlen=0)
        samples.append((time.perf_counter() - t) * 1e3)
    best[name] = min(samples)
print(json.dumps(best))
"""


def run_side(python: str, module: str) -> dict:
    out = subprocess.run(
        [
            python,
            "-I",
            "-c",
            CHILD.replace("@MODULE@", module).replace("@REPS@", str(REPS)),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=600,
    )
    return json.loads(out.stdout)


def measure(pythons: dict[str, str]) -> dict[str, dict]:
    best: dict[str, dict] = {side: {} for side in pythons}
    for _ in range(ROUNDS):
        for side, python in pythons.items():
            got = run_side(python, SIDES[side])
            for walk, ms in got.items():
                best[side][walk] = min(ms, best[side].get(walk, ms))
    return best


def verdict(best: dict[str, dict], bound: float = BOUND) -> dict:
    """Per walk: the times, the ratios, and whether the bounded walks hold `bound` against the
    snapshot (or, with no snapshot measured, nothing is claimed)."""
    rows = {}
    for walk, live in best["live"].items():
        row = {
            "live_ms": live,
            "lxml_ms": best["lxml"][walk],
            "live_over_lxml": live / best["lxml"][walk],
        }
        snap = best.get("snapshot", {}).get(walk)
        if snap is not None:
            row |= {"snapshot_ms": snap, "live_over_snapshot": live / snap}
            if walk in BOUNDED:
                row["within_bound"] = live / snap <= bound
        rows[walk] = row
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=pathlib.Path, required=True)
    ap.add_argument("--snapshot-python")
    args = ap.parse_args()
    pythons = {"lxml": sys.executable, "live": sys.executable}
    if args.snapshot_python:
        pythons["snapshot"] = args.snapshot_python
    best = measure(pythons)
    result = {
        "bound": BOUND,
        "bounded_walks": BOUNDED,
        "rounds": ROUNDS,
        "reps_per_round": REPS,
        "fixture": "100,001 elements: root, 20,000 s, 80,000 t",
        "loadavg": os.getloadavg(),
        "machine": machine(),
        "walks": verdict(best),
    }
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["walks"], indent=2))


if __name__ == "__main__":
    main()
