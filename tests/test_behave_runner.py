import hashlib
import json
import os
import pathlib
import subprocess
import sys
import textwrap

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import run_behave as rb


def child_env(pythonpath):
    keep = ("SYSTEMROOT", "PATH", "TEMP", "TMP")
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["PYTHONPATH"] = pythonpath
    return env


PRIVATE_LANE = (
    "features/steps/test_files/calibriz.ttf",
    "tests/private/calibriz.ttf",
    "tests/upstream_unit/src/test_files/calibriz.ttf",
)


@pytest.fixture(autouse=True, scope="module")
def private_lane_font_present():
    absent = [p for p in PRIVATE_LANE if not (REPO / p).is_file()]
    if absent:
        pytest.fail(
            "private-lane calibriz.ttf absent ("
            + ", ".join(absent)
            + "); run scripts/vendor_upstream.py",
            pytrace=False,
        )


overlay = rb.load_overlay()
LEDGER = rb.load_ledger()
FIXTURE_CASES = [
    "features/prs-coreprops.feature:12",
    "features/prs-coreprops.feature:16",
]
ACTION_CASE = "features/act-action.feature:7:13"


def view(records):
    return {
        i: (
            [s["text"] for s in r["steps"]],
            [s["status"] for s in r["steps"]],
            r["status"],
        )
        for i, r in records.items()
    }


def ids_digest(ids):
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()


@pytest.fixture(scope="module")
def oracle():
    return rb.run_cases("pptx")


@pytest.fixture(scope="module")
def sample():
    ids = sorted(LEDGER)[::97]
    assert len({LEDGER[i]["file"] for i in ids}) >= 5
    return ids


def test_oracle_passes_every_case(oracle):
    assert oracle.missing == []
    assert set(oracle.records) == set(LEDGER)
    assert len(oracle.passed()) == 973
    assert oracle.not_passed() == []


def test_ledger_steps_match_the_run(oracle):
    for case_id, record in oracle.records.items():
        assert [s["text"] for s in record["steps"]] == LEDGER[case_id]["steps"]


def test_baseline_is_current(oracle):
    hidden = rb.run_cases("pptx", hide=(rb.NO_CORE_PROPS,))
    recorded = json.loads(rb.BASELINE.read_text("utf-8"))
    assert recorded == rb.baseline_document(oracle, hidden)
    assert recorded["passed"] == recorded["total"] == 973
    assert recorded["failed"] == 0
    assert recorded["case_ids_sha256"] == ids_digest(LEDGER)


def test_missing_fixture_fails_exactly_two_cases():
    recorded = json.loads(rb.BASELINE.read_text("utf-8"))
    assert recorded["without_fixture"] == {
        "path": rb.NO_CORE_PROPS,
        "failed": FIXTURE_CASES,
    }

    assert rb.run_cases("pptx", FIXTURE_CASES).not_passed() == []

    hidden = rb.run_cases("pptx", FIXTURE_CASES, hide=(rb.NO_CORE_PROPS,))
    assert hidden.not_passed() == FIXTURE_CASES
    for record in hidden.records.values():
        assert "PackageNotFoundError" in record["error"]

    assert rb.run_cases("pptx", hide=(rb.NO_CORE_PROPS,)).not_passed() == FIXTURE_CASES


def test_overlay_is_identity_on_the_oracle(oracle):
    pristine = rb.run_cases("pptx", overlay=False)
    assert view(pristine.records) == view(oracle.records)


def test_patch_rewrites_the_literal_for_rusty_pptx_only():
    rel = "features/steps/shape.py"
    source = (REPO / rel).read_text("utf-8")
    assert overlay.apply_patches(rel, source, "pptx") == source
    patched = overlay.apply_patches(rel, source, "rusty_pptx")
    assert patched.count('"rusty_pptx.dml.line.LineFormat"') == 1
    assert patched.replace("rusty_pptx.dml", "pptx.dml") == source
    assert len(patched.splitlines()) == len(source.splitlines())


