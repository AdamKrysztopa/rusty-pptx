"""The xlsx templates and expected workbooks are current for the pinned oracle."""

from __future__ import annotations

import copy
import importlib.util
import json
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("script", ["gen_xlsx_templates.py", "gen_xlsx_expected.py"])
def test_generated_files_are_current(script):
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / script), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr


def load_script():
    spec = importlib.util.spec_from_file_location(
        "gen_xlsx_expected", REPO / "scripts" / "gen_xlsx_expected.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stored_cases():
    path = REPO / "tests" / "fixtures" / "xlsx" / "cases.json"
    return json.loads(path.read_text("utf-8"))["cases"]


def reworded(cases):
    text = json.dumps(cases).replace("or a real number, not", "or a number, not")
    assert text != json.dumps(cases)
    return json.loads(text)


def test_the_golden_check_pins_the_stored_wording_exactly():
    script = load_script()
    stored = stored_cases()
    assert script.same_cases(stored, copy.deepcopy(stored), translate=False)
    assert not script.same_cases(
        reworded(stored), copy.deepcopy(stored), translate=False
    )
    assert not script.same_cases(
        reworded(stored), copy.deepcopy(stored), translate=True
    )


def test_only_the_fresh_cases_of_cpython_3_9_are_translated():
    script = load_script()
    stored = stored_cases()
    assert script.same_cases(stored, reworded(stored), translate=True)
    assert not script.same_cases(stored, reworded(stored), translate=False)


def test_check_fails_on_a_stored_case_with_the_older_wording(
    tmp_path, monkeypatch, capsys
):
    script = load_script()
    fixtures = tmp_path / "xlsx"
    fixtures.mkdir()
    for path in (REPO / "tests" / "fixtures" / "xlsx").iterdir():
        (fixtures / path.name).write_bytes(path.read_bytes())
    cases = fixtures / "cases.json"
    cases.write_text(
        cases.read_text("utf-8").replace("or a real number, not", "or a number, not"),
        "utf-8",
    )
    monkeypatch.setattr(script, "OUT", fixtures)
    monkeypatch.setattr(sys, "argv", ["gen_xlsx_expected.py", "--check"])
    assert script.main() == 1
    assert "stale: cases.json" in capsys.readouterr().err
