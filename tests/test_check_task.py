import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = pytest.importorskip("tomli")

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import check_task as ct

SCRIPT = REPO / "scripts" / "check_task.py"


def make_manifest(**overrides):
    base = {
        "task": "T99",
        "public": [
            {
                "id": "pptx.x.Foo",
                "kind": "class",
                "defined_at": "src/pptx/x.py:3",
                "evidence": ["scn_foo"],
            },
            {
                "id": "pptx.x.Foo.bar",
                "kind": "property-rw",
                "defined_at": "src/pptx/x.py:9",
                "evidence": ["scn_foo"],
            },
        ],
        "oxml": [],
        "tests": [
            {
                "id": "tests/upstream_unit/src/test_x.py::TestFoo::it_a",
                "disposition": "run-unchanged",
            },
            {
                "id": "tests/upstream_unit/src/test_x.py::TestFoo::it_b",
                "disposition": "covered-by:scn_pending_x",
            },
            {
                "id": "tests/upstream_unit/src/test_x.py::TestFoo::it_c",
                "disposition": "private-interaction",
            },
        ],
        "behave": [{"id": "features/x.feature:7", "file": "x.feature", "line": 7}],
    }
    base.update(overrides)
    return ct.Manifest(**base)


def public(**overrides):
    """The [default] obligations of a public task."""
    return ct.Evidence(task=overrides.pop("task", "T99"), **overrides)


def core(**overrides):
    base = {
        "rust": [{"package": "rusty-pptx-core", "target": "lib", "filter": "xml::"}],
        "pytest": {"hooks": ["tests/xml/test_ns.py"]},
        "scenarios": [],
        "artifacts": False,
        "coverage": "n/a: core-only",
    }
    return public(**{**base, **overrides})


def test_manifest_for_real_task_lists_owned_rows():
    manifest = ct.load_manifest("T16")
    ids = {row["id"] for row in manifest.public}
    assert "pptx.slide.SlideLayout.iter_cloneable_placeholders" in ids
    assert all(row["owner"] == "T16" for row in manifest.public)
    text = ct.render_manifest(manifest)
    for heading in ("public rows", "oxml rows", "upstream tests", "behave cases"):
        assert heading in text
    assert "src/pptx/slide.py" in text


def test_manifest_groups_tests_by_disposition():
    grouped = make_manifest().tests_by_disposition()
    assert set(grouped) == {"run-unchanged", "covered-by", "private-interaction"}
    assert len(grouped["run-unchanged"]) == 1


def test_bad_task_id_rejected():
    for bad in ("7", "T7", "T100", "task7", "T07; rm", "T13ab", "T13-a"):
        with pytest.raises(ct.CheckError):
            ct.parse_task(bad)
    assert ct.parse_task("t07") == "T07"
    assert ct.parse_task("T13A") == "T13a"


def test_scenario_areas_come_from_placeholders_and_flags():
    assert make_manifest().scenario_areas(extra=["y"]) == ["x", "y"]


def test_owned_classes():
    assert make_manifest().owned_classes() == ["Foo"]


def gate_names(manifest, tmp_path, **kw):
    steps = ct.gate_steps(manifest, public(), root=tmp_path, **kw)
    return [s.name for s in steps]


def test_gate_order_follows_e6(tmp_path):
    names = gate_names(make_manifest(), tmp_path, areas=["x"])
    assert names == [
        "cargo fmt",
        "ruff check",
        "ruff format",
        "declaration modules",
        "third-party notices",
        "binding kit",
        "FAST schema current",
        "private signatures current",
        "pristine fixtures",
        "core without the Python binding",
        "guard coverage",
        "oracle env",
        "gen_oxml current",
        "gen_chart_templates current",
        "gen_printable current",
        "gen_stubs current",
        "gen_docstrings current",
        "gen_atoms current",
        "gen_font_expected current",
        "gen_font_mutants current",
        "gen_font_bitmaps current",
        "gen_font_corpora current",
        "vendor upstream",
        "contracts",
        "divergence doc",
        "cargo test",
        "cargo clippy",
        "cargo clippy (test-hooks)",
        "candidate env",
        "E0 crash matrix",
        "wheel lane",
        "release wheel in the dev env",
        "standard lane",
        "hooks build",
        "hooks lane",
        "artifact manifest",
        "scenarios x",
        "zoo and setter matrix",
        "upstream unit run-unchanged",
        "behave ratchet",
        "behave owned cases",
        "surface ledger",
        "divergence register",
        "validity",
        "coverage (E3)",
    ]


def test_core_task_owning_nothing_gets_its_evidence_and_no_structural_failure(tmp_path):
    empty = make_manifest(public=[], oxml=[], tests=[], behave=[])
    steps = ct.gate_steps(empty, core(), root=tmp_path, areas=[])
    named = {s.name: s for s in steps}
    assert "rust evidence rusty-pptx-core lib xml::" in named
    assert named["pytest evidence (hooks lane)"].argv[-3:] == [
        "hooks",
        "-rA",
        "tests/xml/test_ns.py",
    ]
    assert not any(n.startswith("scenarios ") for n in named)
    assert (
        named["scenarios"].check is None and "none declared" in named["scenarios"].note
    )
    assert named["validity"].argv is None and "n/a" in named["validity"].note
    assert named["surface ledger"].check() == (True, "0 public rows have evidence")
    assert named["coverage (E3)"].note == "n/a: core-only"
    assert "artifact manifest" not in named


def test_gate_fails_when_rows_are_owned_but_no_scenario_area(tmp_path):
    manifest = make_manifest(tests=[])
    steps = ct.gate_steps(manifest, public(), root=tmp_path, areas=[])
    scenario = [s for s in steps if s.name.startswith("scenarios")]
    assert len(scenario) == 1
    ok, message = scenario[0].check()
    assert not ok and "no scenario area" in message


def test_run_gate_stops_at_first_failure_and_prints_commands(capsys, tmp_path):
    calls = []

    def runner(argv, env=None):
        calls.append(argv)
        return 1 if argv[:2] == ["cargo", "clippy"] else 0

    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "oracle_envs.py").write_text("")
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    code = ct.run_gate(steps, runner=runner)
    out = capsys.readouterr().out
    assert code == 1
    assert calls[-1][:2] == ["cargo", "clippy"]
    assert "$ cargo test --workspace --locked" in out
    assert "FAILED: cargo clippy" in out
    assert not any(c[:1] == ["maturin"] for c in calls)


def test_missing_harness_is_a_named_failure(tmp_path):
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    oracle = next(s for s in steps if s.name == "oracle env")
    ok, message = oracle.check()
    assert not ok
    assert "T04 harness not present" in message
    assert "scripts/oracle_envs.py" in message


def test_harness_present_lets_the_env_steps_run(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "oracle_envs.py").write_text("")
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    oracle = next(s for s in steps if s.name == "oracle env")
    assert oracle.check() == (True, "")
    assert oracle.argv == ["uv", "run", "python", "scripts/oracle_envs.py", "oracle"]
    candidate = next(s for s in steps if s.name == "candidate env")
    assert candidate.argv[-2:] == ["candidate", "--build"]
    assert not any(s.name == "build wheel" for s in steps)


def test_scenario_step_names_missing_file(tmp_path):
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    step = next(s for s in steps if s.name == "scenarios x")
    ok, message = step.check()
    assert not ok and "no scenarios for area x" in message
    assert "tests/oracle/scenarios/test_x.py" in message


def test_scenario_and_validity_share_the_artifact_manifest(tmp_path):
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    scen = next(s for s in steps if s.name == "scenarios x")
    validity = next(s for s in steps if s.name == "validity")
    path = scen.env["RUSTY_PPTX_ARTIFACT_MANIFEST"]
    assert path in validity.argv
    assert "--min-count" in validity.argv


def test_ledger_check_requires_evidence(tmp_path):
    ok, _ = ct.check_ledger(make_manifest().public)
    assert ok
    bare = [{"id": "pptx.x.Foo", "kind": "class", "defined_at": "a:1", "evidence": []}]
    ok, message = ct.check_ledger(bare)
    assert not ok and "pptx.x.Foo" in message


def test_owned_behave_cases_must_be_in_ratchet(tmp_path):
    ratchet = tmp_path / "r.txt"
    ratchet.write_text("features/x.feature:7\n")
    assert ct.check_owned_in_ratchet(make_manifest(), ratchet) == (True, "")
    ratchet.write_text("features/y.feature:1\n")
    ok, message = ct.check_owned_in_ratchet(make_manifest(), ratchet)
    assert not ok and "features/x.feature:7" in message


