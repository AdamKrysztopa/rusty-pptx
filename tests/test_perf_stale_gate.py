"""Failure controls for the PERF-stale evidence drivers."""

from bench.perf_stale_gate import churn_errors, timing_errors


def test_timing_gate_rejects_invalid_or_slow_records():
    sample = {"wall": 1.0, "reps": 1, "peak_rss": 100, "evidence": {}}
    blocks = [{"A": sample, "B": sample, "correct": True} for _ in range(30)]
    assert timing_errors({"error": "calibration failed", "blocks": []})
    assert timing_errors({"blocks": blocks[:-1], "timed_region_ok": True})
    bad = [dict(block) for block in blocks]
    bad[0]["correct"] = False
    assert timing_errors({"blocks": bad, "timed_region_ok": True})
    assert timing_errors({"blocks": blocks, "timed_region_ok": False})
    slow = [
        {"A": sample, "B": {**sample, "wall": 1.1}, "correct": True} for _ in range(30)
    ]
    assert timing_errors({"blocks": slow, "timed_region_ok": True, "workload": "test"})


def test_churn_gate_rejects_footprint_and_shape_mismatches():
    sample = {
        "library": "pptx",
        "peak": 100,
        "peak_rss": 100,
        "samples": [[i, 100] for i in range(30)],
        "after": [],
        "live": {},
        "slides": 1,
        "shapes": 1,
        "parts": 1,
    }
    assert churn_errors(sample, {**sample, "peak": 1000001})
    assert churn_errors(sample, {**sample, "shapes": 2})
    assert churn_errors(sample, {**sample, "samples": [[1, 100]]})
