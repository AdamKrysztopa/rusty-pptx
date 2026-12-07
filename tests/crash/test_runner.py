"""The crash-matrix runner fires: each verdict is planted on a synthetic library."""

import json
import pathlib
import subprocess
import sys
import time

import pytest

from tests.crash import runner
from tests.crash.runner import CellResult, Side
from tests.crash.targets import TARGETS as REAL

FAKES = str(pathlib.Path(__file__).resolve().with_name("fakes"))
REGISTRY = "tests.crash.fake_targets"
CELL = {"shape": "deep3000", "via": "direct", "limit": "default"}
DEEP = "deep3000/direct/default"
WIDE = "wide/direct/default"


def side(lib):
    return Side(lib, sys.executable, lib, extra_path=(FAKES,))


def judge(oracle, candidate, timeout=60):
    o = runner.run_cell(side(oracle), "fake", CELL, REGISTRY, timeout)
    c = runner.run_cell(side(candidate), "fake", CELL, REGISTRY, timeout)
    return runner.verdict(o, c), o, c


def test_agreeing_libraries_are_ok():
    assert judge("crashlib_ok", "crashlib_ok")[0] == "ok"


def test_a_sigsegv_in_the_candidate_is_a_crash():
    verdict, oracle, candidate = judge("crashlib_ok", "crashlib_segv")
    assert verdict == "crash" and oracle.status == "ok"
    expected = "access violation" if sys.platform == "win32" else "signal 11"
    assert expected in candidate.note, candidate.note


def test_the_segv_fixture_faults_outside_ctypes_call_protection_on_windows(
    monkeypatch,
):
    """ctypes turns an access violation inside a foreign call into OSError on Windows, which the
    child reports as an ordinary outcome; the fault has to happen on a thread ctypes does not guard."""
    import ctypes
    import importlib
    from unittest import mock

    kernel32 = mock.MagicMock()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        ctypes, "windll", mock.MagicMock(kernel32=kernel32), raising=False
    )
    monkeypatch.setattr(
        ctypes,
        "string_at",
        lambda *a: pytest.fail("string_at(0) is caught as OSError on Windows"),
    )
    monkeypatch.syspath_prepend(FAKES)
    sys.modules.pop("crashlib_segv", None)
    importlib.import_module("crashlib_segv").walk(1)
    (start,) = [c for c in kernel32.CreateThread.call_args_list]
    assert start.args[2] is None, start
    kernel32.WaitForSingleObject.assert_called_once()
    sys.modules.pop("crashlib_segv", None)


def test_a_candidate_that_passes_the_rss_limit_is_killed_as_memory():
    o = runner.run_cell(side("crashlib_ok"), "fake", CELL, REGISTRY, 60, 50)
    c = runner.run_cell(side("crashlib_alloc"), "fake", CELL, REGISTRY, 60, 50)
    assert (o.status, c.status) == ("ok", "memory")
    assert runner.verdict(o, c) == "memory"
    assert "50 MiB" in c.note
    unlimited = runner.run_cell(
        side("crashlib_alloc"), "fake", CELL, REGISTRY, 60, 4096
    )
    assert unlimited.status == "ok"


@pytest.mark.parametrize(
    ("code", "platform", "text"),
    [
        (-11, "linux", "signal 11"),
        (-6, "darwin", "signal 6"),
        (3, "linux", "exit 3"),
        (0xC0000005, "win32", "access violation"),
        (0xC00000FD, "win32", "stack overflow"),
        (0xC0000409, "win32", "0xC0000409"),
        (0xC0000999, "win32", "0xC0000999"),
        (11, "win32", "exit 11"),
        (-1073741819, "win32", "access violation"),
    ],
)
def test_exit_codes_are_named_the_way_each_platform_reports_a_crash(
    code, platform, text
):
    assert text in runner.exit_note(code, platform)


def test_a_ps_that_answers_nothing_is_no_resident_size(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)
    monkeypatch.setattr(
        runner.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 1, stdout="", stderr=""),
    )
    assert runner.rss_mb(12345) is None


def test_a_watchdog_that_cannot_read_the_resident_size_kills_the_child(monkeypatch):
    monkeypatch.setattr(runner, "rss_mb", lambda pid: None)
    started = time.monotonic()
    result = runner.run_cell(side("crashlib_sleep"), "fake", CELL, REGISTRY, 20, 4096)
    assert result.status == "unmeasured" and "cannot read" in result.note, result
    assert time.monotonic() - started < 15