def test_wheel_clean_removes_only_stale_wheels(tmp_path):
    (tmp_path / "dist").mkdir()
    old = tmp_path / "dist" / "rusty_pptx-0.1.0-cp39-abi3-any.whl"
    other = tmp_path / "dist" / "notes.txt"
    old.write_text("")
    other.write_text("")
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    build = next(s for s in steps if s.name == "candidate env")
    build.prepare()
    assert not old.exists() and other.exists()


def test_clippy_is_locked(tmp_path):
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    clippy = next(s for s in steps if s.name == "cargo clippy")
    assert "--locked" in clippy.argv


def test_prepare_error_is_a_clean_failure_and_cleanup_still_runs(capsys):
    cleaned = []

    def boom():
        raise ct.CheckError(".venv-oracle has no site-packages")

    step = ct.Step("s", ["x"], prepare=boom, cleanup=lambda: cleaned.append(1))
    assert ct.run_gate([step], runner=lambda argv, env=None: 0) == 1
    out = capsys.readouterr().out
    assert "no site-packages" in out and "FAILED: s" in out
    assert cleaned == [1]


def test_cleanup_runs_after_a_later_step_fails():
    cleaned = []
    first = ct.Step("a", ["a"], prepare=lambda: None, cleanup=lambda: cleaned.append(1))
    second = ct.Step("b", ["b"])
    runner = lambda argv, env=None: 1 if argv == ["b"] else 0
    assert ct.run_gate([first, second], runner=runner) == 1
    assert cleaned == [1]


def pytest_ref(node, lane="hooks"):
    return f'{{ kind = "pytest", lane = "{lane}", node = "{node}" }}'


def cargo_ref(path, package="pkg-a", target="lib"):
    return f'{{ kind = "cargo", package = "{package}", target = "{target}", path = "{path}" }}'


def write_register(root, *refs, extra=""):
    folder = root / "contracts" / "divergences"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "DIV-001.toml").write_text(
        'id = "DIV-001"\ntitle = "a"\n'
        'input_class = "synthetic"\nowner_task = "T09"\n'
        'approval = [{ note = "approved", owner = "owner", date = "2026-11-19" }]\n'
        'delta = "d"\nscope = "s"\n'
        f"refs = [{', '.join(refs)}]\n"
    )
    if extra:
        (folder / "DIV-002.toml").write_text(extra)


def register_steps(root):
    steps = ct.gate_steps(make_manifest(), public(), root=root, areas=["x"])
    return {s.name: s for s in steps if s.name.startswith("divergence register")}


def test_register_refs_become_lane_and_cargo_steps(tmp_path):
    write_register(
        tmp_path,
        pytest_ref("tests/xml/test_a.py::test_x"),
        pytest_ref("tests/test_b.py::test_y", lane="standard"),
        cargo_ref("m::one"),
        cargo_ref("m::two"),
        cargo_ref("three::t", package="pkg-b", target="test:font_metrics"),
    )
    named = register_steps(tmp_path)
    assert named["divergence register (hooks lane)"].argv == [
        "uv",
        "run",
        "python",
        "scripts/test.py",
        "hooks",
        "-rA",
        "tests/xml/test_a.py::test_x",
    ]
    assert named["divergence register (standard lane)"].argv[-3:] == [
        "standard",
        "-rA",
        "tests/test_b.py::test_y",
    ]
    assert named["divergence register (cargo pkg-a)"].argv == [
        "cargo",
        "test",
        "-p",
        "pkg-a",
        "--lib",
        "--locked",
        "--",
        "m::one",
        "m::two",
        "--exact",
    ]
    assert named["divergence register (cargo pkg-b test:font_metrics)"].argv[:6] == [
        "cargo",
        "test",
        "-p",
        "pkg-b",
        "--test",
        "font_metrics",
    ]


def test_register_lists_pending_entries(tmp_path):
    write_register(
        tmp_path,
        pytest_ref("tests/t.py::a"),
        extra='id = "DIV-002"\ntitle = "b"\ninput_class = "supported"\n'
        'owner_task = "T30"\napproval = "pending"\ndue = "T30"\n'
        'pending_test = "pending (owner T30) `scn_x`"\ndelta = "d"\nscope = "s"\nrefs = []\n',
    )
    note = register_steps(tmp_path)["divergence register"].note
    assert "2 entries" in note and "DIV-002" in note and "DIV-001" not in note


def test_cargo_register_step_passes_when_the_full_path_is_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ct,
        "list_cargo_tests",
        lambda package, target=None, cwd=None: {"image::tests::div_x"},
    )
    write_register(tmp_path, cargo_ref("image::tests::div_x", package="pkg"))
    assert register_steps(tmp_path)["divergence register (cargo pkg)"].check() == (
        True,
        "",
    )


@pytest.mark.parametrize(
    "known",
    [
        set(),
        {"image::tests::other"},
        {"image::tests::div_x_renamed"},
        {"wrong::module::div_x"},
        {"tests::div_x"},
    ],
)
def test_cargo_register_step_fails_when_no_listed_test_matches_exactly(
    tmp_path, monkeypatch, known
):
    monkeypatch.setattr(
        ct, "list_cargo_tests", lambda package, target=None, cwd=None: known
    )
    write_register(tmp_path, cargo_ref("image::tests::div_x", package="pkg"))
    ok, message = register_steps(tmp_path)["divergence register (cargo pkg)"].check()
    assert not ok and "image::tests::div_x" in message


def test_gate_stops_before_running_cargo_when_the_divergence_test_is_missing(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        ct, "list_cargo_tests", lambda package, target=None, cwd=None: set()
    )
    write_register(tmp_path, cargo_ref("image::tests::div_x", package="pkg"))
    step = register_steps(tmp_path)["divergence register (cargo pkg)"]
    calls = []
    code = ct.run_gate([step], runner=lambda argv, env=None: calls.append(argv) or 0)
    assert code == 1 and calls == []


def test_a_failing_cargo_listing_fails_the_step(tmp_path, monkeypatch):
    def broken(package, target=None, cwd=None):
        raise ct.CheckError("cargo failed")

    monkeypatch.setattr(ct, "list_cargo_tests", broken)
    write_register(tmp_path, cargo_ref("m::t", package="pkg"))
    ok, message = register_steps(tmp_path)["divergence register (cargo pkg)"].check()
    assert not ok and "cargo failed" in message


def test_pytest_selecting_nothing_fails_the_gate(tmp_path):
    write_register(tmp_path, pytest_ref("tests/t.py::gone"))
    step = register_steps(tmp_path)["divergence register (hooks lane)"]
    for exit_code in (4, 5):
        assert (
            ct.run_gate(
                [step],
                output_runner=lambda argv, env=None, cwd=None, c=exit_code: (c, ""),
            )
            == 1
        )


def test_divergence_step_hard_fails_on_a_malformed_register(tmp_path):
    write_register(tmp_path, pytest_ref("scn_x"))
    ok, message = register_steps(tmp_path)["divergence register"].check()
    assert not ok and "DIV-001" in message


def test_divergence_step_fails_without_a_register(tmp_path):
    ok, message = register_steps(tmp_path)["divergence register"].check()
    assert not ok and "missing" in message


def test_committed_register_builds_its_steps():
    steps = ct.gate_steps(make_manifest(), public(), root=REPO, areas=["x"])
    named = [s.name for s in steps if s.name.startswith("divergence register")]
    assert "divergence register (hooks lane)" in named
    assert "divergence register (cargo rusty-pptx-core)" in named


def test_coverage_gaps_report_what_upstream_reaches_and_scenarios_miss():
    upstream = {"pptx/x.py": {"lines": {1, 2, 3, 4}, "arcs": {(1, 2), (2, 3), (2, 4)}}}
    scenario = {"pptx/x.py": {"lines": {1, 2, 3}, "arcs": {(1, 2), (2, 3)}}}
    gaps = ct.coverage_gaps(upstream, scenario, allow={})
    assert gaps == {"pptx/x.py": {"lines": [4], "arcs": [(2, 4)]}}


