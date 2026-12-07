"""Validate PERF-stale evidence before a task driver returns success."""

from __future__ import annotations

import math

from bench.analyze import bootstrap_medians, lower_bound, sign_lower_bound
from tests.test_churn import FLAT, judge, late_rise


def timing_errors(record: dict) -> list[str]:
    errors = []
    if record.get("error") or record.get("skipped"):
        errors.append(
            f"calibration or warmup: {record.get('error') or record.get('skipped')}"
        )
    blocks = record.get("blocks", [])
    if len(blocks) != 30 or record.get("truncated"):
        errors.append(f"expected 30 complete blocks, got {len(blocks)}")
    if not record.get("timed_region_ok", False):
        errors.append("a timed region was shorter than 100 ms")
    ratios = []
    for block in blocks:
        if not block.get("correct", False):
            errors.append(f"block {block.get('index')} failed correctness")
        try:
            a, b = block["A"], block["B"]
            if a.get("failed") or b.get("failed") or a["wall"] < 0.1 or b["wall"] < 0.1:
                raise ValueError("failed or short sample")
            ratios.append(math.log((b["wall"] / b["reps"]) / (a["wall"] / a["reps"])))
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            errors.append(f"block {block.get('index')} has no valid pair")
    if len(ratios) == 30:
        ratios.sort()
        boot = bootstrap_medians(
            ratios, 10000, f"20261119:{record.get('workload', '')}"
        )
        bound = min(lower_bound(boot, 0.05 / 6), sign_lower_bound(ratios, 0.05 / 6))
        if math.exp(bound) > 1.02:
            errors.append(
                f"after/before lower bound {math.exp(bound):.4f} exceeds 1.02"
            )
    return errors


def churn_errors(reference: dict, candidate: dict) -> list[str]:
    errors = []
    for key in ("slides", "shapes", "parts"):
        if candidate.get(key) != reference.get(key):
            errors.append(f"{key} mismatch")
    a, b = reference.get("samples", []), candidate.get("samples", [])
    if len(a) != len(b) or len(a) < 30:
        errors.append("sample counts differ or are fewer than 30")
    if len(a) >= 3 and late_rise(reference) > FLAT:
        errors.append("reference grows")
    if len(a) >= 3 and len(b) >= 3:
        errors.extend(
            f"{key}: {value}" for key, value in judge(reference, candidate).items()
        )
    return errors
