import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench import analyze, run


def test_main_refuses_existing_receipt_before_starting(tmp_path, monkeypatch, capsys):
    output = tmp_path / "receipt.json"
    original = b'{"runs": ["prior run"]}'
    output.write_bytes(original)

    def unexpected_environment(wheel):
        pytest.fail("benchmark started before refusing an existing receipt")

    monkeypatch.setattr(run, "environment", unexpected_environment)
    with pytest.raises(SystemExit) as exc:
        run.main(["--lib", "pptx", "--out", str(output)])

    assert exc.value.code == 2
    assert "refusing to overwrite benchmark evidence" in capsys.readouterr().err
    assert output.read_bytes() == original


def test_main_updates_owned_receipt_after_each_workload(tmp_path, monkeypatch):
    output = tmp_path / "receipt.json"

    def fake_workload(wid, size, *_args, **_kwargs):
        if wid == "W1":
            assert output.read_bytes() == b""
        else:
            assert [
                row["workload"] for row in json.loads(output.read_text())["runs"]
            ] == ["W1"]
        return {"workload": wid, "size": size}

    monkeypatch.setattr(run, "environment", lambda _wheel: {})
    monkeypatch.setattr(run, "run_workload", fake_workload)
    assert (
        run.main(
            [
                "--lib",
                "pptx",
                "--workload",
                "W1",
                "--workload",
                "W2",
                "--size",
                "1",
                "--out",
                str(output),
            ]
        )
        == 0
    )
    assert [row["workload"] for row in json.loads(output.read_text())["runs"]] == [
        "W1",
        "W2",
    ]


def test_main_stops_on_void_after_writing_the_block(tmp_path, monkeypatch):
    output = tmp_path / "receipt.json"
    fake = FakeRunner(per_op={"pptx": lambda tag: 0.05 if tag == "calibrate" else 0.01})
    monkeypatch.setattr(run, "subprocess_runner", lambda *_: fake)
    monkeypatch.setattr(run, "environment", lambda _wheel: {})
    assert (
        run.main(
            [
                "--lib",
                "pptx",
                "--workload",
                "W7",
                "--workload",
                "W1",
                "--headline",
                "--stop-on-void",
                "--out",
                str(output),
            ]
        )
        == 1
    )
    (rec,) = json.loads(output.read_text())["runs"]
    assert rec["workload"] == "W7"
    (block,) = rec["blocks"]
    assert block["correct"] and "timed region" in block["void_reason"]


def test_stop_on_void_keeps_running_after_the_workload_budget(tmp_path, monkeypatch):
    output = tmp_path / "receipt.json"
    run_workload = run.run_workload
    fake = FakeRunner()

    def run_with_clock(*args, **kwargs):
        return run_workload(*args, **kwargs, clock=Clock(1.0))

    monkeypatch.setattr(run, "subprocess_runner", lambda *_: fake)
    monkeypatch.setattr(run, "run_workload", run_with_clock)
    monkeypatch.setattr(run, "environment", lambda _wheel: {})
    assert (
        run.main(
            [
                "--lib",
                "pptx",
                "--workload",
                "W7",
                "--workload",
                "W1",
                "--headline",
                "--stop-on-void",
                "--out",
                str(output),
                "--budget",
                "1",
            ]
        )
        == 0
    )
    records = json.loads(output.read_text())["runs"]
    assert [r["workload"] for r in records] == ["W7", "W1"]
    assert all(r["truncated"] and len(r["blocks"]) == 5 for r in records)


def test_block_orders_are_balanced_seeded_and_mixed():
    a = run.block_orders(30, "W1:200")
    assert a == run.block_orders(30, "W1:200")
    assert a != run.block_orders(30, "W2:300")
    assert a.count("AB") == a.count("BA") == 15
    assert a != ["AB"] * 15 + ["BA"] * 15