def test_coverage_gaps_honour_reasons():
    upstream = {"pptx/x.py": {"lines": {1, 4}, "arcs": {(2, 4)}}}
    scenario = {"pptx/x.py": {"lines": {1}, "arcs": set()}}
    allow = {"pptx/x.py": {2: "legacy", 4: "unreachable"}}
    assert ct.coverage_gaps(upstream, scenario, allow) == {}


def test_coverage_gaps_missing_file_counts_everything():
    upstream = {"pptx/x.py": {"lines": {1}, "arcs": set()}}
    assert ct.coverage_gaps(upstream, {}, {}) == {
        "pptx/x.py": {"lines": [1], "arcs": []}
    }


def test_coverage_data_is_read_relative_to_site_packages(tmp_path):
    pkg = tmp_path / "site-packages" / "pptx"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "m.py").write_text("def f(a):\n    if a:\n        return 1\n    return 2\n")
    driver = tmp_path / "drive.py"
    driver.write_text("import pptx.m\npptx.m.f(1)\n")
    data = tmp_path / ".cov"
    env = {
        k: v
        for k, v in os.environ.items()
        if k in ("SYSTEMROOT", "PATH", "TEMP", "TMP")
    }
    env |= {"PYTHONPATH": str(tmp_path / "site-packages"), "COVERAGE_FILE": str(data)}
    done = subprocess.run(
        [sys.executable, "-m", "coverage", "run", "--branch", str(driver)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    measured = ct.read_coverage(data, modules={"pptx/m.py"})
    assert 3 in measured["pptx/m.py"]["lines"]
    assert 4 not in measured["pptx/m.py"]["lines"]
    assert (2, 4) not in measured["pptx/m.py"]["arcs"]


def test_cli_manifest_exit_zero():
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "T16", "--manifest"],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "public rows" in done.stdout


def test_cli_rejects_unknown_task():
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "bogus", "--manifest"],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 2


def test_artifact_scratch_is_temporary_and_removed_with_its_files_dir(tmp_path):
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    scen = next(s for s in steps if s.name == "scenarios x")
    scratch = next(s for s in steps if s.name == "artifact manifest")
    manifest = pathlib.Path(scen.env["RUSTY_PPTX_ARTIFACT_MANIFEST"])
    assert tmp_path not in manifest.parents
    assert manifest.parent.name.startswith("check_task-T99-")
    scratch.prepare()
    assert manifest.parent.is_dir()
    (manifest.parent / "artifacts.txt.files" / "slot").mkdir(parents=True)
    manifest.write_text("a\tb\n")
    scratch.cleanup()
    assert not manifest.parent.exists()


def test_zoo_selects_by_owner_and_unit_tests_use_the_launcher(tmp_path):
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    zoo = next(s for s in steps if s.name == "zoo and setter matrix")
    assert zoo.argv[-3:] == ["tests/zoo", "--rows", "T99"]
    unit = next(s for s in steps if s.name == "upstream unit run-unchanged")
    assert "scripts/run_upstream_unit.py" in unit.argv
    assert not any("rewrite" in a for a in unit.argv)


def test_no_step_mentions_the_removed_rewrite_option():
    assert "rewrite-imports" not in SCRIPT.read_text("utf-8")


OWNED_TASKS = sorted(
    {
        entry["task"]
        for table in tomllib.loads(
            (REPO / "contracts" / "owners.toml").read_text("utf-8")
        ).values()
        for entry in table
    }
)


@pytest.mark.parametrize("task", OWNED_TASKS)
def test_manifest_renders_for_every_owner(task):
    manifest = ct.load_manifest(task)
    text = ct.render_manifest(manifest)
    assert text.startswith(f"{task} manifest")
    for row in manifest.public + manifest.oxml:
        assert row["id"] in text
    if manifest.owns_rows():
        assert text.count("\n") > 6


def test_every_owner_task_owns_rows():
    assert len(OWNED_TASKS) >= 20
    assert all(ct.load_manifest(t).owns_rows() for t in OWNED_TASKS)


def test_rows_without_an_upstream_line_still_render():
    manifest = make_manifest(
        public=[{"id": "pptx.x.A", "kind": "alias", "evidence": []}],
        oxml=[{"id": "o", "kind": "k"}],
    )
    text = ct.render_manifest(manifest)
    assert "pptx.x.A" in text and "no upstream source line" in text


def test_upstream_unit_launcher_runs_ids_against_python_pptx(tmp_path):
    ids = tmp_path / "ids.txt"
    chosen = [
        t["id"]
        for t in ct._load("upstream-tests.json")["tests"]
        if t["disposition"] == "run-unchanged" and t["owner"] == "T15"
    ]
    ids.write_text("\n".join(chosen) + "\n")
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "run_upstream_unit.py")]
        + ["--target", "pptx", "--ids-file", str(ids)],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-800:]
    assert f"{len(chosen)} passed" in done.stdout


def test_upstream_unit_launcher_refuses_an_empty_selection(tmp_path):
    ids = tmp_path / "ids.txt"
    ids.write_text("\n")
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "run_upstream_unit.py")]
        + ["--target", "pptx", "--ids-file", str(ids)],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 2


def test_each_area_reports_its_own_name(tmp_path):
    steps = ct.gate_steps(
        make_manifest(), public(), root=tmp_path, areas=["alpha", "beta"]
    )
    messages = [s.check()[1] for s in steps if s.name.startswith("scenarios ")]
    assert "area alpha" in messages[0] and "area beta" in messages[1]


def test_constructing_and_planning_the_gate_has_no_side_effects(tmp_path):
    (tmp_path / "dist").mkdir()
    wheel = tmp_path / "dist" / "rusty_pptx-0.1.0-cp39-abi3-any.whl"
    wheel.write_text("")
    before = sorted(p.name for p in tmp_path.rglob("*"))
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    text = ct.plan_text(steps)
    assert wheel.exists()
    assert sorted(p.name for p in tmp_path.rglob("*")) == before
    scen = next(s for s in steps if s.name == "scenarios x")
    assert not pathlib.Path(scen.env["RUSTY_PPTX_ARTIFACT_MANIFEST"]).parent.exists()
    assert "candidate env" in text and "prepare hook" in text


def test_cli_dry_run_prints_the_plan_and_leaves_dist_alone():
    dist = REPO / "dist"
    before = (
        sorted((p.name, p.stat().st_mtime_ns) for p in dist.glob("*"))
        if dist.exists()
        else []
    )
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "T15", "--dry-run"],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    for name in ("vendor upstream", "candidate env", "scenarios", "validity"):
        assert name in done.stdout
    assert "oracle_envs.py candidate --build" in done.stdout
    after = (
        sorted((p.name, p.stat().st_mtime_ns) for p in dist.glob("*"))
        if dist.exists()
        else []
    )
    assert after == before


@pytest.mark.parametrize("mode", ["--coverage", "--manifest", "--all"])
def test_cli_dry_run_rejects_another_mode(mode):
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "T15", "--dry-run", mode],
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=10,
        check=False,
    )
    assert done.returncode == 2, (done.stdout, done.stderr)
    assert "--dry-run" in done.stderr and mode in done.stderr


def run_py(code, *args):
    return subprocess.run(
        [sys.executable, "-c", code, *map(str, args)],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
        env={**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO / "scripts")])},
    )


def fake_site(tmp_path):
    site = tmp_path / "venv" / "lib" / "python3" / "site-packages"
    (site / "rusty_pptx").mkdir(parents=True)
    (site / "rusty_pptx" / "__init__.py").write_text("")
    return site


def test_launcher_refuses_when_pptx_was_imported_before_the_alias(tmp_path):
    site = fake_site(tmp_path)
    ids = tmp_path / "ids.txt"
    ids.write_text("tests/upstream_unit/src/test_package.py::x\n")
    code = (
        "import pptx, sys, run_upstream_unit as r;"
        "sys.exit(r.main(['--target','rusty_pptx','--candidate-site',sys.argv[1],'--ids-file',sys.argv[2]]))"
    )
    done = run_py(code, site, ids)
    assert done.returncode != 0
    assert "imported before the alias" in done.stderr