def test_every_patch_is_anchored_in_the_pristine_source():
    for entry in overlay.load_patches():
        source = (REPO / entry["file"]).read_text("utf-8")
        overlay.apply_patches(entry["file"], source, entry["target"])
        assert entry["reason"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda e: {**e, "old": '"pptx.dml.line.Nope"'},
        lambda e: {**e, "lines": [1, 10]},
        lambda e: {**e, "lines": [581, 590]},
    ],
)
def test_patch_fails_loudly_when_text_is_not_found(mutate):
    entry = overlay.load_patches()[0]
    source = (REPO / entry["file"]).read_text("utf-8")
    with pytest.raises(overlay.OverlayError):
        overlay.apply_patches(entry["file"], source, "rusty_pptx", [mutate(entry)])


def test_alias_finder_maps_the_import_root(tmp_path):
    pkg = tmp_path / "aliased_root"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "sub" / "__init__.py").write_text("VALUE = 7\n")
    (pkg / "leaf.py").write_text("class Thing: pass\n")
    script = textwrap.dedent(
        """
        import sys
        import overlay
        sys.meta_path.insert(0, overlay.AliasFinder("pptx", "aliased_root"))
        import pptx, pptx.leaf
        from pptx.sub import VALUE
        import aliased_root, aliased_root.leaf
        assert pptx is aliased_root
        assert pptx.leaf is aliased_root.leaf
        assert pptx.leaf.Thing.__module__ == "aliased_root.leaf"
        assert VALUE == 7
        try:
            import pptx.missing
        except ModuleNotFoundError as exc:
            assert exc.name == "aliased_root.missing", exc.name
        else:
            raise AssertionError("missing submodule imported")
        """
    )
    subprocess.run(
        [sys.executable, "-c", script],
        env=child_env(os.pathsep.join([str(tmp_path), str(REPO / "features-overlay")])),
        check=True,
    )


def test_install_only_rewrites_for_rusty_pptx():
    assert overlay.install("pptx") is None
    before = list(sys.meta_path)
    try:
        finder = overlay.install("rusty_pptx")
        assert (finder.source, finder.target) == ("pptx", "rusty_pptx")
        assert sys.meta_path[0] is finder
    finally:
        sys.meta_path[:] = before
    with pytest.raises(overlay.OverlayError):
        overlay.install("other")


def test_partial_staging_stages_only_the_needed_modules(sample):
    everything = {p.stem for p in rb.STEPS.glob("*.py")}
    needed = rb.modules_for([LEDGER[i] for i in sample])
    assert "helpers" in needed
    assert needed < everything
    assert rb.modules_for([LEDGER[ACTION_CASE]]) == {"action", "helpers"}


def test_partial_staging_writes_only_needed_files(tmp_path, sample):
    locations = rb.stage(tmp_path, "pptx", sample)
    staged = {p.stem for p in (tmp_path / "features" / "steps").glob("*.py")}
    assert staged == rb.modules_for([LEDGER[i] for i in sample])
    assert {p.name for p in (tmp_path / "features").glob("*.feature")} == {
        LEDGER[i]["file"] for i in sample
    }
    assert locations == sorted(rb.location(i) for i in sample)


def test_partial_dry_run_lists_the_same_cases_and_steps(sample):
    full = rb.run_cases("pptx", dry_run=True)
    partial = rb.run_cases("pptx", sample, dry_run=True)
    assert partial.missing == []
    assert view(partial.records) == view({i: full.records[i] for i in sample})
    for record in partial.records.values():
        assert "undefined" not in {s["status"] for s in record["steps"]}


def test_partial_run_results_equal_the_full_run(oracle, sample):
    partial = rb.run_cases("pptx", sample)
    assert view(partial.records) == view({i: oracle.records[i] for i in sample})
    assert partial.not_passed() == []


def test_runs_leave_the_repo_untouched():
    before = sorted(p.name for p in rb.FEATURES.iterdir())
    rb.run_cases("pptx", [ACTION_CASE])
    assert sorted(p.name for p in rb.FEATURES.iterdir()) == before
    assert not (rb.FEATURES / "_scratch").exists()


def test_committed_ratchet_is_sorted_and_known():
    listed = rb.read_ratchet()
    assert listed == sorted(set(listed))
    assert set(listed) <= set(LEDGER)


