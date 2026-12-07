"""Plan go/no-go #2: W2-lite on deck300, paired lower 95% bound of the speedup >= 5.

The bound is read from a result of `bench/run.py --lib pptx --lib rusty_pptx --workload W2-lite
--size 300 --official`; benchmarking inside a test would measure the test runner. The gate is its
own family, so the Holm adjustment of the preregistered gates does not change.

    RUSTY_PPTX_W2LITE_RESULTS=<run.json> uv run python scripts/test.py wheel tests/test_t21_performance.py
"""

import json
import os
from pathlib import Path

import pytest

from bench import analyze, protocol

pytestmark = pytest.mark.wheel

GATE = protocol.Gate("W2-lite", 5.0, rss=False)


def test_w2_lite_deck300_lower_bound_ge_5():
    data = json.loads(Path(os.environ["RUSTY_PPTX_W2LITE_RESULTS"]).read_text("utf-8"))
    for run in data["runs"]:
        assert run["libs"] == {"A": "pptx", "B": "rusty_pptx"}, run["libs"]
    hypotheses = analyze.hypotheses_from_runs(
        data["runs"], (GATE,), {"W2-lite": 300}, settings=data.get("protocol")
    )
    [result] = analyze.holm(
        hypotheses,
        protocol.ALPHA,
        protocol.BOOTSTRAP_RESAMPLES,
        protocol.BOOTSTRAP_SEED,
    )
    assert result.status == "proven", (
        f"{result.status}: lower bound {result.bound:.3f}x, median {result.estimate:.3f}x, "
        f"threshold {result.threshold}x; {result.reason}"
    )