def test_block_orders_odd_count_differs_by_one():
    a = run.block_orders(5, "x")
    assert abs(a.count("AB") - a.count("BA")) == 1


def test_run_points_can_mix_scale_points_and_an_explicit_diagnostic():
    points = run.points(False, ["W1", "W2-lite"], None)
    assert points == [
        ("W1", 10),
        ("W1", 100),
        ("W1", 200),
        ("W1", 300),
        ("W1", 1000),
        ("W1", 5000),
        ("W2-lite", 300),
    ]


@pytest.mark.parametrize(
    "per_op, expected", [(1.0, 1), (0.1, 1), (0.03, 4), (0.000_002, 50_000)]
)
def test_reps_reach_minimum_timed_region(per_op, expected):
    assert run.reps_for(per_op, 0.100) == expected


def test_reps_for_zero_time_is_capped():
    assert run.reps_for(0.0, 0.100) == run.MAX_REPS


@pytest.mark.parametrize(
    "system, raw, expected",
    [("Darwin", 123_456_789, 123_456_789), ("Linux", 120_000, 122_880_000)],
)
def test_maxrss_is_normalized_to_bytes(system, raw, expected):
    assert run.normalize_maxrss(raw, system) == expected


class FakeRunner:
    def __init__(self, per_op=None, evidence=None, outputs=None, fail=None, cold=None):
        self.calls = []
        self.per_op = per_op or {"pptx": 0.05, "rusty_pptx": 0.005}
        self.evidence = evidence or {}
        self.outputs = outputs or {}
        self.fail = fail or {}
        self.cold = cold

    def __call__(self, lib, workload, size, reps, tag):
        self.calls.append((lib, reps, tag))
        if (lib, tag) in self.fail:
            raise run.ChildFailure(self.fail[(lib, tag)])
        t = self.per_op[lib]
        if callable(t):
            t = t(tag)
        walls = [t] * min(reps, 16)
        if tag == "calibrate" and self.cold:
            walls[0] = self.cold
        ev = self.evidence.get(lib, {"n": 3})
        return {
            "wall": sum(walls) if reps <= 16 else t * reps,
            "cpu": t * reps,
            "reps": reps,
            "rep_walls": walls,
            "peak_rss": 1,
            "output_bytes": 10,
            "evidence": ev(tag) if callable(ev) else ev,
            "outputs": self.outputs.get(lib, {}),
        }


class Clock:
    def __init__(self, step):
        self.t, self.step = 0.0, step

    def __call__(self):
        self.t += self.step
        return self.t


def test_pair_run_calibrates_reps_and_orders_blocks():
    fake = FakeRunner()
    rec = run.run_workload(
        "W7", 300, ("pptx", "rusty_pptx"), fake, blocks=4, warmups=3, budget=1e9
    )
    assert rec["reps"] == {"A": 3, "B": 25}
    assert [c[2] for c in fake.calls[:2]] == ["calibrate", "calibrate"]
    warm = [c for c in fake.calls if c[2] == "warmup"]
    assert len(warm) == 6
    timed = [c for c in fake.calls if c[2].startswith("block")]
    assert len(timed) == 8
    for b, order in zip(rec["blocks"], run.block_orders(4, "W7:300")):
        assert b["order"] == order
        assert b["correct"] is True
    first = timed[0][0]
    assert first == ("pptx" if rec["blocks"][0]["order"] == "AB" else "rusty_pptx")


def test_evidence_mismatch_marks_block_incorrect():
    fake = FakeRunner(evidence={"pptx": {"n": 3}, "rusty_pptx": {"n": 4}})
    rec = run.run_workload("W7", 300, ("pptx", "rusty_pptx"), fake, blocks=2, warmups=0)
    assert all(b["correct"] is False for b in rec["blocks"])
    assert "n" in rec["blocks"][0]["mismatch"]


