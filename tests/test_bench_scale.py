"""T32 scale schedule, receipt rejection, and resumable launch behavior."""

from __future__ import annotations

import math

import pytest

from bench import protocol, scale
from bench.holdout_timing import LIBS, diagnostic, scripts
from bench.receipts import block_orders


def test_scale_schedule_matches_protocol():
    assert scale.points() == protocol.SCALE
    assert sum(map(len, scale.points().values())) == 23
    assert set(scale.selected_holdouts(False)) == set(scripts())
    assert len(scripts()) == 12


def test_fit_recovers_exponents_and_is_reproducible(monkeypatch):
    monkeypatch.setattr(protocol, "BOOTSTRAP_RESAMPLES", 200)
    rows = {n: ([2 * n**1.25] * 5, [3 * n**0.75] * 5) for n in protocol.SCALE["W4"]}
    fit = scale.fit(rows, "W4")
    for result, lib, exponent in zip(fit, LIBS, (1.25, 0.75)):
        assert result["library"] == lib
        assert result["exponent"] == pytest.approx(exponent)
        assert result["95_percent_ci"] == pytest.approx([exponent, exponent])

    noisy = {
        n: ([t * f for t, f in zip(a, (0.7, 0.8, 1, 1.2, 1.8))], b)
        for n, (a, b) in rows.items()
    }
    boots = scale.fit(noisy, "W4")
    assert boots == scale.fit(noisy, "W4")
    lo, hi = boots[0]["95_percent_ci"]
    assert lo < boots[0]["exponent"] < hi


def receipt():
    sample = {"wall": 0.125, "reps": 5, "load1": 1.4}
    return {
        "workload": "W7",
        "size": 10,
        "libs": dict(zip("AB", LIBS)),
        "truncated": True,
        "blocks": [
            {
                "index": i,
                "order": order,
                "correct": True,
                "A": dict(sample),
                "B": dict(sample),
            }
            for i, order in enumerate(
                block_orders(protocol.BLOCKS, "W7:10")[: protocol.MIN_BLOCKS]
            )
        ],
    }


def complete_receipt():
    result = receipt()
    result["budget_elapsed_seconds"] = 601
    for block in result["blocks"]:
        for side in "AB":
            block[side]["imported_while_timed"] = []
    return result


def test_truncated_point_uses_per_operation_wall_time():
    base, candidate = scale.samples(complete_receipt(), smoke=False)
    assert base == candidate == [0.025] * protocol.MIN_BLOCKS


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("load1", 2.01),
        ("wall", 0.01),
        ("wall", math.inf),
        ("reps", 0),
        ("imported_while_timed", ["unexpected"]),
    ],
)
def test_invalid_sample_is_rejected(key, value):
    data = complete_receipt()
    data["blocks"][0]["A"][key] = value
    with pytest.raises(ValueError, match="invalid sample"):
        scale.samples(data, smoke=False)


def test_void_block_cannot_enter_fit():
    data = complete_receipt()
    data["blocks"][-1]["void_reason"] = "load wait timed out"
    with pytest.raises(ValueError, match="void"):
        scale.samples(data, smoke=False)


def test_resume_preserves_failed_attempt_and_skips_success(tmp_path):
    bad = ["-c", "import sys; sys.exit(1)"]
    good = [
        "-c",
        "import sys; from pathlib import Path; Path(sys.argv[1]).write_text('{}')",
    ]
    with pytest.raises(RuntimeError, match="stopped"):
        scale.run_step(tmp_path, "W7-10", bad, smoke=True)
    step = tmp_path / "W7-10"
    assert scale.read_json(step / "attempt-001" / "step.json")["exit_status"] == 1
    assert not (step / "done.json").exists()
    result = scale.run_step(tmp_path, "W7-10", good, smoke=True)
    assert result.parent.name == "attempt-002"
    assert scale.run_step(tmp_path, "W7-10", bad, smoke=True) == result
    assert len(list(step.glob("attempt-*"))) == 2


def test_relative_diagnostic_output_is_resolved(tmp_path, monkeypatch):
    from pathlib import Path

    from bench import holdout_timing
    from bench.holdout import runner

    name = "quickstart_hello"
    script = scripts()[name]
    monkeypatch.setattr(holdout_timing, "scripts", lambda: {name: script})
    monkeypatch.setattr(holdout_timing, "verify_release", lambda _wheel: None)
    monkeypatch.setattr(holdout_timing, "LIBS", ("pptx", "baseline_again"))
    run_script = runner.run_script
    monkeypatch.setattr(
        runner, "run_script", lambda path, _lib, out: run_script(path, "pptx", out)
    )
    monkeypatch.chdir(tmp_path)
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    assert diagnostic(Path("result"), wheel) == 0
    evidence = scale.read_json(tmp_path / "result" / "diagnostic.json")
    assert evidence["scripts"][name]["strict_equal"]
    assert evidence["scripts"][name]["pptx"]["outputs"]
