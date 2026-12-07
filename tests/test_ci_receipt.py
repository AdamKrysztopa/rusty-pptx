"""The CI receipt reader and the gate rule over it fire: each planted failure is a red step."""

import json
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import ci_receipt as cr

FIXTURES = REPO / "tests" / "fixtures" / "ci_receipt"
WORKFLOW = (REPO / cr.WORKFLOW).read_text("utf-8")


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "t@example.com")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text(WORKFLOW)
    (tmp_path / "contracts").mkdir()
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def fixture_receipt(root, jobs_file):
    run = subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts" / "ci_receipt.py"),
            f"--root={root}",
            f"--jobs-json={FIXTURES / jobs_file}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return run


def head(root):
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def write_receipt(root, cells, **fields):
    """A receipt as a real CI run leaves it, written field by field so a test can break one."""
    tree = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    receipt = {
        "tree": tree,
        "commit": head(root),
        "head_sha": head(root),
        "provenance": "gh",
        "run": 4242,
        "cells": cells,
        **fields,
    }
    path = root / "target" / "ci" / "receipts" / f"{tree}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(receipt), "utf-8")
    return receipt


def make_receipt(root, jobs_file, **fields):
    """The receipt a real run of the fixture's jobs would leave for the repo's HEAD."""
    jobs = json.loads((FIXTURES / jobs_file).read_text())["jobs"]
    templates = cr.job_names(WORKFLOW)
    cells = [
        {
            "job": cr.job_key(j["name"], templates),
            "cell": j["name"],
            "status": cr.status_of(j.get("conclusion")),
            "conclusion": j.get("conclusion"),
            "url": "",
        }
        for j in jobs
    ]
    return write_receipt(root, cells, **fields)


def ledger(root, *entries):
    body = "".join(
        f'[[unproven]]\njob = "{j}"\ncell = "{c}"\nconclusion = "{k}"\nreason = "r"\ndue = "{d}"\n\n'
        for j, c, k, d in entries
    )
    (root / "contracts" / "ci-unproven.toml").write_text(body)


def test_every_job_of_the_workflow_is_named_and_every_cell_of_a_real_run_maps_to_one():
    templates = cr.job_names(WORKFLOW)
    assert set(templates) == {
        "rust",
        "python",
        "opc-zipfile",
        "opc-zstd-bmi2",
        "scenarios",
        "validity",
    }
    data = json.loads((FIXTURES / "run_red.json").read_text())
    keys = {cr.job_key(j["name"], templates) for j in data["jobs"]}
    assert keys == set(templates)


def test_a_failing_cell_makes_a_failing_receipt_and_a_green_run_a_passing_one(repo):
    red = fixture_receipt(repo, "run_red.json")
    assert red.returncode == 1, red.stderr
    assert "7/14 cells pass, 7 fail" in red.stdout.splitlines()[-1]
    green = fixture_receipt(repo, "run_green.json")
    assert green.returncode == 0 and "14/14 cells pass, 0 fail" in green.stdout


def test_an_empty_run_or_an_unnamed_job_is_no_receipt_at_all(repo):
    for name, fragment in (
        ("run_empty.json", "empty receipt"),
        ("run_unmapped.json", "matches 0 jobs"),
    ):
        done = fixture_receipt(repo, name)
        assert done.returncode == 2 and fragment in done.stderr, done.stderr
    assert not (repo / "target").exists()


def gate(repo, jobs=("opc-zipfile",), task="T12"):
    return cr.gate(repo, list(jobs), task, task[:3])


def only_receipt(repo):
    return next((repo / "target" / "ci" / "receipts").glob("*.json"))


def cell(job, name, conclusion="success"):
    return {
        "job": job,
        "cell": name,
        "status": cr.status_of(conclusion),
        "conclusion": conclusion,
        "url": "",
    }


def test_gate_fails_without_a_receipt_for_this_tree(repo):
    ok, message = gate(repo)
    assert not ok and "no CI receipt for tree" in message