def test_alias_guard_accepts_the_candidate_and_rejects_anything_else(tmp_path):
    site = fake_site(tmp_path)
    good = (
        "import sys, pathlib, run_upstream_unit as r;"
        "sys.path.insert(0, sys.argv[1]); sys.path.insert(0, 'features-overlay');"
        "import overlay; overlay.install('rusty_pptx'); import pptx;"
        "r.verify_alias('rusty_pptx', pathlib.Path(sys.argv[1])); print('ok')"
    )
    done = run_py(good, site)
    assert done.returncode == 0 and "ok" in done.stdout, done.stderr
    elsewhere = good.replace("pathlib.Path(sys.argv[1]))", "pathlib.Path(sys.argv[2]))")
    done = run_py(elsewhere, site, tmp_path / "other")
    assert done.returncode != 0 and "not from" in done.stderr
    plain = (
        "import pptx, run_upstream_unit as r, pathlib, sys;"
        "r.verify_alias('rusty_pptx', pathlib.Path(sys.argv[1]))"
    )
    done = run_py(plain, site)
    assert done.returncode != 0 and "not rusty_pptx" in done.stderr
    never = "import run_upstream_unit as r; r.verify_alias('rusty_pptx', None)"
    assert "never imported" in run_py(never).stderr


@pytest.mark.parametrize("when", ["collection", "test"])
@pytest.mark.parametrize(
    ("replacement", "diagnostic"),
    [
        ('types.ModuleType("rusty_pptx")', "pptx resolved to 'rusty_pptx', not pptx"),
        (
            'types.SimpleNamespace(__name__="pptx", __version__="1.0.2", __file__=__file__)',
            "pptx was loaded from",
        ),
        (
            'types.SimpleNamespace(__name__="pptx", __version__="9.9", __file__=pptx.__file__)',
            "expected python-pptx 1.0.2",
        ),
    ],
)
def test_upstream_runner_refuses_the_wrong_oracle(
    tmp_path, when, replacement, diagnostic
):
    test = tmp_path / "test_wrong_library.py"
    marker = tmp_path / "ran"
    replacement = f'sys.modules["pptx"] = {replacement}\n'
    test.write_text(
        "import pathlib, sys, types\n"
        "import pptx\n"
        + (replacement if when == "collection" else "")
        + "def test_real_call():\n"
        + f"    pathlib.Path({str(marker)!r}).touch()\n"
        + ("    " + replacement if when == "test" else "")
    )
    ids = tmp_path / "ids.txt"
    ids.write_text(f"{test}::test_real_call\n")
    done = run_py(
        "import run_upstream_unit as r, sys;"
        "sys.exit(r.main(['--target', 'pptx', '--ids-file', sys.argv[1]]))",
        ids,
    )
    assert done.returncode != 0, (done.stdout, done.stderr)
    assert diagnostic in done.stdout + done.stderr
    assert marker.exists() == (when == "test")


def test_candidate_site_must_be_unique(tmp_path):
    sys.path.insert(0, str(REPO / "scripts"))
    import run_upstream_unit as launcher

    with pytest.raises(SystemExit, match="no site-packages"):
        launcher.candidate_site_packages(tmp_path / "missing")
    one = fake_site(tmp_path)
    assert launcher.candidate_site_packages(tmp_path / "venv") == one.resolve()
    (tmp_path / "venv" / "Lib" / "site-packages").mkdir(parents=True)
    with pytest.raises(SystemExit, match="several"):
        launcher.candidate_site_packages(tmp_path / "venv")


FIXTURE = REPO / "tests" / "fixtures" / "divergence_gate"


def staged_fixture(tmp_path):
    root = tmp_path / "gate"
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("target"))
    (root / "docs").mkdir()
    return root


def gate_step_for(root, package, path):
    write_register(root, cargo_ref(path, package=package))
    return register_steps(root)[f"divergence register (cargo {package})"]


def test_real_cargo_run_passes_only_when_the_listed_test_ran_and_passed(tmp_path):
    root = staged_fixture(tmp_path)
    ok = gate_step_for(root, "gate-fixture", "cases::passes")
    assert ct.run_gate([ok]) == 0


@pytest.mark.parametrize(
    "name", ["cases::ignored_one", "cases::fails", "cases::missing"]
)
def test_real_cargo_run_fails_for_ignored_failing_or_absent_tests(tmp_path, name):
    root = staged_fixture(tmp_path)
    step = gate_step_for(root, "gate-fixture", name)
    assert ct.run_gate([step]) == 1


