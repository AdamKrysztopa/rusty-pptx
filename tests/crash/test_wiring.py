"""E0 wiring: the crash step is in the gate, and a native change cannot skip it."""

import pathlib
import subprocess
import sys

import pytest

from tests.crash.targets import TARGETS, has_guarded_entries

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "crash_matrix.py"
SRC = "crates/rusty-pptx-py/src"


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def checkout(tmp_path):
    git(tmp_path, "init", "-q", "-b", "feat/rusty-pptx-implementation")
    git(tmp_path, "config", "user.email", "t@example.com")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / SRC).mkdir(parents=True)
    for name in ("freeform.rs", "unrelated.rs"):
        (tmp_path / SRC / name).write_text("// base\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "task/x")
    return tmp_path


def run_script(root, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--derive-from-diff", f"--root={root}", *args],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )


def test_a_changed_file_with_a_guard_site_and_no_crash_key_fails_the_step(checkout):
    (checkout / SRC / "freeform.rs").write_text("// edited\n")
    done = run_script(checkout)
    assert done.returncode == 2, done.stdout + done.stderr
    assert "guard sites of freeform-connector" in done.stderr
    assert "does not name them" in done.stderr


def test_a_changed_site_file_passes_resolution_when_its_target_is_declared(checkout):
    (checkout / SRC / "freeform.rs").write_text("// edited\n")
    done = run_script(checkout, "--targets", "freeform-connector", "--resolve-only")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (
        done.stdout.strip().splitlines()[-1]
        == "crash-matrix targets: freeform-connector"
    )
    assert done.stderr == ""


def test_resolution_alone_builds_nothing(checkout):
    (checkout / SRC / "freeform.rs").write_text("// edited\n")
    before = (REPO / "target" / "crash-matrix").exists()
    run_script(checkout, "--targets", "freeform-connector", "--resolve-only")
    assert (REPO / "target" / "crash-matrix").exists() == before
    assert not (checkout / "target").exists()


def test_n_a_cannot_cover_a_file_that_has_a_guard_site(checkout):
    (checkout / SRC / "freeform.rs").write_text("// edited\n")
    done = run_script(checkout, "--n-a", "n/a: nothing")
    assert done.returncode == 2 and "declared n/a" in done.stderr
    assert "freeform-connector" in done.stderr


def test_n_a_cannot_cover_an_unregistered_nested_guard_site(checkout):
    site = checkout / SRC / "kit" / "new_guard.rs"
    site.parent.mkdir()
    site.write_text("#[guard_macros::guarded]\nfn helper() {}\n")
    done = run_script(checkout, "--n-a", "n/a: no target", "--resolve-only")
    assert done.returncode == 2, done.stdout + done.stderr
    assert "unmapped guard sites: kit/new_guard.rs" in done.stderr


def test_a_native_file_without_a_site_needs_a_target_or_an_n_a(checkout):
    (checkout / SRC / "unrelated.rs").write_text("// edited\n")
    done = run_script(checkout)
    assert done.returncode == 2 and "E0: native binding changed" in done.stderr
    ok = run_script(checkout, "--n-a", "n/a: no walk")
    assert ok.returncode == 0 and "crash-matrix n/a" in ok.stdout


def test_no_native_change_runs_nothing_and_says_so(checkout):
    (checkout / "docs.md").write_text("text\n")
    done = run_script(checkout, "--n-a", "n/a: process tooling")
    assert (
        done.returncode == 0 and "crash-matrix n/a: n/a: process tooling" in done.stdout
    )


def test_no_native_change_and_no_declaration_does_not_print_none(checkout):
    (checkout / "docs.md").write_text("text\n")
    done = run_script(checkout)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "None" not in done.stdout
    assert "no native binding file changed" in done.stdout


def test_the_diff_is_taken_against_the_nearest_integration_branch(checkout):
    git(checkout, "checkout", "-q", "-b", "integrate/x")
    (checkout / SRC / "freeform.rs").write_text("// done on the integration branch\n")
    git(checkout, "commit", "-qam", "wave work")
    git(checkout, "checkout", "-q", "-b", "task/y")
    (checkout / "docs.md").write_text("text\n")
    done = run_script(checkout)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "crash-matrix base: integrate/x" in done.stdout
    assert "no native binding file changed" in done.stdout


def test_a_branch_cut_from_feat_is_diffed_against_feat_and_a_tie_goes_to_feat(checkout):
    git(checkout, "branch", "integrate/x")
    (checkout / SRC / "freeform.rs").write_text("// edited\n")
    done = run_script(checkout, "--targets", "freeform-connector", "--resolve-only")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "crash-matrix base: feat/rusty-pptx-implementation" in done.stdout


def test_feature_merge_does_not_hide_a_reverted_guarded_change(checkout):
    guarded = checkout / SRC / "freeform.rs"
    docs = checkout / "docs.md"
    git(checkout, "checkout", "-q", "-b", "integrate/x")
    guarded.write_text("// integration change\n")
    git(checkout, "commit", "-qam", "wave work")
    git(checkout, "checkout", "-q", "-b", "task/y")
    guarded.write_text("// base\n")
    git(checkout, "commit", "-qam", "task reverts the wave change")
    feat = "feat/rusty-pptx-implementation"
    git(checkout, "checkout", "-q", feat)
    for milestone in range(10):
        docs.write_text(f"milestone {milestone}\n")
        git(checkout, "add", "docs.md")
        git(checkout, "commit", "-qm", "unrelated feature change")
    features = docs.read_text()
    git(checkout, "checkout", "-q", "task/y")
    docs.write_text(features)
    git(checkout, "add", "docs.md")
    tree = git(checkout, "write-tree")
    merge = git(
        checkout, "commit-tree", tree, "-p", "HEAD", "-p", feat, "-m", "merge feat"
    )
    git(checkout, "update-ref", "HEAD", merge)

    done = run_script(checkout)
    assert done.returncode == 2, done.stdout + done.stderr
    assert "crash-matrix base: integrate/x" in done.stdout
    assert "guard sites of freeform-connector" in done.stderr


def test_an_explicit_base_wins_over_the_nearest(checkout):
    git(checkout, "checkout", "-q", "-b", "integrate/x")
    (checkout / SRC / "freeform.rs").write_text("// done on the integration branch\n")
    git(checkout, "commit", "-qam", "wave work")
    git(checkout, "checkout", "-q", "-b", "task/y")
    done = run_script(checkout, "--base", "feat/rusty-pptx-implementation")
    assert done.returncode == 2 and "guard sites of freeform-connector" in done.stderr
    assert "crash-matrix base: feat/rusty-pptx-implementation" in done.stdout


def test_every_site_file_of_every_target_exists_in_the_binding():
    for target in TARGETS.values():
        for site in target.sites:
            assert (REPO / SRC / site).is_file(), (target.id, site)


def guarded_files(src: pathlib.Path) -> list:
    return sorted(
        p.relative_to(src).as_posix()
        for p in src.rglob("*.rs")
        if has_guarded_entries(p)
    )


def unmapped(src: pathlib.Path, targets: dict, excluded: dict) -> list:
    sites = {site for t in targets.values() for site in t.sites}
    return [f for f in guarded_files(src) if f not in sites and f not in excluded]


def test_every_native_file_with_guarded_entries_maps_to_a_target_or_is_excluded_with_a_reason():
    from tests.crash.targets import UNTARGETED

    assert guarded_files(REPO / SRC), "the scan found no guarded entry at all"
    left = unmapped(REPO / SRC, TARGETS, UNTARGETED)
    assert left == [], (
        f"{left} have guarded Python entries and no crash target: name them as a target's "
        "sites or list them in tests/crash/targets.py UNTARGETED with a reason"
    )


def test_the_exclusion_list_names_real_files_with_reasons_and_no_site():
    from tests.crash.targets import UNTARGETED

    sites = {site for t in TARGETS.values() for site in t.sites}
    for name, reason in UNTARGETED.items():
        assert (REPO / SRC / name).is_file(), name
        assert name not in sites, f"{name} is excluded and also a target's site"
        assert has_guarded_entries(REPO / SRC / name), (
            f"{name} has no guarded entry; delete it from UNTARGETED"
        )
        assert reason.strip(), name


def test_the_map_check_goes_red_on_a_guarded_file_nobody_maps(tmp_path):
    (tmp_path / "newwalk.rs").write_text("#[guard_macros::guarded]\nfn walk() {}\n")
    (tmp_path / "plain.rs").write_text("fn helper() {}\n")
    assert unmapped(tmp_path, TARGETS, {}) == ["newwalk.rs"]
    assert unmapped(tmp_path, TARGETS, {"newwalk.rs": "reason"}) == []


def test_guard_completeness_descends_into_nested_modules(tmp_path):
    (tmp_path / "kit").mkdir()
    (tmp_path / "kit" / "new_guard.rs").write_text(
        "    #[guard_macros::guarded_methods]\n    impl Helper {}\n"
    )
    assert unmapped(tmp_path, TARGETS, {}) == ["kit/new_guard.rs"]


@pytest.mark.parametrize(
    ("changed", "target"),
    [
        ("action.rs", "action-parents"),
        ("reclaim.rs", "reclamation"),
        ("kit/recursion.rs", "reclamation"),
        ("kit/pins.rs", "reclamation"),
        ("oxml_shapes.rs", "shape-tree"),
        ("shapetree.rs", "shape-tree"),
    ],
)
def test_the_files_where_a_walk_lives_derive_its_target(checkout, changed, target):
    (checkout / SRC / changed).parent.mkdir(exist_ok=True)
    (checkout / SRC / changed).write_text("// edited\n")
    done = run_script(checkout)
    assert done.returncode == 2 and f"guard sites of {target}" in done.stderr, (
        done.stderr
    )