def test_gate_fails_on_a_receipt_of_another_tree(repo):
    make_receipt(repo, "run_green.json")
    (repo / "change.txt").write_text("x")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "change")
    ok, message = gate(repo)
    assert not ok and "no CI receipt for tree" in message


def test_gate_fails_on_a_receipt_whose_content_is_not_its_tree(repo):
    make_receipt(repo, "run_green.json")
    path = only_receipt(repo)
    data = json.loads(path.read_text())
    data["tree"] = "0" * 40
    path.write_text(json.dumps(data))
    ok, message = gate(repo)
    assert not ok and "is not a receipt for tree" in message


def test_gate_passes_a_green_receipt_and_names_its_line(repo):
    make_receipt(repo, "run_green.json")
    ok, message = gate(repo, ["opc-zipfile", "opc-zstd-bmi2", "rust"])
    assert ok and "14/14 cells pass" in message


def red_opc_cells(repo):
    return [
        c["cell"]
        for c in json.loads(only_receipt(repo).read_text())["cells"]
        if c["job"] == "opc-zipfile" and c["status"] == "fail"
    ]


def test_gate_fails_a_red_cell_that_has_no_ledger_entry(repo):
    make_receipt(repo, "run_red.json")
    ok, message = gate(repo)
    assert (
        not ok and "opc zipfile differential (CPython 3.10): failure, not in" in message
    )


def test_gate_fails_a_red_cell_whose_entry_is_due_at_this_task(repo):
    make_receipt(repo, "run_red.json")
    ledger(repo, *[("opc-zipfile", c, "failure", "T12") for c in red_opc_cells(repo)])
    ok, message = gate(repo)
    assert not ok and "due at T12" in message


def test_gate_passes_a_red_cell_listed_as_due_elsewhere_and_says_so(repo):
    make_receipt(repo, "run_red.json")
    ledger(repo, *[("opc-zipfile", c, "failure", "T29b") for c in red_opc_cells(repo)])
    ok, message = gate(repo)
    assert ok and "unproven, listed" in message and "due T29b" in message


def test_gate_fails_a_job_the_receipt_has_no_cell_of(repo):
    make_receipt(repo, "run_green.json")
    ok, message = gate(repo, ["no-such-job"])
    assert not ok and "not a job of" in message


def test_the_committed_ledger_is_well_formed_and_names_real_cells():
    entries = cr.load_ledger(REPO)
    assert entries, "the seeded ledger is empty"
    expected = cr.expected_cells(WORKFLOW)
    for e in entries:
        assert e["job"] in expected, e
        assert e["cell"] in expected[e["job"]], e
        assert e["conclusion"] in cr.FAIL, e


def test_a_duplicate_ledger_entry_is_refused(repo):
    ledger(
        repo,
        ("python", "python 3.13 (ubuntu-latest)", "failure", "T29b"),
        ("python", "python 3.13 (ubuntu-latest)", "failure", "T29b"),
    )
    with pytest.raises(cr.ReceiptInvalid, match="listed twice"):
        cr.load_ledger(repo)


def test_a_ledger_entry_without_a_conclusion_is_refused(repo):
    (repo / "contracts" / "ci-unproven.toml").write_text(
        '[[unproven]]\njob = "python"\ncell = "python 3.13 (ubuntu-latest)"\n'
        'reason = "r"\ndue = "T29b"\n'
    )
    with pytest.raises(cr.ReceiptInvalid, match="conclusion"):
        cr.load_ledger(repo)


def test_the_matrix_of_every_job_is_expanded_from_the_workflow():
    cells = cr.expected_cells(WORKFLOW)
    assert {job: len(names) for job, names in cells.items()} == {
        "rust": 1,
        "python": 2,
        "opc-zipfile": 8,
        "opc-zstd-bmi2": 1,
        "scenarios": 1,
        "validity": 1,
    }
    assert cells["rust"] == ["rust (ubuntu-latest)"]
    assert "python 3.9 (ubuntu-latest)" in cells["python"]
    assert not any(
        "macos" in n or "windows" in n for names in cells.values() for n in names
    )
    assert not any("3.15" in n for n in cells["opc-zipfile"])
    assert "opc zipfile differential (CPython 3.12.3)" in cells["opc-zipfile"]