def test_strict_diffs_mark_block_incorrect():
    fake = FakeRunner(outputs={"pptx": {"out": b"a"}, "rusty_pptx": {"out": b"b"}})
    rec = run.run_workload(
        "W1",
        200,
        ("pptx", "rusty_pptx"),
        fake,
        blocks=2,
        warmups=0,
        strict=lambda a, b: [] if a == b else ["differs"],
    )
    assert all(b["correct"] is False for b in rec["blocks"])
    assert rec["blocks"][0]["strict"] == {"out": ["differs"]}


def test_single_library_run_records_self_consistency():
    fake = FakeRunner(outputs={"pptx": {"out": b"a"}})
    rec = run.run_workload(
        "W1", 200, ("pptx",), fake, blocks=3, warmups=1, strict=lambda a, b: []
    )
    assert rec["libs"] == {"A": "pptx"}
    assert all("B" not in b for b in rec["blocks"])
    assert all(b["correct"] is True for b in rec["blocks"])
    assert all("outputs" not in b["A"] for b in rec["blocks"])


def test_budget_truncates_after_minimum_blocks():
    fake = FakeRunner()
    rec = run.run_workload(
        "W1",
        5000,
        ("pptx",),
        fake,
        blocks=30,
        warmups=0,
        budget=3.0,
        min_blocks=5,
        clock=Clock(1.0),
    )
    assert rec["truncated"] is True
    assert len(rec["blocks"]) == 5


def test_peak_rss_is_positive_bytes_on_this_platform():
    assert run.peak_rss_bytes() > 1_000_000


def test_calibration_uses_median_of_warm_reps():
    fake = FakeRunner(cold=5.0)
    rec = run.run_workload("W7", 300, ("pptx", "rusty_pptx"), fake, blocks=2, warmups=0)
    assert rec["reps"] == {"A": 3, "B": 25}
    cal = [c for c in fake.calls if c[2] == "calibrate"]
    assert all(c[1] == run.protocol.CALIBRATION_REPS for c in cal)


def test_short_timed_region_is_flagged_per_block():
    fake = FakeRunner(per_op={"pptx": lambda tag: 0.05 if tag == "calibrate" else 0.02})
    rec = run.run_workload("W7", 300, ("pptx",), fake, blocks=2, warmups=0)
    assert all(b["A"]["short"] for b in rec["blocks"])
    assert rec["timed_region_ok"] is False


def test_child_failure_is_an_invalid_block_and_the_run_continues():
    fake = FakeRunner(
        fail={("rusty_pptx", "block1"): "TimeoutExpired: hang after 1800 s"}
    )
    rec = run.run_workload("W7", 300, ("pptx", "rusty_pptx"), fake, blocks=3, warmups=0)
    assert len(rec["blocks"]) == 3
    b1 = rec["blocks"][1]
    assert b1["correct"] is False and "hang" in b1["B"]["failed"]
    assert rec["blocks"][0]["correct"] and rec["blocks"][2]["correct"]


def test_calibration_failure_records_a_run_error():
    fake = FakeRunner(fail={("pptx", "calibrate"): "RuntimeError: boom"})
    rec = run.run_workload("W7", 300, ("pptx", "rusty_pptx"), fake, blocks=3, warmups=0)
    assert rec["blocks"] == [] and "boom" in rec["error"]


def test_baseline_only_run_detects_evidence_drift():
    fake = FakeRunner(evidence={"pptx": lambda tag: {"n": 4 if tag == "block2" else 3}})
    rec = run.run_workload("W2", 300, ("pptx",), fake, blocks=4, warmups=0)
    assert [b["correct"] for b in rec["blocks"]] == [True, True, False, True]
    assert rec["blocks"][2]["mismatch"] == ["n"]


