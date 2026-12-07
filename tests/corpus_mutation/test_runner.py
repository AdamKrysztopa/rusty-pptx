"""Worker failures and package differences stay visible to the corpus runner."""

import io
import json
import zipfile
from types import SimpleNamespace

import pytest

from tests.child_watch import Verdict
from tests.corpus_mutation import runner
from tests.oracle.harness import HarnessError

OK = {"status": "ok"}
RAISED = {"status": "raised", "phase": "open", "type": "KeyError", "message": "x"}
BOTH = {
    "package": ("opened+saved equal", {}, {}, []),
    "presentation": ("opened+saved equal", {}, {}, []),
}


def verdict(kind):
    return Verdict(kind, 0 if kind == "ok" else 1, "", "", 0.1)


def side(**levels):
    return {"active": "done", "peak_rss": 50_000_000, **levels}


def interpret(progress, verdicts=None, output=None):
    verdicts = verdicts or {s: verdict("ok") for s in runner.SIDES}
    return runner.interpret(progress, verdicts, output)


def test_a_candidate_hang_is_not_a_matching_exception(tmp_path):
    progress = {
        "oracle": side(package=RAISED, presentation=RAISED),
        "candidate": {"active": "package"},
    }
    found = interpret(
        progress, {"oracle": verdict("ok"), "candidate": verdict("hang")}, tmp_path
    )
    assert list(found) == ["package"]
    assert found["package"][0] == "candidate crash/hang/memory"


def test_a_crash_in_the_presentation_level_keeps_the_package_level(tmp_path):
    progress = {
        "oracle": side(package=RAISED, presentation=RAISED),
        "candidate": {"active": "presentation", "package": RAISED},
    }
    found = interpret(
        progress, {"oracle": verdict("ok"), "candidate": verdict("error")}, tmp_path
    )
    assert {level: row[0] for level, row in found.items()} == {
        "package": "same exception",
        "presentation": "candidate crash/hang/memory",
    }


def test_setup_failure_is_a_harness_error(tmp_path):
    progress = {
        "oracle": {"active": "setup"},
        "candidate": side(package=OK, presentation=OK),
    }
    with pytest.raises(HarnessError):
        interpret(
            progress, {"oracle": verdict("error"), "candidate": verdict("ok")}, tmp_path
        )


@pytest.mark.parametrize(
    "broken",
    [
        {"active": "done", "peak_rss": 1},
        {"active": "done", "peak_rss": 1, "package": OK},
        {
            "active": "done",
            "peak_rss": 1,
            "package": OK,
            "presentation": {"status": "raised"},
        },
        {"active": "package", "peak_rss": 1, "package": OK, "presentation": OK},
        side(package=OK, presentation=OK) | {"peak_rss": None},
    ],
    ids=[
        "no levels",
        "one level",
        "a malformed failure",
        "not done",
        "no memory reading",
    ],
)
def test_a_clean_exit_without_every_level_and_a_reading_is_a_harness_error(
    broken, tmp_path
):
    progress = {"oracle": broken, "candidate": side(package=OK, presentation=OK)}
    with pytest.raises(HarnessError):
        interpret(progress, output=tmp_path)


def test_a_side_that_peaked_over_the_limit_is_a_memory_outcome_whatever_it_returned(
    tmp_path,
):
    for level in runner.LEVELS:
        (tmp_path / f"{level}-oracle.pptx").write_bytes(b"saved")
    big = side(package=OK, presentation=OK) | {"peak_rss": runner.MEMORY_LIMIT + 1}
    found = interpret(
        {"oracle": side(package=OK, presentation=OK), "candidate": big}, output=tmp_path
    )
    assert {row[0] for row in found.values()} == {"candidate crash/hang/memory"}


def test_saved_outputs_are_passed_to_the_strict_comparator(tmp_path, monkeypatch):
    for side_name, blob in (("oracle", b"expected"), ("candidate", b"actual")):
        for level in runner.LEVELS:
            (tmp_path / f"{level}-{side_name}.pptx").write_bytes(blob)
    calls = []
    monkeypatch.setattr(runner, "compare", lambda a, b: calls.append((a, b)) or ["rId"])
    monkeypatch.setattr(runner, "content_types", lambda blob: [])
    progress = {s: side(package=OK, presentation=OK) for s in runner.SIDES}
    found = interpret(progress, output=tmp_path)
    assert found["package"][0] == "different saved package"
    assert calls[0] == (b"expected", b"actual")


def zipped(entries):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", entries)
    return out.getvalue()


NS = "http://schemas.openxmlformats.org/package/2006/content-types"


def types(*rows):
    body = "".join(rows)
    return zipped(f'<Types xmlns="{NS}">{body}</Types>')