def test_the_cells_of_a_real_run_are_exactly_the_expanded_matrix():
    data = json.loads((FIXTURES / "run_green.json").read_text())
    named = sorted(j["name"] for j in data["jobs"])
    expanded = sorted(
        n for names in cr.expected_cells(WORKFLOW).values() for n in names
    )
    assert named == expanded


@pytest.mark.parametrize(
    "matrix",
    [
        "        os: ${{ fromJson(needs.plan.outputs.os) }}\n",
        "        include: ${{ fromJson(needs.plan.outputs.rows) }}\n",
        "        os: [a, [b]]\n",
        "        os: [a\n",
    ],
)
def test_a_matrix_the_reader_cannot_expand_is_refused_never_guessed(matrix):
    workflow = (
        "jobs:\n  a:\n    name: a (${{ matrix.os }})\n    strategy:\n"
        "      matrix:\n" + matrix + "    steps: []\n"
    )
    with pytest.raises(cr.ReceiptInvalid, match="a"):
        cr.expected_cells(workflow)


def _job(strategy: str, name: str = "rust (${{ matrix.os }})") -> str:
    return f"jobs:\n  rust:\n    name: {name}\n{strategy}    steps: []\n"


def test_an_inline_strategy_matrix_is_expanded_not_taken_for_no_matrix():
    workflow = _job("    strategy: {matrix: {os: [ubuntu-latest, windows-latest]}}\n")
    assert cr.expected_cells(workflow) == {
        "rust": ["rust (ubuntu-latest)", "rust (windows-latest)"]
    }


def test_an_inline_matrix_under_a_block_strategy_is_expanded():
    workflow = _job(
        "    strategy:\n      fail-fast: false\n      matrix: {os: [a, b]}\n"
    )
    assert cr.expected_cells(workflow) == {"rust": ["rust (a)", "rust (b)"]}


def test_a_block_list_and_a_quoted_flow_list_expand():
    workflow = (
        "jobs:\n  rust:\n    name: r ${{ matrix.py }} ${{ matrix.os }}\n    strategy:\n"
        "      matrix:\n        py: [\"3.9\", '3.13']\n        os:\n          - a  # first\n          - b\n    steps: []\n"
    )
    assert cr.expected_cells(workflow) == {
        "rust": ["r 3.9 a", "r 3.9 b", "r 3.13 a", "r 3.13 b"]
    }


def test_an_unparseable_workflow_fails_naming_the_problem():
    with pytest.raises(cr.ReceiptInvalid, match="ci.yml"):
        cr.expected_cells("jobs:\n  rust:\n    name: [unclosed\n    steps: []\n")


def test_a_strategy_that_is_an_expression_is_refused_naming_the_job():
    workflow = _job("    strategy: ${{ fromJson(needs.plan.outputs.s) }}\n")
    with pytest.raises(cr.ReceiptInvalid, match="rust"):
        cr.expected_cells(workflow)


def test_exclude_removes_the_matching_combinations():
    workflow = _job(
        "    strategy:\n      matrix:\n        os: [a, b, c]\n        py: ['1', '2']\n"
        "        exclude:\n          - os: b\n          - {os: c, py: '1'}\n",
        "r ${{ matrix.os }} ${{ matrix.py }}",
    )
    assert cr.expected_cells(workflow)["rust"] == ["r a 1", "r a 2", "r c 2"]


def test_include_adds_a_combination_and_extends_the_ones_it_matches():
    workflow = _job(
        "    strategy:\n      matrix:\n        os: [a, b]\n"
        "        include:\n          - os: c\n          - {os: a, extra: x}\n",
    )
    assert cr.expected_cells(workflow)["rust"] == ["rust (a)", "rust (b)", "rust (c)"]


def test_an_include_that_names_a_hidden_axis_the_name_does_not_show_cannot_collide():
    workflow = _job(
        "    strategy:\n      matrix:\n        os: [a]\n"
        "        include:\n          - {os: b, py: '1'}\n          - {os: b, py: '2'}\n",
    )
    with pytest.raises(cr.ReceiptInvalid, match="rust"):
        cr.expected_cells(workflow)