@pytest.mark.parametrize("unreadable", ["oracle", "candidate"])
def test_an_unreadable_resident_size_on_either_side_is_a_red_cell(
    unreadable, monkeypatch
):
    real = runner.run_child

    def run_child(argv, timeout, limit):
        spec = json.loads(argv[-1])
        if (
            spec["extra_path"][-1] == unreadable
            and spec["cell"]["shape"] == "deep10000"
        ):
            return 0, "", "", "watchdog"
        return real(argv, timeout, limit)

    monkeypatch.setattr(runner, "run_child", run_child)

    def tagged(who):
        return Side(who, sys.executable, "crashlib_ok", extra_path=(FAKES, who))

    report = runner.run_target(
        runner_target("fake-deep2"),
        tagged("oracle"),
        tagged("candidate"),
        registry=REGISTRY,
        depth=False,
    )
    red = [(v.cell, v.verdict) for v in report.red]
    assert red == [("deep10000/direct/default", "unmeasured")], report.verdicts


def test_an_unreadable_oracle_measurement_is_not_an_oracle_note():
    unread = CellResult("unmeasured", note="cannot read the child's resident size")
    drove = CellResult("ok", "drive", "ok")
    assert runner.verdict(unread, drove) == "unmeasured"
    assert runner.verdict(drove, unread) == "unmeasured"
    assert "unmeasured" in runner.FAILING


def test_a_watchdog_still_lets_a_quick_child_finish_when_ps_answers_late(monkeypatch):
    monkeypatch.setattr(runner, "rss_mb", lambda pid: 1.0)
    result = runner.run_cell(side("crashlib_ok"), "fake", CELL, REGISTRY, 20, 4096)
    assert result.status == "ok"


def test_a_candidate_that_outlasts_the_timeout_is_a_hang():
    assert judge("crashlib_ok", "crashlib_sleep", timeout=1)[0] == "hang"


def test_a_different_exception_family_is_reported():
    assert judge("crashlib_recursion", "crashlib_value")[0] == "family"
    assert judge("crashlib_value", "crashlib_ok")[0] == "family"


def test_the_oracle_failing_is_a_note_not_a_verdict_on_the_candidate():
    assert judge("crashlib_segv", "crashlib_ok")[0] == "oracle-crash"
    assert judge("crashlib_segv", "crashlib_segv")[0] == "crash"


def run_fake(target, oracle, candidate, **kw):
    return runner.run_target(
        runner_target(target), side(oracle), side(candidate), registry=REGISTRY, **kw
    )


def runner_target(name):
    import importlib

    return importlib.import_module(REGISTRY).TARGETS[name]


def test_a_crash_in_a_target_run_is_red():
    report = run_fake("fake", "crashlib_ok", "crashlib_segv", depth=False)
    assert [v.verdict for v in report.red] == ["crash"]


def test_a_target_with_zero_cells_is_an_error():
    with pytest.raises(ValueError, match="zero cells"):
        run_fake("fake-no-cells", "crashlib_ok", "crashlib_ok")


def test_a_target_python_pptx_never_reached_is_an_error():
    with pytest.raises(ValueError, match="never reached"):
        run_fake("fake", "crashlib_segv", "crashlib_ok", depth=False)


def test_a_waived_family_difference_is_not_red():
    report = run_fake(
        "fake-waived", "crashlib_recursion", "crashlib_value", depth=False
    )
    assert [(v.verdict, v.waived) for v in report.verdicts] == [("family", "DIV-001")]
    assert report.red == []


def test_first_failing_depth_is_compared():
    report = run_fake("fake", "crashlib_depth1", "crashlib_depth2")
    assert report.depth == (1000, 2000)
    assert [v.verdict for v in report.red] == ["depth"]
    agreeing = run_fake("fake", "crashlib_depth1", "crashlib_depth1")
    assert agreeing.depth == (1000, 1000) and agreeing.red == []


def test_a_candidate_crash_beyond_the_recursion_threshold_is_a_red_crash_cell():
    report = run_fake("fake", "crashlib_depth1", "crashlib_deepcrash")
    assert report.depth == (1000, 1000)
    crashes = [v for v in report.red if v.verdict == "crash"]
    assert [v.cell for v in crashes] == ["depth/candidate/deep60000"], report.verdicts


def test_a_candidate_crash_at_a_probed_depth_is_red_even_when_the_depth_verdict_is_waived():
    report = run_fake("fake-depth-waived", "crashlib_depth2", "crashlib_crash1500")
    depth = [v for v in report.verdicts if v.verdict == "depth"]
    assert [v.waived for v in depth] == ["DIV-096"]
    assert sorted((v.verdict, v.cell) for v in report.red) == [
        ("crash", "deep3000/direct/default"),
        ("crash", "depth/candidate/deep1500"),
    ]


def test_an_oracle_crash_at_a_probed_depth_is_red_too():
    report = run_fake("fake", "crashlib_deepcrash", "crashlib_depth1")
    assert [(v.verdict, v.cell) for v in report.red] == [
        ("crash", "depth/oracle/deep60000")
    ]