def test_cargo_exact_run_of_an_ignored_test_really_exits_zero(tmp_path):
    """The reason the output check exists: cargo itself calls this a success."""
    root = staged_fixture(tmp_path)
    done = subprocess.run(
        ["cargo", "test", "--locked", "--", "cases::ignored_one", "--exact"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0 and "1 ignored" in done.stdout


def pytest_gate_step(root, node):
    return ct.Step(
        "fixture pytest",
        [sys.executable, "-m", "pytest", "-rA", "-p", "no:cacheprovider", node],
        cwd=root,
        verify=ct.verify_pytest_ran([node]),
    )


def test_real_pytest_run_passes_only_for_a_passed_node(tmp_path):
    root = staged_fixture(tmp_path)
    assert (
        ct.run_gate([pytest_gate_step(root, "tests/gate_cases.py::test_passes")]) == 0
    )


@pytest.mark.parametrize(
    "name",
    ["test_skipped", "test_xfail", "test_xpass", "test_half_skipped", "test_absent"],
)
def test_real_pytest_run_fails_for_skip_xfail_xpass_and_missing_nodes(tmp_path, name):
    root = staged_fixture(tmp_path)
    assert ct.run_gate([pytest_gate_step(root, f"tests/gate_cases.py::{name}")]) == 1


def test_pytest_exit_code_of_a_skipped_node_really_is_zero(tmp_path):
    root = staged_fixture(tmp_path)
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "tests/gate_cases.py::test_skipped",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0


def test_the_register_steps_carry_the_output_checks(tmp_path):
    root = staged_fixture(tmp_path)
    write_register(root, pytest_ref("tests/t.py::a"))
    step = register_steps(root)["divergence register (hooks lane)"]
    assert step.verify is not None and step.cwd == root


def test_committed_task_evidence_validates_and_every_table_loads():
    tables = ct.load_evidence_tables()
    for task in tables:
        if task != "default":
            evidence = ct.load_evidence(task)
            assert evidence.selector_count() > 0, task
            assert evidence.parent in (None, task[:3]), task


def plan(task):
    done = subprocess.run(
        [sys.executable, str(SCRIPT), task, "--dry-run"],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.mark.parametrize("task", ["T11", "T12"])
def test_core_task_plans_run_their_rust_tests_and_hooks_differentials(task):
    text = plan(task)
    assert "rust evidence rusty-pptx-core lib" in text
    assert "pytest evidence (hooks lane)" in text
    assert "scripts/test.py hooks -rA tests/" in text
    assert "no scenario area is known" not in text
    assert "validate_artifacts.py" not in text
    assert "note: n/a: " in text


def test_t12_defers_its_public_rows_and_t14_receives_them():
    assert "16 public rows deferred to T14" in plan("T12")
    t14 = ct.load_manifest("T14")
    t12 = ct.load_manifest("T12")
    steps = ct.gate_steps(
        t14,
        ct.load_evidence("T14"),
        deferred={"ledger": [t12], "upstream_unit": [ct.load_manifest("T09"), t12]},
    )
    named = {s.name: s for s in steps}
    assert named["zoo and setter matrix"].argv[-2:] == ["--rows", "T14,T12"]
    _, message = named["surface ledger"].check()
    assert f"{len(t14.public) + len(t12.public)} public row" in message
    assert ct.deferred_into("T14", "ledger") == ["T12"]
    assert ct.deferred_into("T14", "upstream_unit") == ["T09", "T12"]


def test_public_task_plans_keep_scenarios_and_validity():
    text = plan("T20c")
    assert "scenarios shapes_picture" in text
    assert "rust evidence rusty-pptx-core lib shapes::picture::" in text
    assert "validate_artifacts.py" in text and "--min-count 1" in text
    assert "rust evidence rusty-pptx-core lib image::" in plan("T20")
    t13 = plan("T13")
    for area in ("util_enum", "value_types", "chart_category"):
        assert f"scenarios {area}" in t13
    assert "pytest evidence (standard lane)" in t13


def test_sub_task_plan_leaves_the_rows_to_the_parent():
    text = plan("T20a")
    assert "rows of T20 close at T20's gate" in text
    assert ". surface ledger" not in text and ". zoo and setter matrix" not in text


def test_an_undeclared_sub_task_is_refused():
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "T13z", "--dry-run"],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 2 and "T13z has no table" in done.stderr


def test_coverage_of_a_core_task_reports_its_reason():
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "T11", "--coverage"],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 0
    assert "coverage (E3) for T11: n/a: core-only" in done.stdout


def test_a_task_without_any_selector_fails_the_gate(tmp_path):
    nothing = core(rust=[], pytest={})
    steps = ct.gate_steps(make_manifest(public=[], tests=[]), nothing, root=tmp_path)
    failing = next(s for s in steps if s.name == "task evidence")
    ok, message = failing.check()
    assert not ok and "declares no evidence selector" in message


def write_evidence(root, body):
    (root / "contracts").mkdir(exist_ok=True)
    (root / "contracts" / "task-evidence.toml").write_text(
        '[default]\nscenarios = "manifest"\n\n' + body
    )


@pytest.mark.parametrize(
    "body, fragment",
    [
        ('[T11]\nrust = [{ filter = "x" }]\n', "rust selector needs package"),
        ('[T11]\nrust = [{ package = "p", target = "bin" }]\n', "cargo target"),
        ('[T11]\npytest.fast = ["tests/x.py"]\n', "unknown lane"),
        ('[T11]\npytest.hooks = ["x.py"]\n', "tests/... selectors"),
        ('[T11]\nscenarios = "all"\n', "scenarios is"),
        ('[T11]\nartifacts = "yes"\n', "artifacts is true or false"),
        ('[T11]\ncoverage = "skip"\n', "coverage is"),
        ('[T11]\nledger = "deferred"\n', "ledger is"),
        ('[T11]\nupstream_unit = "later"\n', "upstream_unit is"),
        ('[T11]\nparent = "T10"\n', "only a sub-task"),
        ("[T13a]\nscenarios = []\n", "only a sub-task"),
        ('[T13a]\nparent = "T12"\n', "only a sub-task"),
        ('[T11]\nowner = "me"\n', "unknown keys ['owner']"),
        (
            '[T13a]\nparent = "T13"\nmodules = ["package.py"]\n',
            "modules lists upstream",
        ),
        ('[T11]\nmodules = ["pptx/package.py"]\n', "scopes itself to modules"),
        ("[tasks]\nscenarios = []\n", "not a task id"),
    ],
)
def test_malformed_task_evidence_is_refused(tmp_path, body, fragment):
    write_evidence(tmp_path, body)
    with pytest.raises(ct.CheckError) as raised:
        ct.load_evidence("T11", tmp_path)
    assert fragment in str(raised.value)


def test_rust_evidence_must_select_a_passing_test():
    verify = ct.verify_cargo_selected("p lib x")
    assert verify("running 0 tests\ntest result: ok. 0 passed\n")[0] is False
    ok, message = verify("test a::b ... ok\ntest a::c ... ignored\n")
    assert ok and message == "1 passed, 1 ignored"


@pytest.mark.parametrize(
    "flt, expected", [("cases::passes", 0), ("nothing_matches", 1)]
)
def test_real_rust_evidence_run_needs_a_nonzero_selection(tmp_path, flt, expected):
    root = staged_fixture(tmp_path)
    evidence = core(
        rust=[{"package": "gate-fixture", "target": "lib", "filter": flt}], pytest={}
    )
    steps = ct.gate_steps(make_manifest(public=[], tests=[]), evidence, root=root)
    step = next(s for s in steps if s.name.startswith("rust evidence"))
    assert step.argv[-1] == flt
    assert ct.run_gate([step]) == expected


def test_wheel_lane_runs_in_the_candidate_env(tmp_path):
    argv = ct.lane_argv("wheel", ["-rA"], tmp_path)
    assert argv[:4] == ["uv", "run", "--no-project", "--python"]
    assert argv[4] == str(ct.venv_python(tmp_path, ".venv-candidate"))
    assert argv[-3:] == ["scripts/test.py", "wheel", "-rA"]
    assert ct.LANES == ("standard", "wheel", "hooks", "validity")


def test_artifacts_reach_pytest_evidence_and_validity(tmp_path):
    evidence = core(artifacts=True)
    steps = ct.gate_steps(make_manifest(public=[], tests=[]), evidence, root=tmp_path)
    named = {s.name: s for s in steps}
    manifest = named["pytest evidence (hooks lane)"].env["RUSTY_PPTX_ARTIFACT_MANIFEST"]
    assert manifest in named["validity"].argv
    rust = named["rust evidence rusty-pptx-core lib xml::"]
    assert rust.env == {"RUSTY_PPTX_ARTIFACT_MANIFEST": manifest}


def test_a_rust_evidence_step_hands_its_environment_to_cargo(tmp_path):
    seen = []

    def output_runner(argv, env=None, cwd=None):
        seen.append(env)
        return 0, "test a::b ... ok\n"

    evidence = core(artifacts=True, pytest={})
    steps = ct.gate_steps(make_manifest(public=[], tests=[]), evidence, root=tmp_path)
    step = next(s for s in steps if s.name.startswith("rust evidence"))
    assert ct.run_gate([step], output_runner=output_runner) == 0
    assert "RUSTY_PPTX_ARTIFACT_MANIFEST" in seen[0]


def test_verify_pytest_ran_accepts_directory_selector():
    output = "PASSED tests/opc/test_a.py::test_x\nPASSED tests/opc/sub/test_b.py::test_y[1]\n"
    assert ct.verify_pytest_ran(["tests/opc"], what="evidence test")(output) == (
        True,
        "",
    )
    assert ct.verify_pytest_ran(["tests/opc/"])(output) == (True, "")
    ok, message = ct.verify_pytest_ran(["tests/op"], what="evidence test")(output)
    assert not ok and message == "evidence test did not run: tests/op"
    failed = output + "FAILED tests/opc/test_a.py::test_z - boom\n"
    ok, message = ct.verify_pytest_ran(["tests/opc"], what="evidence test")(failed)
    assert not ok and "evidence test tests/opc/test_a.py::test_z was FAILED" == message


def test_standard_lane_runs_on_the_release_wheel_before_the_hooks_build(tmp_path):
    names = [s.name for s in ct.build_steps(tmp_path)]
    assert names.index("release wheel in the dev env") < names.index("standard lane")
    assert names.index("standard lane") < names.index("hooks build")
    named = {s.name: s for s in ct.build_steps(tmp_path)}
    assert named["release wheel in the dev env"].argv[-2:] == [
        "scripts/oracle_envs.py",
        "dev",
    ]
    for lane in ("standard lane", "hooks lane"):
        assert named[lane].argv[-2:] == ["-n", "auto"]


def test_committed_task_evidence_covers_T07b():
    evidence = ct.load_evidence("T07b")
    assert evidence.parent == "T07" and evidence.ledger == "parent"
    assert evidence.pytest == {
        "standard": [
            "tests/test_lanes.py",
            "tests/test_divergences.py",
            "tests/test_check_task.py",
        ]
    }
    text = plan("T07b")
    assert "pytest evidence (standard lane)" in text
    assert "validate_artifacts.py" not in text


def test_rowless_default_task_message():
    text = plan("T07")
    assert "validate_artifacts.py" not in text and "--min-count" not in text
    evidence = ct.load_evidence("T07")
    assert not evidence.declared
    steps = ct.gate_steps(ct.load_manifest("T07"), evidence)
    ok, message = next(s for s in steps if s.name == "task evidence").check()
    assert not ok
    assert message.startswith("T07 declares no evidence and owns no rows")
    assert not any(s.name == "scenarios" and s.check for s in steps)


def test_a_pending_entry_fails_the_gate_of_its_due_task(tmp_path):
    write_register(
        tmp_path,
        pytest_ref("tests/t.py::a"),
        extra='id = "DIV-002"\ntitle = "b"\ninput_class = "supported"\n'
        'owner_task = "T30"\napproval = "pending"\ndue = "T99"\n'
        'pending_test = "pending (owner T30) `scn_x`"\ndelta = "d"\nscope = "s"\nrefs = []\n',
    )
    named = register_steps(tmp_path)
    ok, message = named["divergence register (due)"].check()
    assert not ok and "due at T99 and still pending: DIV-002" in message
    other = ct.gate_steps(
        make_manifest(), public(task="T98"), root=tmp_path, areas=["x"]
    )
    assert not any(s.name == "divergence register (due)" for s in other)


def test_oracle_envs_dev_installs_the_newest_wheel_over_the_running_env(
    tmp_path, monkeypatch
):
    import oracle_envs

    old, new = tmp_path / "rusty_pptx-0.1-a.whl", tmp_path / "rusty_pptx-0.1-b.whl"
    old.write_text("")
    new.write_text("")
    os.utime(old, (1, 1))
    calls = []
    monkeypatch.setattr(oracle_envs, "DIST", tmp_path)
    monkeypatch.setattr(oracle_envs, "run", lambda *cmd: calls.append(cmd))
    oracle_envs.main(["dev"])
    assert calls == [
        (
            "uv",
            "pip",
            "install",
            "--no-cache",
            "--python",
            sys.executable,
            "--reinstall",
            "--no-deps",
            new,
        )
    ]


def test_verify_pytest_ran_reads_only_the_short_summary():
    output = (
        "PASSED tests/a.py::test_x\n---- Captured stdout call ----\n"
        "SKIPPED [1] tests/gate_cases.py:10: fixture\nFAILED tests/a.py::test_x\n"
        "==== short test summary info ====\nPASSED tests/a.py::test_x\n"
    )
    assert ct.verify_pytest_ran(["tests/a.py"])(output) == (True, "")


CI_WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"
CI_STATIC = re.compile(
    r"^(cargo fmt .*|cargo build -p rusty-pptx-core .*|cargo run .* -p guard-check .*"
    r"|ruff (check|format) .*"
    r"|python scripts/check_(declarations|notices)\.py"
    r"|python scripts/\S+\.py .*(--check|--verify).*)$"
)
NOT_IN_THE_GATE = frozenset()


def ci_static_commands():
    found = set()
    for line in CI_WORKFLOW.read_text("utf-8").splitlines():
        command = re.sub(r"^\s*(- )?(run: )?(>-\s*)?", "", line)
        command = re.sub(r"^uv run (--no-sync )?", "", command).strip()
        if CI_STATIC.match(command):
            found.add(command)
    return found


def test_every_static_check_ci_runs_is_in_the_task_gate(tmp_path):
    gate = set()
    for step in ct.build_steps(tmp_path, darwin=True):
        if step.argv:
            gate.add(re.sub(r"^uv run ", "", " ".join(step.argv)))
    missing = ci_static_commands() - gate - NOT_IN_THE_GATE
    assert not missing, (
        f"CI runs {sorted(missing)} but the task gate does not: add a step to "
        "check_task.static_steps or build_steps"
    )
    assert NOT_IN_THE_GATE == frozenset()


def test_the_gate_takes_its_parallelism_from_the_environment(tmp_path):
    for step in ct.build_steps(tmp_path):
        argv = step.argv or []
        for flag, value in zip(argv, argv[1:]):
            if flag == "-n":
                assert value == "auto", (
                    "a numeric -n ignores PYTEST_XDIST_AUTO_NUM_WORKERS"
                )


def test_a_sub_task_manifest_lists_only_the_rows_of_its_modules():
    whole = ct.load_manifest("T20")
    own = whole.scoped(["pptx/package.py"])
    assert 0 < len(own.public) < len(whole.public)
    assert {r["defined_at"].split(":")[0] for r in own.public} == {
        "src/pptx/package.py"
    }
    assert own.tests == whole.tests and own.behave == whole.behave
    assert own.modules() == {"pptx/package.py"}


def test_a_sub_task_manifest_names_only_its_own_modules():
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "T20b", "--manifest"],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "pptx.parts.image" in done.stdout and "pptx.package" in done.stdout
    assert "pptx.shapes" not in done.stdout