def test_an_include_that_leaves_the_name_with_no_value_is_refused():
    workflow = _job(
        "    strategy:\n      matrix:\n        include:\n          - {os: a}\n"
        "          - {py: '1'}\n",
    )
    with pytest.raises(cr.ReceiptInvalid, match="rust"):
        cr.expected_cells(workflow)


def test_an_include_that_contradicts_no_axis_extends_every_combination():
    workflow = _job(
        "    strategy:\n      matrix:\n        os: [a, b]\n"
        "        include:\n          - {py: '1'}\n",
    )
    assert cr.expected_cells(workflow)["rust"] == ["rust (a)", "rust (b)"]


def test_the_inline_matrix_job_with_one_green_cell_does_not_pass_the_gate(repo):
    inline = _job("    strategy: {matrix: {os: [ubuntu-latest, windows-latest]}}\n")
    (repo / cr.WORKFLOW).write_text(inline)
    git(repo, "commit", "-qam", "inline matrix")
    write_receipt(repo, [cell("rust", "rust (ubuntu-latest)")])
    ok, message = gate(repo, ["rust"], "T22a")
    assert not ok
    assert "rust (windows-latest): missing from the receipt" in message


def test_a_name_with_an_expression_other_than_matrix_is_refused():
    workflow = "jobs:\n  a:\n    name: a (${{ github.ref }})\n    steps: []\n"
    with pytest.raises(cr.ReceiptInvalid, match="cannot expand"):
        cr.expected_cells(workflow)


def test_a_receipt_with_one_python_cell_does_not_pass_the_python_gate(repo):
    write_receipt(repo, [cell("python", "python 3.9 (ubuntu-latest)")])
    ok, message = gate(repo, ["python"], "T22a")
    assert not ok
    assert "python 3.13 (ubuntu-latest): missing from the receipt" in message


def test_a_green_run_that_lost_one_matrix_cell_fails_the_gate(repo):
    make_receipt(repo, "run_green.json")
    path = only_receipt(repo)
    data = json.loads(path.read_text())
    data["cells"] = [
        c for c in data["cells"] if c["cell"] != "python 3.9 (ubuntu-latest)"
    ]
    path.write_text(json.dumps(data))
    ok, message = gate(repo, ["python"], "T22")
    assert not ok and "python 3.9 (ubuntu-latest): missing from the receipt" in message


def test_a_receipt_cell_outside_the_matrix_fails_the_gate(repo):
    make_receipt(repo, "run_green.json")
    path = only_receipt(repo)
    data = json.loads(path.read_text())
    data["cells"].append(cell("rust", "rust (plan9)"))
    path.write_text(json.dumps(data))
    ok, message = gate(repo, ["rust"], "T22a")
    assert not ok and "rust (plan9)" in message and "not a cell" in message


def test_a_jobs_json_receipt_is_a_fixture_and_the_gate_refuses_it(repo):
    done = fixture_receipt(repo, "run_green.json")
    assert done.returncode == 0, done.stderr
    assert json.loads(only_receipt(repo).read_text())["provenance"] == "fixture"
    ok, message = gate(repo, ["opc-zipfile", "rust"])
    assert not ok and "fixture" in message


def test_saved_jobs_of_an_older_commit_do_not_become_evidence_for_a_newer_one(repo):
    assert fixture_receipt(repo, "run_green.json").returncode == 0
    (repo / "change.txt").write_text("x")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "newer")
    assert fixture_receipt(repo, "run_green.json").returncode == 0
    ok, message = gate(repo, ["rust"], "T22a")
    assert not ok and "fixture" in message


def test_a_receipt_of_a_run_on_another_commit_fails_the_gate(repo):
    make_receipt(repo, "run_green.json", head_sha="f" * 40)
    ok, message = gate(repo, ["rust"], "T22a")
    assert not ok and "head" in message and "f" * 12 in message