def test_load_is_recorded_and_waited_for():
    loads = iter([3.0, 2.5, 1.0] + [1.5] * 10)
    slept = []
    fake = FakeRunner()
    rec = run.run_workload(
        "W7",
        300,
        ("pptx",),
        fake,
        blocks=2,
        warmups=0,
        load=lambda: next(loads),
        max_load=2.0,
        sleep=slept.append,
        load_wait=60,
    )
    assert rec["blocks"][0]["A"]["load1"] == 1.0
    assert len(slept) == 2
    assert not rec["blocks"][0].get("over_load")


def test_wait_timeout_voids_the_side():
    fake = FakeRunner()
    rec = run.run_workload(
        "W7",
        300,
        ("pptx", "rusty_pptx"),
        fake,
        blocks=1,
        warmups=0,
        load=lambda: 5.0,
        max_load=2.0,
        sleep=lambda s: None,
        load_wait=10,
        clock=Clock(1.0),
    )
    assert rec["blocks"][0]["over_load"] is True
    side = rec["blocks"][0]["A"]
    assert side["load1"] == 5.0 and side["started_above_ceiling"]
    assert not any(tag == "block0" for _, _, tag in fake.calls)
    results = analyze.holm(
        analyze.hypotheses_from_runs([rec], settings={"blocks": 1}), 0.05, 100, 1
    )
    assert all(
        r.status == "unproven" and "load" in r.reason
        for r in results
        if r.name.startswith("W7 ")
    )


def test_load_wait_is_outside_the_block_budget():
    t = 0.0
    fake = FakeRunner()

    def sleep(seconds):
        nonlocal t
        t += seconds

    def runner(*args):
        sleep(5)
        return fake(*args)

    rec = run.run_workload(
        "W7",
        300,
        ("pptx", "rusty_pptx"),
        runner,
        blocks=30,
        warmups=0,
        budget=600,
        clock=lambda: t,
        load=lambda: 3.0 if t < 510 else 1.0,
        max_load=2.0,
        sleep=sleep,
    )
    assert len(rec["blocks"]) == 30
    assert not rec["truncated"]


def test_child_that_hangs_raises_child_failure(tmp_path):
    fake_python = tmp_path / "python"
    fake_python.write_text("#!/bin/sh\nsleep 5\n")
    fake_python.chmod(0o755)
    runner = run.subprocess_runner(str(fake_python), tmp_path, timeout=0.5)
    with pytest.raises(run.ChildFailure, match="hang"):
        runner("pptx", "W7", 300, 1, "block0")


@pytest.mark.parametrize(
    "workload, size",
    [
        ("W1", 10),
        ("W2", 10),
        ("W3", 10),
        ("W4", 5),
        ("W5", 61),
        ("W6r-plain", 1000),
        ("W6r-inherited", 100),
        ("W6w", 1000),
        ("W7", 10),
        ("W7-open", 10),
    ],
)
def test_no_module_is_first_imported_inside_the_timed_region(workload, size):
    sample = run.child("pptx", workload, size, 2, None)
    assert sample["imported_while_timed"] == []
    assert len(sample["rep_walls"]) == 2 and sample["warm_op_seconds"] > 0


def test_imported_while_timed_preserves_block_correctness():
    class TimedImportRunner(FakeRunner):
        def __call__(self, lib, workload, size, reps, tag):
            sample = super().__call__(lib, workload, size, reps, tag)
            sample["imported_while_timed"] = (
                ["late.mod"] if tag == "block1" and lib == "rusty_pptx" else []
            )
            return sample

    rec = run.run_workload(
        "W7", 300, ("pptx", "rusty_pptx"), TimedImportRunner(), blocks=2, warmups=0
    )
    assert rec["blocks"][0]["correct"] is True
    assert rec["blocks"][1]["correct"] is True
    assert rec["blocks"][1]["B"]["imported_while_timed"] == ["late.mod"]


