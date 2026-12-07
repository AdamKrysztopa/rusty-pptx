"""scripts/gen_oxml_evidence.py and the `evidence` contracts_gen/oxml.py puts on oxml rows."""

from __future__ import annotations

import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import gen_oxml_evidence as ev
from contracts_gen.common import ContractError
from contracts_gen.oxml import GENERATED_TESTS, add_evidence

SOURCE = '''class A:
    def plain(self):
        return 1

    @property
    def documented(self):
        """One
        two.
        """
        x = 1
        return x

    def stub(self):
        """Only a docstring."""
'''


def test_a_body_is_the_lines_after_the_def_and_the_docstring():
    assert ev.body_lines(SOURCE) == {
        2: range(3, 4),
        6: range(10, 12),
        13: range(14, 15),
    }


def test_a_member_whose_def_line_alone_ran_is_not_reached():
    bodies = {"A.plain": ("pptx/a.py", range(3, 4))}
    assert ev.reached(bodies, {"pptx/a.py": {2}}) == set()
    assert ev.reached(bodies, {"pptx/b.py": {3}}) == set()
    assert ev.reached(bodies, {"pptx/a.py": {3}}) == {"A.plain"}


def test_oxml_files_are_cited_before_other_files():
    by_file = {
        "tests/oracle/scenarios/test_oxml_x.py": {"a"},
        "tests/oracle/scenarios/test_slide.py": {"a", "b"},
    }
    assert ev.citations(by_file) == {
        "a": ["tests/oracle/scenarios/test_oxml_x.py"],
        "b": ["tests/oracle/scenarios/test_slide.py"],
    }


def test_a_citation_that_no_longer_runs_its_member_is_stale():
    cited = {"a": ["f.py"], "b": ["f.py", "g.py"]}
    assert ev.stale(cited, {"f.py": {"a", "b"}, "g.py": {"b"}}) == []
    assert ev.stale(cited, {"f.py": {"a", "b"}, "g.py": set()}) == [
        "b: g.py does not run it"
    ]


def rows():
    return [
        {"id": "m.CT_Base", "kind": "element", "tags": [], "mro": ["m.CT_Base"]},
        {
            "id": "m.CT_A",
            "kind": "element",
            "tags": ["a:a"],
            "mro": ["m.CT_A", "m.CT_Base"],
        },
        {"id": "m.CT_Lost", "kind": "element", "tags": [], "mro": ["m.CT_Lost"]},
        {"id": "m.CT_Base.val", "kind": "attribute"},
        {"id": "m.CT_A.kid", "kind": "child"},
        {"id": "m.CT_Lost.val", "kind": "attribute"},
        {"id": "m.CT_A.run", "kind": "hand"},
        {"id": "m.CT_A.idle", "kind": "hand"},
    ]


def test_a_generated_row_is_cited_only_where_a_registered_class_has_it():
    got = rows()
    add_evidence(got, {"m.CT_A.run": ["s.py"]})
    by = {r["id"]: r["evidence"] for r in got}
    assert by == {
        "m.CT_Base": [GENERATED_TESTS["element"]],
        "m.CT_A": [GENERATED_TESTS["element"]],
        "m.CT_Lost": [],
        "m.CT_Base.val": [GENERATED_TESTS["attribute"]],
        "m.CT_A.kid": [GENERATED_TESTS["child"]],
        "m.CT_Lost.val": [],
        "m.CT_A.run": ["s.py"],
        "m.CT_A.idle": [],
    }


@pytest.mark.parametrize("key", ["m.CT_A.kid", "m.CT_A.gone"])
def test_a_citation_names_a_hand_row(key):
    with pytest.raises(ContractError, match=key):
        add_evidence(rows(), {key: ["s.py"]})


def test_every_cited_scenario_file_exists():
    ledger = json.loads((REPO / "contracts" / "oxml.json").read_text("utf-8"))["rows"]
    hand = {r["id"] for r in ledger if r["kind"] == "hand"}
    cited = ev.load_citations()
    assert cited and set(cited) <= hand
    assert all((REPO / p).is_file() for paths in cited.values() for p in paths)


FAKE_HARNESS = """
class Facade:
    def __init__(self):
        self.results = []

    def record(self, label, value):
        self.results.append({"label": label, "value": value})
        return value
"""

FAKE_LIBRARY = """
def asserted():
    return 1


def discarded():
    return 2


class Thing:
    state = 0


def mutate(thing):
    thing.state = 3


def trailing():
    return 4
"""

FAKE_SCENARIO = """
import lib


def scn_probe(m):
    x = lib.asserted()
    m.record("first", x)
    lib.discarded()
    m.record("unrelated", 0)
    obj = lib.Thing()
    lib.mutate(obj)
    m.record("state", obj.state)
    lib.trailing()
"""

FAKE_RUN = """
import sys

import coverage

windows, data, library, scripts, root = sys.argv[1:]
sys.path[:0] = [scripts, root]
cov = coverage.Coverage(data_file=data, include=[library])
cov.start()
import oxml_evidence_windows
from tests.oracle.harness import Facade
from tests.oracle.scenarios import scenario_file

m = Facade()
scenario_file.scn_probe(m)
cov.stop()
cov.save()
"""


def body_lines(source: str, name: str) -> set[int]:
    import ast

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return {n.lineno for n in node.body}
    raise LookupError(name)


@pytest.mark.skipif(
    not hasattr(sys, "monitoring"),
    reason="the line recorder is built on sys.monitoring, which CPython 3.12 added",
)
def test_a_line_counts_only_when_a_recorded_result_depends_on_its_statement(tmp_path):
    """OPC-10: a call whose result nothing recorded reads, however close a record follows,
    shows no observation of it; a call a recorded value is built from or passed through does."""
    import os
    import subprocess

    import coverage

    root = tmp_path / "pkg"
    scenarios = root / "tests" / "oracle" / "scenarios"
    scenarios.mkdir(parents=True)
    for init in (
        root / "tests" / "__init__.py",
        root / "tests" / "oracle" / "__init__.py",
        scenarios / "__init__.py",
    ):
        init.write_text("")
    (root / "tests" / "oracle" / "harness.py").write_text(FAKE_HARNESS)
    (scenarios / "scenario_file.py").write_text(FAKE_SCENARIO)
    (root / "lib.py").write_text(FAKE_LIBRARY)
    (tmp_path / "run.py").write_text(FAKE_RUN)
    windows = tmp_path / "windows"
    windows.mkdir()
    data = tmp_path / "run.cov"
    subprocess.run(
        [
            sys.executable,
            "-I",
            str(tmp_path / "run.py"),
            str(windows),
            str(data),
            str(root / "lib.py"),
            str(REPO / "scripts"),
            str(root),
        ],
        env={**os.environ, "RUSTY_EVIDENCE_WINDOWS": str(windows)},
        check=True,
        cwd=tmp_path,
    )
    read = coverage.CoverageData(basename=str(data))
    read.read()
    measured = ev.measured_lines(read, ev.closed_windows(windows))
    (lines,) = measured.values()
    reached = {
        name
        for name in ("asserted", "discarded", "mutate", "trailing")
        if lines & body_lines(FAKE_LIBRARY, name)
    }
    assert reached == {"asserted", "mutate"}