@pytest.mark.parametrize("field", ["head_sha", "provenance", "run"])
def test_a_receipt_missing_its_provenance_fields_fails_the_gate(repo, field):
    make_receipt(repo, "run_green.json")
    path = only_receipt(repo)
    data = json.loads(path.read_text())
    del data[field]
    path.write_text(json.dumps(data))
    ok, message = gate(repo, ["rust"], "T22a")
    assert not ok and field in message


def fake_gh(commit, head_sha=None):
    jobs = json.loads((FIXTURES / "run_green.json").read_text())["jobs"]

    def gh(*args):
        if args[:2] == ("run", "list"):
            return json.dumps(
                [
                    {
                        "databaseId": 77,
                        "status": "completed",
                        "conclusion": "success",
                        "headSha": head_sha or commit,
                    }
                ]
            )
        if args[:2] == ("run", "view"):
            return json.dumps({"jobs": jobs})
        raise AssertionError(args)

    return gh


def test_a_real_run_leaves_a_receipt_with_the_runs_head_sha(repo, monkeypatch):
    monkeypatch.setattr(cr, "gh", fake_gh(head(repo)))
    assert cr.main([f"--root={repo}"]) == 0
    receipt = json.loads(only_receipt(repo).read_text())
    assert receipt["provenance"] == "gh"
    assert receipt["head_sha"] == head(repo) and receipt["run"] == 77
    ok, message = gate(repo, ["opc-zipfile", "opc-zstd-bmi2", "rust", "python"])
    assert ok and "14/14 cells pass" in message


def test_a_run_whose_head_sha_is_not_the_commit_is_no_receipt(
    repo, monkeypatch, capsys
):
    monkeypatch.setattr(cr, "gh", fake_gh(head(repo), head_sha="e" * 40))
    assert cr.main([f"--root={repo}"]) == 2
    assert "head" in capsys.readouterr().err
    assert not (repo / "target").exists()