@pytest.mark.parametrize(
    "upstream, scenario, expected",
    [
        ({"pptx/a.py": {"lines": {1}}}, {"pptx/a.py": {"lines": {1}}}, []),
        ({}, {"pptx/a.py": {"lines": {1}}}, ["upstream tests"]),
        ({"pptx/a.py": {"lines": {1}}}, {"pptx/a.py": {"lines": set()}}, ["scenarios"]),
        ({}, {}, ["upstream tests", "scenarios"]),
    ],
)
def test_coverage_over_no_measured_line_is_not_a_pass(upstream, scenario, expected):
    assert ct.unmeasured_runs(upstream, scenario) == expected


def test_a_test_gated_to_another_os_still_counts_as_listed():
    source = (REPO / "crates/rusty-pptx-core/tests/font_metrics.rs").read_text("utf-8")
    gated = ct.tests_gated_to_other_os(source, "linux")
    assert "a_font_file_truncated_while_open_is_measured_as_pillow" in gated
    assert (
        "a_font_file_truncated_while_open_is_measured_as_pillow_rendered_size" in gated
    )
    assert not ct.tests_gated_to_other_os(source, "macos") & gated


def test_gated_tests_are_found_through_stacked_attributes_only_for_other_oses():
    source = (
        '#[cfg(target_os = "windows")]\n#[test]\n#[ignore]\nfn on_windows() {}\n'
        "#[cfg(unix)]\n#[test]\nfn on_unix() {}\n"
        "#[test]\nfn everywhere() {}\n"
    )
    assert ct.tests_gated_to_other_os(source, "linux") == {"on_windows"}
    assert ct.tests_gated_to_other_os(source, "windows") == set()


def test_scenario_and_zoo_steps_pass_closing(tmp_path):
    steps = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x", "y"])
    scenarios = [s for s in steps if s.name.startswith("scenarios ")]
    assert len(scenarios) == 2
    zoo = next(s for s in steps if s.name == "zoo and setter matrix")
    for step in [*scenarios, zoo]:
        assert "--closing=T99" in step.argv, step.argv
    sub = ct.gate_steps(
        make_manifest(), public(task="T99a", parent="T99"), root=tmp_path, areas=["x"]
    )
    assert "--closing=T99" in next(s for s in sub if s.name == "scenarios x").argv
    t14 = ct.load_manifest("T14")
    t12 = ct.load_manifest("T12")
    both = ct.gate_steps(
        t14, ct.load_evidence("T14"), deferred={"ledger": [t12]}, root=tmp_path
    )
    zoo = next(s for s in both if s.name == "zoo and setter matrix")
    assert "--closing=T14,T12" in zoo.argv


def test_ledger_all_requires_empty_pending(tmp_path):
    contracts = tmp_path / "contracts"
    contracts.mkdir()
    rows = [
        {"id": "a", "owner": "T12", "evidence": ["x"]},
        {"id": "b", "owner": "T13", "evidence": ["x"]},
    ]
    (contracts / "public.json").write_text(json.dumps({"rows": rows}), "utf-8")
    (contracts / "closed-tasks.toml").write_text('closed = ["T12"]\n', "utf-8")
    (contracts / "pending-passing.txt").write_text("scenario:m:scn_a\n", "utf-8")
    (contracts / "task-evidence.toml").write_text("", "utf-8")
    ok, message = ct.check_pending_empty(tmp_path)
    assert not ok and "T13" in message and "pending-passing.txt" in message
    (contracts / "closed-tasks.toml").write_text('closed = ["T12", "T13"]\n', "utf-8")
    ok, message = ct.check_pending_empty(tmp_path)
    assert not ok and "pending-passing.txt" in message and "T13" not in message
    (contracts / "pending-passing.txt").write_text("", "utf-8")
    assert ct.check_pending_empty(tmp_path)[0]
    public_all = ct.gate_steps(
        make_manifest(), public(ledger="all"), root=tmp_path, areas=["x"]
    )
    assert "pending empty" in [s.name for s in public_all]


def pending_contracts(tmp_path, tables=""):
    contracts = tmp_path / "contracts"
    contracts.mkdir()
    rows = [{"id": "a", "owner": "T12", "evidence": ["x"]}]
    (contracts / "public.json").write_text(json.dumps({"rows": rows}), "utf-8")
    (contracts / "closed-tasks.toml").write_text('closed = ["T12"]\n', "utf-8")
    (contracts / "pending-passing.txt").write_text("", "utf-8")
    (contracts / "task-evidence.toml").write_text(tables, "utf-8")
    scenarios = tmp_path / "tests" / "oracle" / "scenarios"
    scenarios.mkdir(parents=True)
    return scenarios


def test_pending_empty_asks_the_owner_of_a_scenario_that_owns_no_public_row(tmp_path):
    scenarios = pending_contracts(tmp_path)
    assert ct.check_pending_empty(tmp_path)[0]
    (scenarios / "test_x.py").write_text(
        "from tests.oracle.harness import scenario\n\n\n"
        '@scenario(owner="T09")\ndef scn_a(m, out):\n    return 1\n',
        "utf-8",
    )
    ok, message = ct.check_pending_empty(tmp_path)
    assert not ok and "T09" in message and "closed-tasks.toml" in message