def test_declared_content_types_are_compared_with_their_multiplicity_and_dangling_ones():
    alpha = '<Override PartName="/absent.xml" ContentType="application/alpha"/>'
    beta = '<Override PartName="/absent.xml" ContentType="application/beta"/>'
    default = '<Default Extension="xml" ContentType="application/xml"/>'
    assert runner.content_types(types(alpha)) != runner.content_types(types(beta))
    assert runner.content_types(types(default)) != runner.content_types(
        types(default, default)
    )
    assert runner.content_types(types(default, alpha)) == runner.content_types(
        types(alpha, default)
    )
    assert runner.content_types(b"not a zip") is None


def test_a_content_type_difference_is_reported_even_when_the_canonical_comparison_is_silent(
    monkeypatch,
):
    monkeypatch.setattr(runner, "compare", lambda a, b: [])
    alpha = types('<Override PartName="/absent.xml" ContentType="application/alpha"/>')
    beta = types('<Override PartName="/absent.xml" ContentType="application/beta"/>')
    assert runner.differences(alpha, alpha) == []
    assert any("content types" in d for d in runner.differences(alpha, beta))


def test_minimizer_keeps_the_failure_and_cannot_drop_another_byte():
    reproduces = lambda data: b"X" in data and b"Y" in data
    result = runner.minimize(b"prefixXmiddleYsuffix", reproduces)
    assert reproduces(result)
    assert all(not reproduces(result[:i] + result[i + 1 :]) for i in range(len(result)))


def quiet(monkeypatch):
    monkeypatch.setattr(runner.child_watch, "guard", lambda *a, **k: None)
    monkeypatch.setattr(runner, "preflight", lambda: None)
    monkeypatch.setattr(runner, "source_hash", lambda: "hash")


def test_a_finding_is_minimized_and_kept_before_the_run_returns(tmp_path, monkeypatch):
    quiet(monkeypatch)
    monkeypatch.setattr(
        runner,
        "mutate",
        lambda *a, **k: SimpleNamespace(kind="fake", data=b"beforeXafter"),
    )
    finding = ("different exception", {"status": "ok"}, {"status": "raised"}, [])
    monkeypatch.setattr(
        runner,
        "run_case",
        lambda data, limit=1: {"presentation": finding} if b"X" in data else BOTH,
    )
    assert runner.main(["--count", "2", "--out", str(tmp_path)]) == 1
    assert (tmp_path / "budget.json").exists()
    assert (tmp_path / "original.pptx").read_bytes() == b"beforeXafter"
    assert (tmp_path / "minimized.pptx").read_bytes() == b"X"
    assert not (tmp_path / "receipt.json").exists()


def test_resume_uses_the_requested_index_and_refuses_to_overwrite(
    tmp_path, monkeypatch
):
    quiet(monkeypatch)
    indexes = []

    def mutation(data, *, seed, index):
        indexes.append(index)
        return SimpleNamespace(kind="fake", data=b"input")

    monkeypatch.setattr(runner, "mutate", mutation)
    monkeypatch.setattr(runner, "run_case", lambda data, limit=1: BOTH)
    args = ["--count", "1", "--start", "42", "--out", str(tmp_path)]
    assert runner.main(args) == 0
    assert indexes == [42]
    with pytest.raises(HarnessError, match="not empty"):
        runner.main(args)


def test_a_clean_run_leaves_a_receipt_with_the_wheel_and_the_range(
    tmp_path, monkeypatch
):
    quiet(monkeypatch)
    monkeypatch.setattr(
        runner, "mutate", lambda *a, **k: SimpleNamespace(kind="fake", data=b"input")
    )
    monkeypatch.setattr(runner, "run_case", lambda data, limit=1: BOTH)
    assert (
        runner.main(
            ["--count", "3", "--start", "5", "--seed", "9", "--out", str(tmp_path)]
        )
        == 0
    )
    receipt = json.loads((tmp_path / "receipt.json").read_text())
    assert receipt["completed"] is True and receipt["findings"] == 0
    assert (receipt["start"], receipt["count"], receipt["seed"]) == (5, 3, 9)
    assert receipt["source_hash"] == "hash"
    assert receipt["counts"] == {
        "package: opened+saved equal": 3,
        "presentation: opened+saved equal": 3,
    }


def test_a_last_case_that_ends_after_the_budget_is_not_a_clean_run(
    tmp_path, monkeypatch
):
    quiet(monkeypatch)
    monkeypatch.setattr(
        runner, "mutate", lambda *a, **k: SimpleNamespace(kind="fake", data=b"input")
    )
    monkeypatch.setattr(runner, "run_case", lambda data, limit=1: BOTH)
    ticks = iter([0.0, 0.5, 5.0])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(ticks))
    assert runner.main(["--count", "1", "--seconds", "1", "--out", str(tmp_path)]) == 2
    assert not (tmp_path / "receipt.json").exists()


