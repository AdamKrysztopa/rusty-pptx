"""The owned expected-red list is strict both ways and names real cells."""

import pytest

from tests.crash import expected
from tests.crash.runner import CellVerdict, TargetReport
from tests.crash.targets import TARGETS


def report(*cells):
    r = TargetReport("table-iterators")
    r.verdicts = [CellVerdict(c, v, "o", "c") for c, v in cells]
    return r


def entry(
    cell="reentrant/direct/default", verdict="family", python="3.9", owner="T13j"
):
    return {
        "target": "table-iterators",
        "python": python,
        "cell": cell,
        "verdict": verdict,
        "owner": owner,
        "reason": "r",
    }


def test_a_listed_cell_failing_as_listed_is_owned_and_not_red():
    r = report(
        ("reentrant/direct/default", "family"), ("deep3000/direct/default", "ok")
    )
    assert expected.apply(r, "3.9", [entry()]) == []
    assert [v.owned for v in r.verdicts] == ["T13j", ""]
    assert r.red == []


def test_an_unlisted_red_cell_stays_red():
    r = report(
        ("reentrant/direct/default", "family"), ("deep3000/direct/10000", "crash")
    )
    expected.apply(r, "3.9", [entry()])
    assert [v.cell for v in r.red] == ["deep3000/direct/10000"]


def test_a_listed_cell_that_now_agrees_fails_the_gate():
    r = report(("reentrant/direct/default", "ok"))
    problems = expected.apply(r, "3.9", [entry()])
    assert len(problems) == 1 and "now agrees; delete the entry" in problems[0]
    assert expected.apply(report(), "3.9", [entry()])[0].endswith("delete the entry")


def test_a_listed_cell_that_fails_another_way_is_red_and_reported():
    r = report(("reentrant/direct/default", "crash"))
    problems = expected.apply(r, "3.9", [entry()])
    assert "listed as family" in problems[0] and "now crash" in problems[0]
    assert [v.cell for v in r.red] == ["reentrant/direct/default"]


def test_an_entry_for_another_interpreter_or_target_is_ignored():
    r = report(("reentrant/direct/default", "ok"))
    assert expected.apply(r, "3.14", [entry()]) == []
    other = entry()
    other["target"] = "action-parents"
    assert expected.apply(r, "3.9", [other]) == []


def test_malformed_entries_are_refused(tmp_path):
    path = tmp_path / "e.toml"
    path.write_text('[[expected]]\ntarget = "x"\n')
    with pytest.raises(ValueError, match="an entry has keys"):
        expected.load(path)
    row = '[[expected]]\ntarget="t"\npython="3.9"\ncell="c"\nverdict="family"\nowner="%s"\nreason="%s"\n'
    path.write_text(row % ("not-a-task", "r"))
    with pytest.raises(ValueError, match="owner a task id"):
        expected.load(path)
    path.write_text(row % ("T13j", " "))
    with pytest.raises(ValueError, match="no reason"):
        expected.load(path)
    path.write_text((row % ("T13j", "r")) * 2)
    with pytest.raises(ValueError, match="listed twice"):
        expected.load(path)


def test_the_committed_list_names_real_targets_and_cells():
    names = {
        t.id: {f"{c['shape']}/{c['via']}/{c['limit']}" for c in t.cells()}
        | {"depth/direct/default"}
        for t in TARGETS.values()
    }
    for e in expected.load():
        assert e["target"] in names, e
        assert e["cell"] in names[e["target"]], e
        assert e["python"] in ("checkout", "3.9", "3.14"), e


def test_no_3_9_depth_gap_is_owned_any_more():
    """T13l models each entry form's cost before CPython 3.12, so the first failing depth of the
    placeholder chain (247) and of the table iterators (988) is python-pptx's on 3.9."""
    assert [
        e for e in expected.load() if (e["python"], e["verdict"]) == ("3.9", "depth")
    ] == []
