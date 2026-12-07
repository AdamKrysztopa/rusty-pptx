import importlib.util
import os
import pathlib
import re
import shutil
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "check_vendor.py"
VENDOR = REPO / "vendor" / "skrifa"


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def test_vendored_skrifa_is_the_crate_plus_the_patch():
    done = run()
    assert done.returncode == 0, done.stderr


def test_a_change_to_the_vendored_tree_is_reported(tmp_path):
    copy = tmp_path / "skrifa"
    shutil.copytree(VENDOR, copy)
    with (copy / "src" / "lib.rs").open("a") as f:
        f.write("// drift\n")
    (copy / "extra.rs").write_text("\n")
    done = run("--vendor", str(copy))
    assert done.returncode == 1
    assert "differs: src/lib.rs" in done.stderr
    assert "only in the vendored tree: extra.rs" in done.stderr


PATCH = REPO / "vendor" / "skrifa-freetype-2.14.3.patch"
TEST_SCRIPT = REPO / "scripts" / "test_vendor_skrifa.py"


def run_tests(*args: str, env=None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TEST_SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


def count_added_tests(patch_text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    current = None
    for line in patch_text.splitlines():
        if line.startswith("+++ b/"):
            current = line.removeprefix("+++ b/")
        elif current and re.match(r"^\+\s*#\[test\]", line):
            counts[current] = counts.get(current, 0) + 1
    return counts


def test_every_test_the_patch_adds_is_in_a_module_the_gate_runs():
    added = count_added_tests(PATCH.read_text("utf-8"))
    listed = run_tests("--list")
    assert listed.returncode == 0, listed.stderr
    runs = {
        line.split()[0]: int(line.split()[1]) for line in listed.stdout.splitlines()
    }
    assert runs == added


def test_the_tests_the_patch_adds_to_the_vendored_crate_pass():
    done = run_tests()
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    assert (
        f"{sum(count_added_tests(PATCH.read_text('utf-8')).values())} passed"
        in done.stdout
    )


def test_the_gate_passes_under_the_denied_warnings_ci_sets():
    env = {**os.environ, "RUSTFLAGS": "-D warnings"}
    done = run_tests(env=env)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]


def test_a_failing_patch_test_fails_the_gate(tmp_path):
    copy = tmp_path / "skrifa"
    shutil.copytree(VENDOR, copy)
    path = copy / "src" / "outline" / "autohint" / "aat.rs"
    text = path.read_text("utf-8")
    assert "assert!(!accepts(&[], 10));" in text
    path.write_text(
        text.replace("assert!(!accepts(&[], 10));", "assert!(accepts(&[], 10));")
    )
    done = run_tests("--vendor", str(copy))
    assert done.returncode != 0
    assert "a_table_without_chains_or_with_chains_that_end_early" in done.stdout


def test_the_gate_reads_the_modules_and_tests_the_patch_adds():
    spec = importlib.util.spec_from_file_location("test_vendor_skrifa", TEST_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    patch = (
        "+++ b/src/a.rs\n+#[cfg(test)]\n+mod fresh {\n+    #[test]\n+    fn t() {}\n+}\n"
        "+++ b/src/b.rs\n+    #[test]\n+    fn loose() {}\n"
    )
    modules, tests = module.added(patch)
    assert modules == {"src/a.rs": {"fresh"}}
    assert tests == {"src/a.rs": 1, "src/b.rs": 1}


def test_the_counter_sees_a_test_added_to_a_new_file():
    patch = "+++ b/src/x.rs\n+#[cfg(test)]\n+    #[test]\n+    fn a() {}\n"
    assert count_added_tests(patch) == {"src/x.rs": 1}
