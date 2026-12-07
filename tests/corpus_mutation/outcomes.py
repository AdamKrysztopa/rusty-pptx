"""Classification of differential package outcomes, and acceptance of a run's receipts.

    python -m tests.corpus_mutation.outcomes --require-clean RECEIPT... [--count 10000]

exits 0 only when the receipts are complete, clean, from one seed and one wheel, and between them
cover indices 0 to COUNT - 1 exactly once.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

CLEAN = {"opened+saved equal", "same exception"}
LEVELS = ("package", "presentation")


def classify(oracle: dict, candidate: dict, differences: list) -> str:
    if candidate["status"] in {"crash", "hang", "memory"}:
        return "candidate crash/hang/memory"
    if oracle["status"] in {"crash", "hang", "memory"}:
        return "oracle crash/hang/memory"
    if oracle["status"] == candidate["status"] == "ok":
        if oracle.get("seen") != candidate.get("seen"):
            return "different reading"
        return "different saved package" if differences else "opened+saved equal"
    if oracle["status"] == candidate["status"] == "raised" and oracle == candidate:
        return "different saved package" if differences else "same exception"
    return "different exception"


def require_clean(paths, count: int, current_hash: str | None = None) -> list:
    """The reasons the receipts are not a clean run of `count` cases; empty when they are."""
    reasons, spans, seeds, hashes = [], [], set(), set()
    if type(count) is not int or count <= 0:
        return ["requested count must be a positive integer"]
    if not paths:
        return ["no receipt was given"]
    for path in paths:
        try:
            receipt = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            reasons.append(f"{path}: unreadable ({exc})")
            continue
        if not isinstance(receipt, dict):
            reasons.append(f"{path}: receipt is not an object")
            continue
        if (
            receipt.get("completed") is not True
            or type(receipt.get("findings")) is not int
            or receipt.get("findings") != 0
        ):
            reasons.append(f"{path}: not a completed run without findings")
        counts = receipt.get("counts")
        if not isinstance(counts, dict) or not counts:
            reasons.append(f"{path}: no outcome counts")
            continue
        total = {level: 0 for level in LEVELS}
        for name, number in counts.items():
            level, _, outcome = name.partition(": ")
            if type(number) is not int or number < 0:
                reasons.append(f"{path}: invalid outcome count {number!r}")
            elif level not in total or outcome not in CLEAN:
                reasons.append(f"{path}: outcome {name!r} is not clean")
            else:
                total[level] += number
        start, size = receipt.get("start"), receipt.get("count")
        if type(start) is not int or type(size) is not int or start < 0 or size <= 0:
            reasons.append(f"{path}: no index range")
            continue
        for level, done in total.items():
            if done != size:
                reasons.append(
                    f"{path}: {level} level has {done} results for {size} cases"
                )
        spans.append((start, start + size))
        seed, source = receipt.get("seed"), receipt.get("source_hash")
        if type(seed) is not int:
            reasons.append(f"{path}: invalid seed")
        else:
            seeds.add(seed)
        if not isinstance(source, str) or not source:
            reasons.append(f"{path}: invalid source hash")
        else:
            hashes.add(source)
    if len(seeds) > 1:
        reasons.append(f"receipts from several seeds: {sorted(seeds, key=repr)}")
    if len(hashes) > 1 or None in hashes:
        reasons.append("receipts from several wheels, or without a source hash")
    elif current_hash is not None and hashes and hashes != {current_hash}:
        reasons.append("the receipts are from a wheel other than this checkout's")
    edge = 0
    for start, end in sorted(spans):
        if start != edge:
            reasons.append(
                f"indices {edge} to {start - 1} are not covered or are covered twice"
            )
        edge = max(edge, end)
    if spans and edge != count:
        reasons.append(f"the receipts end at index {edge - 1}, not {count - 1}")
    return reasons


def main(argv) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-clean", nargs="+", required=True, metavar="RECEIPT")
    parser.add_argument("--count", type=int, default=10000)
    parser.add_argument(
        "--any-wheel", action="store_true", help="skip the check against this checkout"
    )
    args = parser.parse_args(argv)
    current = None
    if not args.any_wheel:
        from tests.oracle.harness import source_hash

        current = source_hash()
    reasons = require_clean(args.require_clean, args.count, current)
    for reason in reasons:
        print(reason, file=sys.stderr)
    print("clean" if not reasons else f"{len(reasons)} problem(s)")
    return 1 if reasons else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