def test_a_closed_scenario_only_owner_satisfies_pending_empty(tmp_path):
    scenarios = pending_contracts(tmp_path)
    (scenarios / "test_x.py").write_text(
        "from tests.oracle.harness import scenario\n\n\n"
        '@scenario(owner="T09")\ndef scn_a(m, out):\n    return 1\n',
        "utf-8",
    )
    (tmp_path / "contracts" / "closed-tasks.toml").write_text(
        'closed = ["T09", "T12"]\n', "utf-8"
    )
    assert ct.check_pending_empty(tmp_path)[0]


def test_pending_empty_asks_the_task_whose_table_lists_a_scenario_area(tmp_path):
    pending_contracts(tmp_path, '[T07b]\nscenarios = ["only_here"]\n')
    ok, message = ct.check_pending_empty(tmp_path)
    assert not ok and "T07" in message


def test_pending_empty_ignores_a_table_with_no_scenarios(tmp_path):
    pending_contracts(tmp_path, "[T07b]\nscenarios = []\n")
    assert ct.check_pending_empty(tmp_path)[0]


@pytest.mark.parametrize(
    ("crash", "fragment"),
    [
        (["no-such-target"], "crash lists registered targets"),
        ([], "crash lists registered targets"),
        ("shape-tree", 'crash is a target list or "n/a: <reason>"'),
        ("n/a:", 'crash is a target list or "n/a: <reason>"'),
        (7, "crash lists registered targets"),
    ],
)
def test_crash_key_refuses_unknown_empty_and_malformed_values(crash, fragment):
    with pytest.raises(ct.CheckError, match=re.escape(fragment)):
        ct._check_evidence_table("T99", {"crash": crash})


def test_crash_key_accepts_registered_targets_and_a_reasoned_n_a():
    ct._check_evidence_table("T99", {"crash": ["shape-tree", "table-iterators"]})
    ct._check_evidence_table("T99", {"crash": "n/a: no binding code"})


def test_the_crash_step_follows_the_candidate_env_and_carries_the_key(tmp_path):
    def step(evidence):
        steps = ct.gate_steps(make_manifest(), evidence, root=tmp_path, areas=["x"])
        names = [s.name for s in steps]
        at = names.index("candidate env")
        assert names[at + 1] == "E0 crash matrix"
        return steps[at + 1]

    declared = step(public(crash=["table-iterators", "shape-tree"]))
    assert "--derive-from-diff" in declared.argv
    assert (
        declared.argv[declared.argv.index("--targets") + 1]
        == "table-iterators,shape-tree"
    )
    versions = [
        declared.argv[i + 1] for i, a in enumerate(declared.argv) if a == "--python"
    ]
    assert versions == ["3.9", "3.14"]
    n_a = step(public(crash="n/a: process tooling"))
    assert n_a.argv[n_a.argv.index("--n-a") + 1] == "n/a: process tooling"
    assert "--targets" not in n_a.argv
    bare = step(public())
    assert "--targets" not in bare.argv and "--n-a" not in bare.argv


@pytest.mark.parametrize(
    ("task", "target"),
    [
        ("T17", "shape-tree"),
        ("T19", "freeform-connector"),
        ("T20c", "placeholder-inheritance"),
        ("T23", "table-iterators"),
        ("T25b", "chart-categories"),
        ("T29", "action-parents"),
    ],
)
def test_the_tasks_with_a_native_walk_declare_their_crash_target(task, target):
    assert target in ct.load_evidence(task).crash


@pytest.mark.parametrize("ci", [["no-such-job"], "rust", [7]])
def test_ci_key_refuses_unknown_jobs_and_non_lists(ci):
    with pytest.raises(ct.CheckError, match="ci lists jobs of"):
        ct._check_evidence_table("T99", {"ci": ci})


def test_ci_key_names_jobs_of_the_workflow_and_adds_the_ci_step(tmp_path):
    ct._check_evidence_table("T99", {"ci": ["rust", "opc-zipfile"]})
    for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(
            [
                "git",
                "-C",
                str(tmp_path),
                "-c",
                "user.email=t@x",
                "-c",
                "user.name=t",
                *args,
            ],
            check=True,
            capture_output=True,
        )
    steps = ct.gate_steps(
        make_manifest(), public(ci=["rust"]), root=tmp_path, areas=["x"]
    )
    names = [s.name for s in steps]
    assert names[-2:] == ["ci (real run)", "coverage (E3)"]
    ok, message = next(s for s in steps if s.name == "ci (real run)").check()
    assert not ok and "no CI receipt for tree" in message
    without = ct.gate_steps(make_manifest(), public(), root=tmp_path, areas=["x"])
    assert "ci (real run)" not in [s.name for s in without]


def test_the_closed_tasks_that_lean_on_ci_declare_the_jobs():
    assert ct.load_evidence("T12").ci == ["opc-zipfile", "opc-zstd-bmi2"]
    assert ct.load_evidence("T22a").ci == ["rust"]


def test_a_cargo_target_dir_outside_the_worktree_is_refused(tmp_path):
    import oracle_envs

    repo = tmp_path / "wt"
    (repo / "target").mkdir(parents=True)
    other = tmp_path / "other" / "target"
    assert oracle_envs.foreign_target_dir(repo, {}) is None
    assert oracle_envs.foreign_target_dir(repo, {"CARGO_TARGET_DIR": "target"}) is None
    assert (
        oracle_envs.foreign_target_dir(repo, {"CARGO_TARGET_DIR": str(repo / "target")})
        is None
    )
    assert oracle_envs.foreign_target_dir(repo, {"CARGO_TARGET_DIR": str(other)})
    with pytest.raises(SystemExit, match="outside"):
        oracle_envs.refuse_foreign_target_dir(repo, {"CARGO_TARGET_DIR": str(other)})


WHOLE_SURFACE = (
    "behave full suite",
    "pending empty",
    "no pending case collected",
    "no upstream placeholder",
    "docstring gaps empty",
    "class gaps empty",
    "pyright completeness",
    "import order",
    "private lane",
    "oxml evidence current",
    "oxml ledger",
)


def surface_steps(**overrides):
    steps = ct.gate_steps(
        make_manifest(), public(ledger="all", **overrides), areas=["x"]
    )
    return {step.name: step for step in steps}


def test_ledger_all_adds_the_whole_surface_steps():
    steps = surface_steps()
    assert [n for n in WHOLE_SURFACE if n not in steps] == []
    zoo = steps["zoo and setter matrix"].argv
    assert "--rows" not in zoo and "tests/zoo" in zoo
    assert {"binding kit", "gen_stubs current"} <= set(steps)
    owned = ct.gate_steps(make_manifest(), public(), areas=["x"])
    assert not set(WHOLE_SURFACE) & {step.name for step in owned}


def test_ledger_all_runs_every_crash_target():
    argv = surface_steps()["E0 crash matrix"].argv
    assert "--all" in argv and "--derive-from-diff" not in argv
    owned = ct.gate_steps(make_manifest(), public(), areas=["x"])
    [other] = [s.argv for s in owned if s.name == "E0 crash matrix"]
    assert "--derive-from-diff" in other and "--all" not in other


@pytest.mark.parametrize(
    ("output", "passes"),
    [
        ("973/973 cases passed\n", True),
        ("FAIL features/a.feature:3: boom\n972/973 cases passed\n", False),
        ("972/972 cases passed\n", False),
        ("0/973 cases passed\n", False),
        ("", False),
    ],
)
def test_behave_full_needs_every_ledger_case(output, passes):
    assert ct.verify_behave_full(973)(output)[0] is passes


def test_behave_full_runs_every_case_through_the_overlay():
    step = surface_steps()["behave full suite"]
    assert step.argv[-3:] == ["--target", "rusty_pptx", "--all"]
    failing = ct.run_gate(
        [step], output_runner=lambda *a: (0, "972/973 cases passed\n")
    )
    assert failing == 1


def write_contract(tmp_path, name, text):
    (tmp_path / "contracts").mkdir(exist_ok=True)
    (tmp_path / "contracts" / name).write_text(text, "utf-8")