def test_ratchet_step_never_drops_a_listed_case():
    records = {
        i: {"status": s, "steps": [], "error": None}
        for i, s in {"a": "passed", "b": "failed", "c": "passed"}.items()
    }
    regressions, grown = rb.ratchet_step(["a", "b"], rb.Outcome(records, [], 0, ""))
    assert regressions == ["b"]
    assert grown == ["a", "b", "c"]


def run_cli(*args):
    return subprocess.run(
        [sys.executable, str(REPO / "scripts" / "run_behave.py"), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def test_ratchet_grows_and_never_shrinks(tmp_path):
    ids = sorted(LEDGER)
    ratchet = tmp_path / "passing.txt"
    ratchet.write_text(f"{ids[1]}\n{ids[5]}\n")

    assert rb.run_ratchet(ratchet, "pptx", None, update=False) == 0
    assert ratchet.read_text().split() == [ids[1], ids[5]]

    assert rb.run_ratchet(ratchet, "pptx", [ids[300], ids[2]], update=True) == 0
    expected = sorted([ids[1], ids[2], ids[5], ids[300]])
    assert ratchet.read_text().split() == expected

    assert rb.run_ratchet(ratchet, "pptx", [ids[2]], update=True) == 0
    assert ratchet.read_text().split() == expected


def test_ratchet_fails_on_regression_and_keeps_the_file(tmp_path, capsys):
    ratchet = tmp_path / "passing.txt"
    original = "".join(f"{i}\n" for i in sorted([FIXTURE_CASES[0], ACTION_CASE]))
    ratchet.write_text(original)
    code = rb.run_ratchet(
        ratchet,
        "pptx",
        ["features/act-action.feature:7:14"],
        update=True,
        hide=(rb.NO_CORE_PROPS,),
    )
    assert code == 1
    assert FIXTURE_CASES[0] in capsys.readouterr().err
    assert ratchet.read_text() == original


def test_bare_update_ratchet_exits_2_naming_cases(tmp_path):
    ratchet = tmp_path / "passing.txt"
    ratchet.write_text("")
    result = run_cli("--update-ratchet", "--ratchet-file", str(ratchet))
    assert result.returncode == 2
    assert "--cases @<owned ids>" in result.stderr


def test_a_ratchet_check_refuses_the_cases_it_would_ignore(tmp_path):
    ratchet = tmp_path / "passing.txt"
    ratchet.write_text("")
    result = run_cli(
        "--ratchet", "--cases", ACTION_CASE, "--ratchet-file", str(ratchet)
    )
    assert result.returncode == 2, result.stdout
    assert "--cases" in result.stderr


@pytest.mark.parametrize(
    ("oracle_run", "hidden_run"),
    [
        (rb.Outcome({ACTION_CASE: {"status": "failed"}}, [], 1, "boom"), None),
        (rb.Outcome({}, [ACTION_CASE], 1, "died"), None),
        (None, rb.Outcome({}, [ACTION_CASE], 1, "died")),
    ],
    ids=["failed case", "oracle run died", "run without the fixture died"],
)
def test_a_failing_run_records_no_baseline(
    tmp_path, monkeypatch, capsys, oracle_run, hidden_run
):
    good = rb.Outcome({ACTION_CASE: {"status": "passed"}}, [], 0, "")
    runs = iter([oracle_run or good, hidden_run or good])
    baseline = tmp_path / "baseline.json"
    baseline.write_text("kept")
    monkeypatch.setattr(rb, "BASELINE", baseline)
    monkeypatch.setattr(rb, "run_cases", lambda *a, **k: next(runs))
    assert rb.main(["--record-baseline"]) == 1
    assert baseline.read_text() == "kept"
    assert ACTION_CASE in capsys.readouterr().out


@pytest.mark.parametrize(
    "options",
    [
        ("--ratchet",),
        ("--update-ratchet",),
        ("--dry-run",),
        ("--target", "rusty_pptx", "--all"),
        ("--all",),
        ("--cases", ACTION_CASE),
        ("--no-overlay",),
        ("--hide", "fixture.pptx"),
        ("--out", "records.json"),
        ("--ratchet-file", "passing.txt"),
    ],
)
def test_record_baseline_rejects_another_run_mode(options, monkeypatch, capsys):
    def run_cases(*args, **kwargs):
        pytest.fail("conflicting run modes reached the oracle")

    monkeypatch.setattr(rb, "run_cases", run_cases)
    with pytest.raises(SystemExit) as exc:
        rb.main(["--record-baseline", *options])
    assert exc.value.code == 2
    assert "--record-baseline" in capsys.readouterr().err


def test_listed_cases_that_did_not_run_are_not_reported_as_regressions(
    tmp_path, monkeypatch, capsys
):
    ratchet = tmp_path / "passing.txt"
    ids = sorted(LEDGER)[:2]
    ratchet.write_text("".join(f"{i}\n" for i in ids))
    outcome = rb.Outcome({}, ids, 1, "ModuleNotFoundError: steps.shp_picture")
    monkeypatch.setattr(rb, "run_cases", lambda *a, **k: outcome)
    assert rb.run_ratchet(ratchet, "pptx", None, update=False) == 1
    err = capsys.readouterr().err
    assert "did not run" in err and "ModuleNotFoundError" in err
    assert "ratchet regressions" not in err


def test_empty_ratchet_passes_without_running(tmp_path):
    ratchet = tmp_path / "passing.txt"
    ratchet.write_text("")
    result = run_cli("--ratchet", "--ratchet-file", str(ratchet))
    assert result.returncode == 0
    assert "empty" in result.stdout


@pytest.mark.parametrize(
    "flags",
    [
        ["--no-overlay"],
        ["--target", "pptx"],
        ["--dry-run"],
        ["--hide", rb.NO_CORE_PROPS],
    ],
)
def test_ratchet_cli_rejects_runs_that_are_not_rusty_pptx_with_the_overlay(
    tmp_path, flags
):
    scratch = tmp_path / "passing.txt"
    scratch.write_text("")
    committed = rb.RATCHET.read_bytes()
    for ratchet_file in (scratch, rb.RATCHET):
        result = run_cli(
            "--update-ratchet",
            "--cases",
            ACTION_CASE,
            "--ratchet-file",
            str(ratchet_file),
            *flags,
        )
        assert result.returncode != 0, result.stdout
        assert "grew" not in result.stdout
    assert scratch.read_text() == ""
    assert rb.RATCHET.read_bytes() == committed


def test_committed_ratchet_refuses_other_targets():
    with pytest.raises(rb.RunError):
        rb.run_ratchet(rb.RATCHET, "pptx", [ACTION_CASE], update=True)


def test_run_without_overlay_is_oracle_only():
    with pytest.raises(rb.RunError):
        rb.run_cases("rusty_pptx", [ACTION_CASE], overlay=False)


def test_alias_never_falls_back_to_python_pptx_and_takes_identity_from_rusty_pptx(
    tmp_path,
):
    guard = textwrap.dedent(
        """
        import sys
        import overlay
        sys.modules["rusty_pptx"] = None
        overlay.install("rusty_pptx")
        try:
            import pptx
        except ModuleNotFoundError as exc:
            assert exc.name == "rusty_pptx", exc.name
        else:
            raise AssertionError("pptx imported without rusty_pptx")
        assert "pptx" not in sys.modules
        assert not any(name.startswith("pptx.") for name in sys.modules)
        """
    )
    subprocess.run(
        [sys.executable, "-c", guard],
        env=child_env(str(REPO / "features-overlay")),
        check=True,
    )

    pkg = tmp_path / "rusty_pptx"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("MARK = 'rusty'\n")
    identity = textwrap.dedent(
        """
        import sys
        import overlay
        overlay.install("rusty_pptx")
        import pptx
        import rusty_pptx
        assert pptx is rusty_pptx
        assert pptx.MARK == "rusty"
        assert pptx.__name__ == "rusty_pptx"
        assert pptx.__file__.startswith(sys.argv[1]), pptx.__file__
        assert pptx.__spec__.name == "rusty_pptx"
        assert pptx.__spec__.loader is pptx.__loader__
        """
    )
    subprocess.run(
        [sys.executable, "-c", identity, str(tmp_path)],
        env=child_env(os.pathsep.join([str(tmp_path), str(REPO / "features-overlay")])),
        check=True,
    )
