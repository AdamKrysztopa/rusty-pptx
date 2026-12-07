"""Properties of the whole tree that only a clash or a merge would otherwise show."""

from __future__ import annotations

import collections
import os
import pathlib
import re
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
MARKER = re.compile(rb"^(<{7}|>{7}|\|{7}) ", re.MULTILINE)


def tracked(*patterns: str) -> list[pathlib.Path]:
    listed = subprocess.run(
        [
            "git",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            *patterns,
        ],
        cwd=REPO,
        capture_output=True,
        check=True,
    ).stdout.decode()
    return [REPO / name for name in listed.split("\0") if name]


def clashing(files: list[pathlib.Path]) -> dict[str, list[str]]:
    """Test files pytest would import under one module name: those whose directory is no
    package, grouped by basename."""
    loose = collections.defaultdict(list)
    for path in files:
        if not (path.parent / "__init__.py").exists():
            loose[path.name].append(path.relative_to(REPO).as_posix())
    return {name: sorted(paths) for name, paths in loose.items() if len(paths) > 1}


def marked(files: list[pathlib.Path]) -> list[str]:
    return [
        path.relative_to(REPO).as_posix()
        for path in files
        if path.is_file() and MARKER.search(path.read_bytes())
    ]


def test_no_two_test_files_share_a_module_name():
    files = [
        path
        for path in tracked("tests/**/test_*.py", "tests/test_*.py")
        if "upstream_unit" not in path.parts
    ]
    assert files
    assert clashing(files) == {}


def test_a_shared_basename_outside_packages_is_found(tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), "REPO", tmp_path)
    files = []
    for directory in ("one", "two", "three"):
        path = tmp_path / directory / "test_same.py"
        path.parent.mkdir()
        path.touch()
        files.append(path)
    (tmp_path / "three" / "__init__.py").touch()
    assert clashing(files) == {"test_same.py": ["one/test_same.py", "two/test_same.py"]}


def test_no_file_holds_a_merge_conflict_marker():
    files = tracked("*.toml", "*.md", "*.py", "*.rs", "*.yml", "*.json", "*.txt")
    assert files
    assert marked(files) == []


def test_a_conflict_marker_is_found(tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), "REPO", tmp_path)
    bad = tmp_path / "task-evidence.toml"
    bad.write_bytes(b"[T1]\n" + b"<" * 7 + b" HEAD\na = 1\n")
    good = tmp_path / "notes.md"
    good.write_bytes(b"=======\nheading\n")
    assert marked([bad, good]) == ["task-evidence.toml"]


def test_precommit_checks_the_binding_guards():
    text = (REPO / ".pre-commit-config.yaml").read_text("utf-8")
    assert "cargo run --quiet --locked -p guard-check" in text


PLANTED = """
import sys

def test_leaves_the_limit_changed():
    sys.setrecursionlimit(sys.getrecursionlimit() + 7)

def test_sees_the_limit_it_started_with():
    assert sys.getrecursionlimit() % 10 == 0

def test_restores_what_it_found():
    before = sys.getrecursionlimit()
    sys.setrecursionlimit(before + 7)
    sys.setrecursionlimit(before)
"""


def test_a_test_that_leaves_the_recursion_limit_changed_fails(tmp_path):
    (tmp_path / "test_planted.py").write_text(PLANTED)
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.limits", "-p", "no:cacheprovider"]
        + ["-q", "-rA", str(tmp_path)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(REPO)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1, done.stdout
    assert "left the recursion limit at 1007, found 1000" in done.stdout
    assert "3 passed, 1 error" in done.stdout


def test_every_test_runs_under_the_limit_check():
    assert "tests.limits" in (REPO / "conftest.py").read_text("utf-8")
