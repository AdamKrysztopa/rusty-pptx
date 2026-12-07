"""DIV-102 waives only measured cells and outcome pairs, never crashes."""

import re

from scripts.gen_divergences import REGISTER_DIR, REPO, parse_entry
from tests.crash import runner
from tests.crash.runner import CellResult, CellVerdict
from tests.crash.targets import TARGETS, Target
from tests.crash.test_runner import CELL, REGISTRY, run_fake, side

RETURNED = "drive:returned"
RECURSION = "drive:RecursionError"


def depth(n):
    return f"first failing depth {n}"


FOUR = {
    ("action-parents", "3.14", "deep10000/direct/10000"): (RETURNED, RECURSION),
    ("action-parents", "3.14", "depth"): (depth(1012), depth(995)),
    ("chart-categories", "3.14", "deep10000/direct/10000"): (
        "drive:returned,RecursionError,RecursionError,RecursionError",
        "drive:RecursionError,RecursionError,RecursionError,RecursionError",
    ),
    ("placeholder-inheritance", "3.14", "deep10000/direct/100000"): (
        RECURSION,
        RETURNED,
    ),
}


def waived_by_div_102():
    found = {}
    for target in TARGETS.values():
        for key, (div, oracle, candidate) in target.waivers.items():
            if div != "DIV-102":
                continue
            python, bar, cell = key.partition("|")
            assert bar and python == "3.14", (target.id, key)
            assert "*" not in cell and "?" not in cell and "[" not in cell, (
                target.id,
                key,
            )
            found[(target.id, python, cell)] = (oracle, candidate)
    return found


def test_div_102_waives_exactly_the_four_measured_cells():  # the name is DIV-102's evidence key
    assert waived_by_div_102() == FOUR
    for target_id, python, cell in FOUR:
        names = {
            f"{c['shape']}/{c['via']}/{c['limit']}" for c in TARGETS[target_id].cells()
        }
        assert cell == "depth" or cell in names, (target_id, cell)


def test_div_102_documents_only_the_interpreters_with_live_waivers():
    path = REPO / REGISTER_DIR / "DIV-102.toml"
    entry = parse_entry(path.read_text("utf-8"), path.name)
    interpreters = {python for _, python, _ in waived_by_div_102()}
    assert set(re.findall(r"\b3\.\d+\b", entry["scope"])) == interpreters
    assert set(re.findall(r"\b3\.\d+\b", entry["delta"])) == interpreters | {"3.13"}


def test_div_102_covers_only_its_interpreter_cell_and_pair():
    t = TARGETS["action-parents"]
    cell = "deep10000/direct/10000"
    assert runner.waiver_for(t, cell, "3.14", RETURNED, RECURSION) == "DIV-102"
    assert runner.waiver_for(t, cell, "3.13", RETURNED, RECURSION) == ""
    assert runner.waiver_for(t, cell, "3.9", RETURNED, RECURSION) == ""
    assert (
        runner.waiver_for(t, "deep10000/direct/100000", "3.14", RETURNED, RECURSION)
        == ""
    )
    assert runner.waiver_for(t, "depth", "3.14", depth(1012), depth(995)) == "DIV-102"
    assert runner.waiver_for(t, "depth", "3.14", depth(1012), depth(50)) == ""
    assert (
        runner.waiver_for(t, "depth", "3.14", depth(1012), "first failing depth None")
        == ""
    )
    assert runner.waiver_for(t, "depth", "checkout", depth(1012), depth(995)) == ""


def test_div_102_does_not_cover_an_unrelated_outcome_of_a_waived_cell():
    t = TARGETS["action-parents"]
    cell = "deep10000/direct/10000"
    assert runner.waiver_for(t, cell, "3.14", RETURNED, "drive:AttributeError") == ""
    assert runner.waiver_for(t, cell, "3.14", RETURNED, "build:RecursionError") == ""
    assert runner.waiver_for(t, cell, "3.14", RECURSION, RETURNED) == ""