def test_gate_fails_when_a_tracked_file_differs_from_head_and_names_it(repo):
    (repo / "lib.rs").write_text("fn a() {}\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "source")
    make_receipt(repo, "run_green.json")
    assert gate(repo, ["rust"], "T22a")[0]
    (repo / "lib.rs").write_text("fn b() {}\n")
    ok, message = gate(repo, ["rust"], "T22a")
    assert not ok and "lib.rs" in message and "differ from HEAD" in message


def test_an_untracked_file_does_not_make_the_tree_dirty(repo):
    make_receipt(repo, "run_green.json")
    (repo / "scratch.txt").write_text("x")
    assert gate(repo, ["rust"], "T22a")[0]


def python_cells(**conclusions):
    return [
        cell("python", f"python {v} (ubuntu-latest)", conclusions.get(v, "success"))
        for v in ("3.9", "3.13")
    ]


def test_a_listed_cell_is_excused_only_with_the_listed_conclusion(repo):
    write_receipt(repo, python_cells(**{"3.13": "cancelled"}))
    ledger(repo, ("python", "python 3.13 (ubuntu-latest)", "failure", "T29b"))
    ok, message = gate(repo, ["python"], "T22a")
    assert not ok and "cancelled" in message and "listed as failure" in message


def test_a_listed_cell_is_excused_for_the_exact_cell_only(repo):
    write_receipt(repo, python_cells(**{"3.9": "failure"}))
    ledger(repo, ("python", "python 3.13 (ubuntu-latest)", "failure", "T29b"))
    ok, message = gate(repo, ["python"], "T22a")
    assert not ok and "python 3.9 (ubuntu-latest): failure, not in" in message


def test_a_listed_cell_with_the_listed_conclusion_and_a_later_due_is_excused(repo):
    write_receipt(repo, python_cells(**{"3.13": "failure"}))
    ledger(repo, ("python", "python 3.13 (ubuntu-latest)", "failure", "T29b"))
    ok, message = gate(repo, ["python"], "T22a")
    assert ok and "python 3.13 (ubuntu-latest) (due T29b)" in message


def test_a_listed_cell_that_is_green_must_be_deleted_from_the_ledger(repo):
    write_receipt(repo, python_cells())
    ledger(repo, ("python", "python 3.13 (ubuntu-latest)", "failure", "T29b"))
    ok, message = gate(repo, ["python"], "T22a")
    assert (
        not ok
        and "python 3.13 (ubuntu-latest)" in message
        and "delete the entry" in message
    )


def _mutated(old, new):
    mutated = WORKFLOW.replace(old, new)
    assert mutated != WORKFLOW
    return mutated


def test_the_checked_in_quoted_axis_with_its_comma_deleted_is_refused():
    bad = _mutated('python: ["3.9", "3.13"]', 'python: ["3.9" "3.13"]')
    with pytest.raises(cr.ReceiptInvalid):
        cr.expected_cells(bad)


@pytest.mark.parametrize(
    "axis",
    [
        '["a" "b"]',
        '["a"x]',
        "[a,,b]",
        "[,a]",
        "[a b",
        "[a]]",
        "[a] [b]",
    ],
)
def test_a_flow_sequence_without_its_separators_is_refused_not_normalised(axis):
    workflow = _job(f"    strategy:\n      matrix:\n        os: {axis}\n")
    with pytest.raises(cr.ReceiptInvalid):
        cr.expected_cells(workflow)


@pytest.mark.parametrize(
    "mapping", ["{os: [a] py: [b]}", "{os: [a],, py: [b]}", "{os, py: [b]}", "{os: [a]"]
)
def test_a_flow_mapping_without_its_separators_is_refused(mapping):
    workflow = _job(f"    strategy: {{matrix: {mapping}}}\n")
    with pytest.raises(cr.ReceiptInvalid):
        cr.expected_cells(workflow)


def test_the_gate_fails_on_the_workflow_with_the_comma_deleted(repo):
    (repo / cr.WORKFLOW).write_text(
        _mutated('python: ["3.9", "3.13"]', 'python: ["3.9" "3.13"]')
    )
    git(repo, "commit", "-qam", "comma deleted")
    make_receipt(repo, "run_green.json")
    ok, message = gate(repo, ["python"], "T22a")
    assert not ok and "missing ','" in message


def test_the_checked_in_axis_with_its_closing_bracket_removed_names_job_python():
    bad = _mutated('python: ["3.9", "3.13"]', 'python: ["3.9", "3.13"')
    with pytest.raises(cr.ReceiptInvalid, match=r"job python\b"):
        cr.expected_cells(bad)


@pytest.mark.parametrize(
    ("old", "new", "job"),
    [
        ('python: ["3.9", "3.13"]', 'python: ["3.9" "3.13"]', "python"),
        (
            "os: [ubuntu-latest]",
            "os: [a, b",
            "rust",
        ),
        (
            "name: python ${{ matrix.python }} (${{ matrix.os }})",
            "name: 'python",
            "python",
        ),
    ],
)
def test_every_parse_error_names_the_job_that_contains_it(old, new, job):
    bad = _mutated(old, new)
    with pytest.raises(cr.ReceiptInvalid, match=rf"job {job}\b"):
        cr.job_names(bad)
        cr.expected_cells(bad)


def test_a_parse_error_names_the_job_when_the_matrix_is_inline_and_when_it_is_a_later_job():
    workflow = (
        "jobs:\n  first:\n    name: first\n    steps: []\n"
        "  second:\n    name: second ${{ matrix.os }}\n"
        "    strategy: {matrix: {os: [a, b}}\n    steps: []\n"
    )
    with pytest.raises(cr.ReceiptInvalid, match=r"job second\b"):
        cr.expected_cells(workflow)


@pytest.mark.parametrize("quote", ['"', "'"])
def test_a_quoted_job_key_still_names_its_own_job_in_a_parse_error(quote):
    quoted = _mutated("\n  python:\n", f"\n  {quote}python{quote}:\n")
    assert cr.expected_cells(quoted) == cr.expected_cells(WORKFLOW)
    bad = quoted.replace('python: ["3.9", "3.13"]', 'python: ["3.9", "3.13"')
    with pytest.raises(cr.ReceiptInvalid, match=r"job python\b") as found:
        cr.expected_cells(bad)
    assert "job rust" not in str(found.value)


def test_an_error_in_a_top_level_section_after_the_jobs_names_no_job():
    bad = "jobs:\n  rust:\n    name: rust\n    steps: []\nenv: [a b\n"
    with pytest.raises(cr.ReceiptInvalid) as found:
        cr.expected_cells(bad)
    assert "job rust" not in str(found.value)


VALID_AFTER = "jobs:\n  rust:\n    name: rust\n    steps: []\nenv:\n  CHECK: enabled\n"


@pytest.mark.parametrize(
    ("workflow", "line"),
    [
        (VALID_AFTER.replace("\nenv:\n", "\nenv\n"), 5),
        ("env\n" + VALID_AFTER, 2),
        (
            "jobs:\n  first:\n    name: first\n    steps: []\nbogus\n"
            + "  second:\n    name: second\n",
            5,
        ),
        (
            "jobs:\n  first:\n    name: first\n    steps: []\n bogus\n"
            + "  second:\n    name: second\n",
            5,
        ),
        ("jobs:\n  first:\n    name: first\n    steps: []\n# c\nenv: [a b\n", 6),
    ],
)
def test_an_error_outside_the_jobs_blocks_names_no_job(workflow, line):
    with pytest.raises(cr.ReceiptInvalid) as found:
        cr.expected_cells(workflow)
    message = str(found.value)
    assert f"line {line}:" in message and "job " not in message, message
    assert message.count("line ") == 1, message


@pytest.mark.parametrize(
    ("text", "index", "job"),
    [
        ("jobs:\n  a:\n    x: 1\n  b:\n    y: 2\n", 2, "a"),
        ("jobs:\n  a:\n    x: 1\n  b:\n    y: 2\n", 3, "b"),
        ("jobs:\n  a:\n    x: 1\n  b:\n    y: 2\n", 4, "b"),
        ("jobs:\n  a:\n    x: 1\n  b:\n    y: 2\n", 0, ""),
        ("jobs:\n  a:\n    x: 1\n  b:\n    y: 2\nenv\n", 5, ""),
        ("jobs:\n  a:\n    x: 1\n  b:\n    y: 2\nenv: 1\n    z: 1\n", 6, ""),
        ("jobs:\n  a:\n    x: 1\n junk\n    y: 2\n", 4, ""),
        ('jobs:\n  "a b":\n    x: [\n', 2, "a b"),
        ("jobs:\n\n  # note\n  'a':  # c\n    x: 1\n", 4, "a"),
        ("on: push\njobs:\n    a:\n        x: 1\n", 3, ""),
        ("name: n\njobs:\n  a:\n    x: 1\n", 0, ""),
        ("jobs: {}\nenv:\n  a: 1\n", 2, ""),
    ],
)
def test_the_job_of_a_line_is_read_from_the_raw_lines_alone(text, index, job):
    assert cr.job_of_line(text.splitlines(), index) == job


@pytest.mark.parametrize(
    ("text", "index"),
    [
        ("jobs:\n  {rust: {name: rust, steps: [}}\n", 1),
        ("jobs:\n  {rust: {name: rust, steps: []}}\n", 1),
        ("jobs:\n  - run: [a b\n", 1),
        ("jobs:\n  [rust]\n", 1),
        ("jobs:\n  rust: {a: 1}\n", 1),
        ("jobs:\n  rust: x\n", 1),
        ('jobs:\n  rust "x":\n', 1),
        ('jobs:\n  "rust:\n', 1),
        ("jobs:\n  ? rust\n", 1),
        ("jobs:\n  &a rust:\n", 1),
        ("jobs:\n   rust:\n", 1),
        ("jobs:\n\trust:\n", 1),
    ],
)
def test_a_line_that_is_not_exactly_a_block_job_key_names_no_job(text, index):
    assert cr.job_of_line(text.splitlines(), index) == ""


@pytest.mark.parametrize(
    "key", ["rust:", '"rust":', "'rust':", "rust:   ", "rust: # c", '"rust":  # c']
)
def test_a_plain_or_quoted_block_key_with_nothing_after_the_colon_names_its_job(key):
    assert cr.job_of_line(["jobs:", f"  {key}", "    name: x"], 2) == "rust"
    assert cr.job_of_line(["jobs:", f"  {key}"], 1) == "rust"


def test_the_flow_mapping_jobs_block_error_names_no_job():
    bad = "jobs:\n  {rust: {name: rust, steps: [}}\n"
    with pytest.raises(cr.ReceiptInvalid) as found:
        cr.expected_cells(bad)
    assert "job " not in str(found.value), found.value


@pytest.mark.parametrize(
    "header",
    [
        "  rust:#comment",
        '  "rust":#comment',
        "  'rust':#comment",
        "  rust:\t",
        "  rust:\t# c",
        "  rust: \t# c",
        "\t  rust:",
        "  \trust:",
        "  rust\t:",
        "  rust :",
        '  "rust" :',
        "  'rust' :  # c",
        "  rust : # c",
        "  rust:x",
        '  "rust":x',
        "  rust::",
        "  ru st:",
        '  "ru\\st":',
    ],
)
def test_a_header_that_yaml_would_not_read_as_a_bare_job_key_names_no_job(header):
    assert cr.job_of_line(["jobs:", header, "    name: x"], 2) == ""
    assert cr.job_of_line(["jobs:", header], 1) == ""


@pytest.mark.parametrize("jobs", ["jobs:#c", "jobs:\t", "jobs :", "jobs: x"])
def test_a_jobs_line_that_is_not_a_bare_key_opens_no_block(jobs):
    assert cr.job_of_line([jobs, "  rust:", "    name: x"], 2) == ""


@pytest.mark.parametrize(
    "header",
    [
        "  rust:",
        '  "rust":',
        "  'rust':",
        "  rust:  ",
        "  rust: # c",
        "  rust:  #c",
        '  "rust": #',
    ],
)
def test_the_accepted_header_shapes_still_name_their_job(header):
    assert cr.job_of_line(["jobs:", header, "    name: x"], 2) == "rust"
    assert cr.job_of_line(["jobs: # c", header], 1) == "rust"


BROKEN_JOBS = [
    "jobs:\n  - first\n  rust:\n    name: [a b\n",
    "jobs:\n  rust:\n    name: x\n  - second\n  py:\n    name: [a b\n",
    "jobs:\n  rust:\n    name: x\n  {py: 1}\n  other:\n    name: [a b\n",
    "jobs:\n  rust:\n    name: [a b\n  [py]\n",
    "jobs:\n  rust:\n    name: [a b\n junk\n",
    "jobs:\n  rust:\n    name: [a b\n  stray\n",
    "jobs:\n    rust:\n        name: [a b\n",
    "jobs:\n  rust:\n    name: [a b\n  py :\n",
]


@pytest.mark.parametrize("workflow", BROKEN_JOBS)
def test_one_line_in_the_jobs_block_that_is_not_a_header_silences_every_job_name(
    workflow,
):
    lines = workflow.splitlines()
    assert [cr.job_of_line(lines, i) for i in range(len(lines))] == [""] * len(lines)
    with pytest.raises(cr.ReceiptInvalid) as found:
        cr.expected_cells(workflow)
    assert "job " not in str(found.value), found.value


def test_a_sound_jobs_block_still_names_each_job_and_ends_at_the_next_top_level_key():
    lines = (
        'jobs:\n  rust:\n    name: x\n\n  # c\n  "py":\n    steps: []\nenv:\n  A: 1\n'
    ).splitlines()
    names = [cr.job_of_line(lines, i) for i in range(len(lines))]
    assert names == ["", "rust", "rust", "rust", "rust", "py", "py", "", ""]


def test_two_jobs_headers_name_no_job():
    lines = "jobs:\n  rust:\n    a: 1\njobs:\n  py:\n    a: 1\n".splitlines()
    assert [cr.job_of_line(lines, i) for i in range(len(lines))] == [""] * 6