def test_a_pending_placeholder_fails_the_whole_ledger(tmp_path):
    clean = {"tests": [{"id": "t", "disposition": "covered-by:scn_real"}]}
    write_contract(tmp_path, "upstream-tests.json", json.dumps(clean))
    assert ct.check_no_placeholders(tmp_path)[0]
    planted = {"tests": [{"id": "t", "disposition": "covered-by:scn_pending_x"}]}
    write_contract(tmp_path, "upstream-tests.json", json.dumps(planted))
    ok, message = ct.check_no_placeholders(tmp_path)
    assert not ok and "scn_pending_x" in message


@pytest.mark.parametrize("name", ["docstring-gaps.txt", "class-gaps.txt"])
def test_a_listed_gap_fails_the_whole_ledger(tmp_path, name):
    write_contract(tmp_path, name, "# header\n")
    assert ct.check_gap_file(name, tmp_path)[0]
    write_contract(tmp_path, name, "# header\npptx.x: other text\n")
    ok, message = ct.check_gap_file(name, tmp_path)
    assert not ok and "1 row(s)" in message and "pptx.x" in message


@pytest.mark.parametrize(
    ("output", "passes"),
    [
        ('{"typeCompleteness": {"completenessScore": 0.564}}', True),
        ('{"typeCompleteness": {"completenessScore": 0.459}}', True),
        ('{"typeCompleteness": {"completenessScore": 0.4589}}', False),
        ('{"typeCompleteness": {}}', False),
        ("not json", False),
    ],
)
def test_pyright_completeness_is_at_least_python_pptx_s(output, passes):
    assert ct.pyright_ok(output)[0] is passes


def test_the_private_lane_needs_its_font_and_no_skip_variable(tmp_path, monkeypatch):
    monkeypatch.delenv(ct.SKIP_PRIVATE, raising=False)
    ok, message = ct.check_private_inputs(tmp_path)
    assert not ok and "calibriz.ttf" in message
    for rel in ct.PRIVATE_INPUTS:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"font")
    assert ct.check_private_inputs(tmp_path)[0]
    monkeypatch.setenv(ct.SKIP_PRIVATE, "")
    ok, message = ct.check_private_inputs(tmp_path)
    assert not ok and ct.SKIP_PRIVATE in message


def test_a_skip_in_the_private_lane_fails_it():
    step = surface_steps()["private lane"]
    assert step.env["RUSTY_PPTX_PRIVATE_LANE"] == "1"
    passed = "".join(f"PASSED {node}::t\n" for node in ct.PRIVATE_TESTS)
    summary = "=== short test summary info ===\n"
    assert step.verify(summary + passed)[0]
    ok, message = step.verify(summary + passed + "SKIPPED [1] tests/x.py: no font\n")
    assert not ok and "skipped" in message


def test_an_oxml_row_without_evidence_fails_the_whole_ledger(tmp_path):
    rows = [{"id": "pptx.oxml.x.CT_A", "evidence": ["t"]}]
    write_contract(tmp_path, "oxml.json", json.dumps({"rows": rows}))
    assert ct.check_oxml_ledger(tmp_path)[0]
    rows.append({"id": "pptx.oxml.x.CT_A.hand"})
    write_contract(tmp_path, "oxml.json", json.dumps({"rows": rows}))
    ok, message = ct.check_oxml_ledger(tmp_path)
    assert not ok and "1 oxml row(s)" in message and "CT_A.hand" in message


def test_ledger_all_runs_every_owner_s_unchanged_upstream_test(tmp_path):
    tests = [
        {
            "id": "tests/upstream_unit/src/a.py::D::a",
            "owner": "T12",
            "disposition": "run-unchanged",
        },
        {
            "id": "tests/upstream_unit/src/b.py::D::b",
            "owner": "T27",
            "disposition": "run-unchanged",
        },
        {
            "id": "tests/upstream_unit/src/c.py::D::c",
            "owner": "T27",
            "disposition": "covered-by:scn_x",
        },
    ]
    write_contract(tmp_path, "upstream-tests.json", json.dumps({"tests": tests}))
    write_contract(tmp_path, "public.json", json.dumps({"rows": []}))
    steps = ct.gate_steps(
        make_manifest(tests=[]), public(ledger="all"), root=tmp_path, areas=["x"]
    )
    [unit] = [s for s in steps if s.name == "upstream unit run-unchanged"]
    unit.prepare()
    args = pathlib.Path(unit.argv[-1]).read_text("utf-8").split()
    assert args == [tests[0]["id"], tests[1]["id"]]


def launch(tmp_path, ids, **env):
    listed = tmp_path / "ids.txt"
    listed.write_text("\n".join(ids) + "\n", "utf-8")
    return subprocess.run(
        [sys.executable, str(REPO / "scripts" / "run_upstream_unit.py")]
        + ["--target", "pptx", "--ids-file", str(listed)],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
        env=dict(os.environ, **env),
    )


NEVER_XFAILS = 'xfail(False, reason="never")'


def unchanged_ids(count):
    return [
        t["id"]
        for t in ct._load("upstream-tests.json")["tests"]
        if t["disposition"] == "run-unchanged" and "/test_util.py::" in t["id"]
    ][:count]


def test_the_launcher_fails_when_a_requested_test_is_deselected(tmp_path):
    kept, dropped = unchanged_ids(2)
    done = launch(tmp_path, [kept, dropped], PYTEST_ADDOPTS=f"--deselect={dropped}")
    assert "1 passed, 1 deselected" in done.stdout, done.stdout + done.stderr
    assert done.returncode == 1
    assert f"requested test did not pass: {dropped}" in done.stderr
    assert kept not in done.stderr


@pytest.mark.parametrize(
    "mark", ['skip(reason="broken")', 'xfail(reason="broken")', NEVER_XFAILS]
)
def test_the_launcher_passes_only_a_test_that_passed(tmp_path, mark):
    source = tmp_path / "test_sample.py"
    source.write_text(
        "import pytest\nimport pptx\n\n"
        "def test_pass():\n    assert pptx\n\n"
        f"@pytest.mark.{mark}\ndef test_other():\n    assert {mark == NEVER_XFAILS}\n",
        "utf-8",
    )
    done = launch(tmp_path, [f"{source}::test_pass", f"{source}::test_other"])
    if mark == NEVER_XFAILS:
        assert done.returncode == 0, done.stdout + done.stderr
    else:
        assert done.returncode == 1, done.stdout + done.stderr
        assert "::test_other" in done.stderr and "::test_pass" not in done.stderr


@pytest.mark.parametrize("name", ["PYTEST_ADDOPTS", "PYTEST_PLUGINS"])
def test_a_gate_step_runs_without_the_caller_s_pytest_options(monkeypatch, name):
    monkeypatch.setenv(name, "--deselect=tests/x.py::y")
    show = [sys.executable, "-c", f"import os; print({name!r} in os.environ)"]
    assert ct.default_output_runner(show)[1].strip() == "False"
    code = f"import os, sys; sys.exit({name!r} in os.environ)"
    assert ct.default_runner([sys.executable, "-c", code]) == 0
    assert ct.default_runner([sys.executable, "-c", code], {"OTHER": "1"}) == 0
    monkeypatch.setattr(ct, "PYRIGHT", show)
    assert "False" in ct.check_pyright()[1]


@pytest.mark.parametrize("owner", ["OPEN_OWNER", '"T" + "99"', "f()"])
def test_pending_empty_refuses_a_scenario_owner_it_cannot_read(tmp_path, owner):
    scenarios = pending_contracts(tmp_path)
    (scenarios / "test_x.py").write_text(
        'OPEN_OWNER = "T99"\n\n\n'
        f"@scenario(owner={owner})\ndef scn_a(m, out):\n    return 1\n",
        "utf-8",
    )
    ok, message = ct.check_pending_empty(tmp_path)
    assert not ok and "test_x.py" in message and "literal" in message


@pytest.mark.parametrize(
    ("output", "passes"),
    [
        ("differential cases collected: 2000, pending: 0\n", True),
        ("differential cases collected: 0, pending: 0\n", False),
        ("12538 tests collected\n", False),
        ("", False),
    ],
)
def test_no_pending_case_needs_the_collection_to_say_so(output, passes):
    step = surface_steps()["no pending case collected"]
    assert "--no-pending" in step.argv and "--collect-only" in step.argv
    assert not any(a.startswith("tests/") for a in step.argv)
    assert step.verify(output)[0] is passes
