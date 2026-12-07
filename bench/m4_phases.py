"""Phase split of the W2-lite walk, a diagnostic beside the gate.

    uv run --no-sync python -m bench.m4_phases [--reps 9] [--lib rusty_pptx --lib pptx]

Each level walks a freshly opened deck300 (opened outside the walk's timing) and reads one thing
more than the level before it; a phase is the difference of two levels' minima, in ms. The levels
alternate within each repetition so drift falls on all of them.
"""

from __future__ import annotations

import argparse
import gc
import importlib
import time

from bench import workloads

LEVELS = ("shapes", "text_frame", "paragraphs", "runs", "run.text")


def walk(group_cls, shapes, depth: int, kinds: dict) -> None:
    for shape in shapes:
        name = type(shape).__name__
        kinds[name] = kinds.get(name, 0) + 1
        if isinstance(shape, group_cls):
            walk(group_cls, shape.shapes, depth, kinds)
        elif depth and shape.has_text_frame:
            frame = shape.text_frame
            if depth > 1:
                for paragraph in frame.paragraphs:
                    if depth > 2:
                        for run in paragraph.runs:
                            if depth > 3:
                                _ = run.text


def measure(root: str, reps: int) -> dict[str, float]:
    m = importlib.import_module(root)
    group = importlib.import_module(f"{root}.shapes.group").GroupShape
    path = workloads._deck(300)
    best: dict[str, float] = {}

    def keep(name: str, seconds: float) -> None:
        best[name] = min(seconds, best.get(name, seconds))

    for _ in range(reps):
        for depth, level in enumerate(LEVELS):
            gc.collect()
            start = time.perf_counter()
            prs = m.Presentation(path)
            opened = time.perf_counter()
            kinds: dict = {}
            for slide in prs.slides:
                walk(group, slide.shapes, depth, kinds)
            done = time.perf_counter()
            keep("open", opened - start)
            keep(level, done - opened)
    split = {"open": best["open"]}
    previous = 0.0
    for level in LEVELS:
        split[level if previous == 0.0 else f"+{level}"] = best[level] - previous
        previous = best[level]
    split["walk"] = best[LEVELS[-1]]
    return {name: seconds * 1000 for name, seconds in split.items()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lib", action="append")
    ap.add_argument("--reps", type=int, default=9)
    args = ap.parse_args()
    for root in args.lib or ["rusty_pptx", "pptx"]:
        split = measure(root, args.reps)
        print(root, " ".join(f"{k}={v:.2f}" for k, v in split.items()))


if __name__ == "__main__":
    main()