def test_each_case_is_limited_by_what_is_left_of_the_run(tmp_path, monkeypatch):
    quiet(monkeypatch)
    limits = []
    monkeypatch.setattr(
        runner, "mutate", lambda *a, **k: SimpleNamespace(kind="fake", data=b"input")
    )
    monkeypatch.setattr(
        runner, "run_case", lambda data, limit=1: limits.append(limit) or BOTH
    )
    ticks = iter([0.0, 0.0, 1.0])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(ticks))
    runner.main(["--count", "1", "--seconds", "4", "--out", str(tmp_path)])
    assert limits == [4.0]


def test_a_finding_whose_minimization_runs_out_of_budget_is_still_kept(
    tmp_path, monkeypatch
):
    quiet(monkeypatch)
    monkeypatch.setattr(
        runner, "mutate", lambda *a, **k: SimpleNamespace(kind="fake", data=b"input")
    )
    finding = ("different exception", {"status": "ok"}, {"status": "raised"}, [])
    monkeypatch.setattr(runner, "run_case", lambda data, limit=1: {"package": finding})
    monkeypatch.setattr(
        runner, "minimize", lambda data, reproduces: reproduces(data) and data
    )
    ticks = iter([0.0, 0.0, 0.0, 10_000.0, 10_000.0, 10_000.0])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(ticks))
    assert runner.main(["--count", "1", "--seconds", "1", "--out", str(tmp_path)]) == 1
    assert (tmp_path / "minimized.pptx").read_bytes() == b"input"


def test_every_kind_of_damage_reaches_every_base_deck():
    reached = {
        (runner.KINDS[i % len(runner.KINDS)], runner.base_name(i))
        for i in range(len(runner.KINDS) * len(runner.BASES))
    }
    assert len(reached) == len(runner.KINDS) * len(runner.BASES)
    assert all((runner.CORPUS / name).is_file() for name in runner.BASES)


def test_follow_on_success_requires_both_saved_outputs(tmp_path):
    failed_use = {
        "status": "raised",
        "phase": "use",
        "type": "ValueError",
        "message": "x",
        "then": OK,
    }
    progress = {s: side(package=RAISED, presentation=failed_use) for s in runner.SIDES}
    with pytest.raises(HarnessError, match="saved no output"):
        interpret(progress, output=tmp_path)


def test_candidate_failure_is_reported_when_oracle_never_reached_that_level(tmp_path):
    progress = {
        "oracle": {"active": "package"},
        "candidate": {"active": "presentation", "package": RAISED},
    }
    found = interpret(
        progress, {"oracle": verdict("hang"), "candidate": verdict("error")}, tmp_path
    )
    assert found["presentation"][0] == "candidate crash/hang/memory"


def test_run_case_shares_its_deadline_between_workers(tmp_path, monkeypatch):
    ticks = iter([0.0, 0.0, 3.0])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(runner, "default_python", lambda side: "python")
    monkeypatch.setattr(runner, "source_hash", lambda: "h")
    limits = []

    def run(argv, limit):
        limits.append(limit)
        output = __import__("pathlib").Path(argv[5])
        (output / f"progress-{argv[3]}.json").write_text(
            json.dumps(side(package=RAISED, presentation=RAISED))
        )
        return verdict("ok")

    monkeypatch.setattr(runner.child_watch, "run", run)
    runner.run_case(b"fixture", 5)
    assert limits == [5, 2]


def test_minimizer_uses_only_remaining_budget(tmp_path, monkeypatch):
    quiet(monkeypatch)
    monkeypatch.setattr(
        runner, "mutate", lambda *a, **k: SimpleNamespace(kind="fake", data=b"input")
    )
    finding = ("different exception", {"status": "ok"}, {"status": "raised"}, [])
    limits = []
    monkeypatch.setattr(
        runner,
        "run_case",
        lambda data, limit=1: limits.append(limit) or {"package": finding},
    )
    monkeypatch.setattr(
        runner, "minimize", lambda data, reproduces: reproduces(data) and data
    )
    ticks = iter([0.0, 0.0, 8.5])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(ticks))
    assert runner.main(["--count", "1", "--seconds", "10", "--out", str(tmp_path)]) == 1
    assert limits == [10, 1.5]


def test_runner_to_receipt_acceptance_with_fake_workers(tmp_path, monkeypatch):
    from tests.corpus_mutation.outcomes import require_clean

    quiet(monkeypatch)
    monkeypatch.setattr(runner, "default_python", lambda side: "python")
    monkeypatch.setattr(
        runner, "mutate", lambda *a, **k: SimpleNamespace(kind="fake", data=b"benign")
    )

    def run(argv, limit):
        output = __import__("pathlib").Path(argv[5])
        assert __import__("pathlib").Path(argv[4]).read_bytes() == b"benign"
        (output / f"progress-{argv[3]}.json").write_text(
            json.dumps(side(package=RAISED, presentation=RAISED))
        )
        return verdict("ok")

    monkeypatch.setattr(runner.child_watch, "run", run)
    assert runner.main(["--count", "2", "--out", str(tmp_path)]) == 0
    assert require_clean([tmp_path / "receipt.json"], 2, "hash") == []