def test_child_distinguishes_prepare_imports_from_timed_imports(monkeypatch):
    from bench.workloads import WORKLOADS, Workload

    calls = 0

    def prepare(_module, _size):
        nonlocal calls
        calls += 1
        if calls > 1:
            monkeypatch.setitem(
                sys.modules, "bench_test_prepare", ModuleType("prepare")
            )

    def op(_module, _state):
        if calls > 1:
            monkeypatch.setitem(sys.modules, "bench_test_timed", ModuleType("timed"))

    wl = Workload("import-test", prepare, op, lambda m, r: {}, lambda r: {})
    monkeypatch.setitem(WORKLOADS, wl.id, wl)
    sample = run.child("pptx", wl.id, 1, 2, None)
    assert sample["imported_while_timed"] == ["bench_test_timed"]


def test_measured_results_are_released_and_every_repetition_is_checked(monkeypatch):
    import weakref

    from bench.workloads import WORKLOADS, Workload

    class Result:
        def __init__(self, value):
            self.value = value

    previous = None
    calls = 0

    def op(_module, _state):
        nonlocal previous, calls
        assert previous is None or previous() is None, "prior result is still alive"
        calls += 1
        result = Result(2 if calls == 3 else 1)
        previous = weakref.ref(result)
        return result

    wl = Workload(
        "drift",
        lambda m, n: None,
        op,
        lambda m, r: {"n": r.value},
        lambda r: {},
        defer_evidence=False,
    )
    monkeypatch.setitem(WORKLOADS, wl.id, wl)
    with pytest.raises(run.ChildFailure, match="repetition 2.*n"):
        run.child("pptx", wl.id, 1, 2, None)


def test_later_saved_output_must_match_even_when_evidence_matches(monkeypatch):
    from bench.workloads import WORKLOADS, Workload

    results = iter([b"warm", b"first", b"broken later save"])
    wl = Workload(
        "save-drift",
        lambda m, n: None,
        lambda m, s: next(results),
        lambda m, r: {"all": "saved"},
        lambda r: {"out.pptx": r},
    )
    monkeypatch.setitem(WORKLOADS, wl.id, wl)
    monkeypatch.setattr(
        run, "strict_compare", lambda a, b: [] if a == b else ["changed"]
    )
    with pytest.raises(run.ChildFailure, match="repetition 2.*out.pptx"):
        run.child("pptx", wl.id, 1, 2, None)


def test_baseline_worker_rejects_checkout_shadow(tmp_path, monkeypatch):
    import subprocess

    done = subprocess.CompletedProcess(
        [],
        0,
        stdout=json.dumps(
            {
                "module_file": str(tmp_path / "pptx" / "__init__.py"),
                "output_paths": {},
            }
        ),
        stderr="",
    )
    monkeypatch.setattr(run.subprocess, "run", lambda *a, **k: done)
    runner = run.subprocess_runner(sys.executable, tmp_path)
    with pytest.raises(run.ChildFailure, match="installed"):
        runner("pptx", "W7", 10, 1, "block0")


def test_controller_uses_workers_environment(tmp_path, monkeypatch):
    other_python = str(tmp_path / "different-python")
    worker_meta = {"python": "3.9.25", "packages": {"Pillow": "11.3.0"}}
    original = run.main
    monkeypatch.setattr(
        run,
        "environment",
        lambda _wheel: (
            worker_meta if sys.executable == other_python else {"python": "3.13.18"}
        ),
    )
    monkeypatch.setattr(run, "run_workload", lambda *_a, **_kw: {"blocks": []})

    def delegate(argv, **kwargs):
        assert argv[0] == other_python
        with monkeypatch.context() as patch:
            patch.setattr(sys, "executable", other_python)
            return original(argv[4:] + ["--python", other_python])

    monkeypatch.setattr(run.subprocess, "call", delegate)
    receipt = tmp_path / "run.json"
    assert (
        original(
            [
                "--lib",
                "pptx",
                "--workload",
                "W7",
                "--headline",
                "--python",
                other_python,
                "--out",
                str(receipt),
            ]
        )
        == 0
    )
    assert json.loads(receipt.read_text())["meta"] == worker_meta