def test_the_older_waivers_cover_the_pair_their_divergence_describes():
    place = TARGETS["placeholder-inheritance"]
    assert (
        runner.waiver_for(place, "depth", "checkout", depth(330), depth(333))
        == "DIV-096"
    )
    assert runner.waiver_for(place, "depth", "3.9", depth(247), depth(328)) == ""
    assert runner.waiver_for(place, "depth", "checkout", depth(330), depth(10000)) == ""
    table = TARGETS["table-iterators"]
    cells = (
        "deep3000/class/10000",
        "deep3000/class/100000",
        "deep10000/islice/100000",
    )
    assert {
        key: waiver for key, waiver in table.waivers.items() if waiver[0] == "DIV-100"
    } == {f"3.9|{cell}": ("DIV-100", RETURNED, RECURSION) for cell in cells}
    for cell in cells:
        assert runner.waiver_for(table, cell, "3.9", RETURNED, RECURSION) == "DIV-100"
        assert runner.waiver_for(table, cell, "3.13", RETURNED, RECURSION) == ""
        assert runner.waiver_for(table, cell, "3.9", RECURSION, RETURNED) == ""
        assert (
            runner.waiver_for(table, cell, "3.9", RETURNED, "drive:SystemError") == ""
        )


def test_a_waived_cell_whose_outcomes_differ_from_the_waivers_pair_stays_red():
    report = run_fake("fake-waived", "crashlib_ok", "crashlib_value", depth=False)
    assert [(v.verdict, v.waived) for v in report.verdicts] == [("family", "")]
    assert [v.cell for v in report.red] == ["deep3000/direct/default"]


CRASHES = (
    ("crashlib_segv", "crash"),
    ("crashlib_sleep", "hang"),
    ("crashlib_alloc", "memory"),
)


def test_div_102_never_waives_a_crash_a_hang_or_a_memory_verdict(monkeypatch):
    """Through run_target: each waiver's pair is the very outcome the candidate showed."""
    registry = __import__(REGISTRY, fromlist=["TARGETS"])
    monkeypatch.setattr(runner, "RSS_LIMIT_MB", 50)
    oracle = runner.run_cell(side("crashlib_ok"), "fake", CELL, REGISTRY, 1, 50)
    base = registry.TARGETS["fake"]
    for candidate, verdict in CRASHES:
        shown = runner.run_cell(side(candidate), "fake", CELL, REGISTRY, 1, 50)
        assert shown.status != "ok", candidate
        waiving = Target(
            id="fake",
            rows=(),
            sites=(),
            build=base.build,
            drive=base.drive,
            shapes=base.shapes,
            limits=base.limits,
            omit=base.omit,
            waivers={
                "deep3000/direct/default": ("DIV-102", oracle.shown(), shown.shown())
            },
        )
        report = runner.run_target(
            waiving,
            side("crashlib_ok"),
            side(candidate),
            registry=REGISTRY,
            depth=False,
            timeout=1,
        )
        assert [(v.verdict, v.waived) for v in report.verdicts] == [(verdict, "")]
        assert [v.cell for v in report.red] == ["deep3000/direct/default"], candidate


def test_only_a_family_verdict_can_be_waived_by_a_cell_verdict():
    for verdict in ("crash", "hang", "memory", "undriven"):
        v = CellVerdict("deep10000/direct/10000", verdict, "o", "c")
        assert v.red, verdict
    family = CellVerdict("deep10000/direct/10000", "family", "o", "c", waived="DIV-102")
    assert not family.red
    assert CellResult("ok", "drive", "RecursionError").shown() == RECURSION


def test_div_282_waives_only_the_measured_table_cell():
    table = TARGETS["table-iterators"]
    matches = [
        (key, pair) for key, pair in table.waivers.items() if pair[0] == "DIV-282"
    ]
    assert matches == [
        ("3.9|deep10000/direct/100000", ("DIV-282", RETURNED, RECURSION))
    ]
    assert (
        runner.waiver_for(table, "deep10000/direct/100000", "3.9", RETURNED, RECURSION)
        == "DIV-282"
    )
    assert (
        runner.waiver_for(table, "deep10000/direct/100000", "3.13", RETURNED, RECURSION)
        == ""
    )
    assert (
        runner.waiver_for(
            table, "deep10000/direct/100000", "3.9", RETURNED, "drive:SystemError"
        )
        == ""
    )