def test_a_hang_or_memory_failure_at_a_probed_depth_is_red(monkeypatch):
    real = runner.run_cell

    def fail_deep(side_, target, cell, registry=runner.REGISTRY, timeout=60, rss=None):
        if cell["shape"] == "deep60000" and side_.label == "crashlib_ok":
            return CellResult("timeout", note="no answer in 60 s")
        if cell["shape"] == "deep60000" and side_.label == "crashlib_depth1":
            return CellResult("memory", note="resident size passed 4096 MiB")
        return real(side_, target, cell, registry, timeout, rss)

    monkeypatch.setattr(runner, "run_cell", fail_deep)
    report = run_fake("fake", "crashlib_ok", "crashlib_depth1")
    failed = [v for v in report.red if v.cell != "depth/direct/default"]
    assert sorted(
        (v.verdict, v.cell) for v in failed if v.cell.startswith("depth/")
    ) == [
        ("hang", "depth/oracle/deep60000"),
        ("memory", "depth/candidate/deep60000"),
    ]


def test_a_cell_python_pptx_never_drives_is_red_unless_the_target_lists_it():
    report = run_fake("fake-two", "crashlib_ok", "crashlib_ok", depth=False)
    assert [(v.verdict, v.cell) for v in report.red] == [("undriven", WIDE)]
    assert report.drove == 1


def test_a_build_only_cell_with_a_reason_is_not_red():
    report = run_fake("fake-two-listed", "crashlib_ok", "crashlib_ok", depth=False)
    assert report.red == []
    assert {v.cell: v.verdict for v in report.verdicts} == {
        WIDE: "build-only",
        DEEP: "ok",
    }


def test_a_listed_build_only_cell_that_drives_is_red_until_the_entry_goes():
    report = run_fake("fake-two-stale", "crashlib_ok", "crashlib_ok", depth=False)
    assert [(v.verdict, v.cell) for v in report.red] == [("build-only-stale", DEEP)]


def test_a_build_only_entry_for_no_cell_is_an_error():
    with pytest.raises(ValueError, match="build_only"):
        run_fake("fake-two-unknown", "crashlib_ok", "crashlib_ok", depth=False)


def test_a_target_omits_a_battery_member_only_with_a_reason():
    from tests.crash.targets import Target

    bare = Target(id="x", rows=(), sites=(), build=None, drive=None, shapes=("wide",))
    with pytest.raises(ValueError, match="neither run nor omitted"):
        bare.cells()


def test_every_real_target_has_cells_and_names_ledger_rows():
    import json

    ledger = set()
    for name in ("public.json", "oxml.json"):
        data = json.loads((runner.REPO / "contracts" / name).read_text("utf-8"))
        ledger |= {r["id"] for r in data["rows"]}
    assert REAL, "no targets registered"
    for target in REAL.values():
        assert target.cells(), target.id
        assert target.rows, f"{target.id} names no ledger row"
        assert set(target.rows) <= ledger, sorted(set(target.rows) - ledger)


def test_every_waiver_names_a_registered_divergence_a_cell_it_covers_and_an_outcome_pair():
    import fnmatch

    registered = {
        p.stem for p in (runner.REPO / "contracts" / "divergences").glob("DIV-*.toml")
    }
    for target in REAL.values():
        names = [f"{c['shape']}/{c['via']}/{c['limit']}" for c in target.cells()]
        for pattern, (div, oracle, candidate) in target.waivers.items():
            assert div in registered, (target.id, div)
            assert oracle and candidate and oracle != candidate, (target.id, pattern)
            cell = pattern.partition("|")[2] or pattern
            assert cell == "depth" or any(
                fnmatch.fnmatchcase(n, cell) for n in names
            ), (target.id, pattern)


def test_a_waiver_covers_a_family_difference_by_glob_only_with_its_outcome_pair():
    from tests.crash.targets import Target

    pair = ("DIV-100", "drive:returned", "drive:RecursionError")
    target = Target(
        id="t",
        rows=(),
        sites=(),
        build=None,
        drive=None,
        waivers={"deep*/generator/*": pair},
    )
    got = ("drive:returned", "drive:RecursionError")
    assert (
        runner.waiver(target, "deep3000/generator/10000", "checkout", *got) == "DIV-100"
    )
    assert runner.waiver(target, "deep3000/direct/10000", "checkout", *got) == ""
    assert runner.waiver(target, "reentrant/generator/default", "checkout", *got) == ""
    other = ("drive:returned", "drive:SystemError")
    assert runner.waiver(target, "deep3000/generator/10000", "checkout", *other) == ""


def test_cell_result_text():
    assert CellResult("ok", "drive", "RecursionError").shown() == "drive:RecursionError"
