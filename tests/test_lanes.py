import importlib.util
import os
import pathlib
import re
import subprocess
import sys
import textwrap

import pytest

from tests import lanes

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "test.py"
# Loaded by path: the module name `test` is the stdlib's regression-test package.
_spec = importlib.util.spec_from_file_location("front_door", SCRIPT)
front_door = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(front_door)

PROJECT_TESTS = {
    "test_plain.py": "def test_plain():\n    pass\n",
    "test_marked.py": textwrap.dedent(
        """
        import pytest

        @pytest.mark.wheel
        def test_wheel():
            pass

        @pytest.mark.hooks
        def test_hooks():
            pass

        @pytest.mark.hooks
        def test_hooks_slow():
            pass

        @pytest.mark.validity
        def test_validity():
            pass
        """
    ),
    "hookdir/test_by_directory.py": textwrap.dedent(
        """
        raise_if_imported_outside_the_hooks_lane = __import__("os").environ["IN_HOOKS"]

        def test_in_directory():
            pass
        """
    ),
}


def project(tmp_path, problems=None, extra=None):
    """A throwaway test tree using the real plugin; `problems` maps lane -> prerequisite failure."""
    problems = problems or {}
    stubs = ", ".join(
        f"{lane!r}: (lambda: {problems.get(lane)!r})" for lane in lanes.OPT_IN
    )
    (tmp_path / "conftest.py").write_text(
        "import pathlib\n"
        "import tests.lanes as lanes\n"
        'pytest_plugins = ["tests.lanes"]\n'
        "lanes.REPO = pathlib.Path(__file__).resolve().parent\n"
        'lanes.DIRECTORY_LANES = {"hookdir": "hooks"}\n'
        'lanes.LANE_ROOTS = {"wheel": ("test_marked.py",)}\n'
        f"lanes.PREREQUISITES.update({{{stubs}}})\n"
    )
    for name, body in {**PROJECT_TESTS, **(extra or {})}.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    return tmp_path


def run(root, *args, env=None):
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rA", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PYTHONPATH": str(REPO), **(env or {})},
    )
    passed = sorted(set(re.findall(r"^PASSED \S+::(\w+)", done.stdout, re.MULTILINE)))
    return done.returncode, passed, done.stdout + done.stderr


def test_no_lane_runs_only_the_standard_lane(tmp_path):
    code, passed, _ = run(project(tmp_path))
    assert code == 0 and passed == ["test_plain"]


def test_a_marker_expression_cannot_reach_another_lane(tmp_path):
    code, passed, _ = run(project(tmp_path), "-m", "not hooks")
    assert code == 0 and passed == ["test_plain"]
    code, passed, _ = run(project(tmp_path), "-m", "wheel")
    assert code == 5 and passed == []


@pytest.mark.parametrize(
    "lane, expected",
    [
        ("wheel", ["test_wheel"]),
        ("hooks", ["test_hooks", "test_hooks_slow", "test_in_directory"]),
        ("validity", ["test_validity"]),
    ],
)
def test_an_opt_in_lane_runs_exactly_its_tests(tmp_path, lane, expected):
    env = {"IN_HOOKS": "1"} if lane == "hooks" else None
    code, passed, _ = run(project(tmp_path), "--lane", lane, env=env)
    assert code == 0 and passed == expected


def test_marker_expression_narrows_within_the_lane(tmp_path):
    code, passed, _ = run(
        project(tmp_path), "--lane", "hooks", "-k", "not slow", env={"IN_HOOKS": "1"}
    )
    assert code == 0 and passed == ["test_hooks", "test_in_directory"]


def test_directory_lane_is_never_imported_by_other_lanes(tmp_path):
    code, passed, out = run(project(tmp_path), "--lane", "wheel")
    assert code == 0 and passed == ["test_wheel"], out


@pytest.mark.parametrize("lane", lanes.OPT_IN)
def test_a_missing_prerequisite_fails_the_requested_lane(tmp_path, lane):
    root = project(tmp_path, problems={lane: "the thing is absent"})
    code, passed, out = run(root, "--lane", lane, env={"IN_HOOKS": "1"})
    assert code == 4 and passed == []
    assert f"lane {lane}: the thing is absent" in out


def test_an_on_request_file_is_collected_only_with_its_variable_or_by_name(tmp_path):
    asked = "import pytest\n\n@pytest.mark.wheel\ndef test_asked():\n    pass\n"
    root = project(tmp_path, extra={"test_asked.py": asked})
    with (root / "conftest.py").open("a") as conftest:
        conftest.write(
            'lanes.LANE_ROOTS = {"wheel": ("test_marked.py", "test_asked.py")}\n'
        )
        conftest.write('lanes.ON_REQUEST = {"test_asked.py": "ASKED"}\n')
    code, passed, out = run(root, "--lane", "wheel", env={"ASKED": ""})
    assert code == 0 and passed == ["test_wheel"], out
    code, passed, out = run(root, "--lane", "wheel", env={"ASKED": "1"})
    assert code == 0 and passed == ["test_asked", "test_wheel"], out
    # pytest never ignores a path it was given, so the file's own read of the variable fails.
    code, passed, out = run(root, "--lane", "wheel", "test_asked.py", env={"ASKED": ""})
    assert passed == ["test_asked"], out


def test_standard_lane_never_checks_opt_in_prerequisites(tmp_path):
    root = project(tmp_path, problems=dict.fromkeys(lanes.OPT_IN, "absent"))
    code, passed, _ = run(root)
    assert code == 0 and passed == ["test_plain"]


def test_an_opt_in_lane_selecting_nothing_fails(tmp_path):
    code, _, out = run(project(tmp_path), "--lane", "validity", "test_plain.py")
    assert code == 4 and "lane validity selected no tests" in out


def test_a_run_whose_tests_are_all_in_another_lane_fails(tmp_path):
    code, _, out = run(project(tmp_path), "test_marked.py::test_hooks")
    assert code != 0
    assert "selected none of the 1 collected tests; they are in lane hooks" in out


def test_wheel_lane_imports_nothing_outside_its_roots(tmp_path):
    root = project(
        tmp_path, extra={"test_needs_lxml.py": "import not_installed_here\n"}
    )
    code, passed, out = run(root, "--lane", "wheel")
    assert code == 0 and passed == ["test_wheel"], out


def test_a_wheel_test_outside_the_wheel_roots_is_an_error(tmp_path):
    stray = "import pytest\n\n@pytest.mark.wheel\ndef test_stray():\n    pass\n"
    code, _, out = run(project(tmp_path, extra={"test_stray.py": stray}))
    assert code == 4 and "test_stray.py::test_stray is a wheel test outside" in out


def test_a_test_in_two_lanes_is_an_error(tmp_path):
    both = "import pytest\n\n@pytest.mark.hooks\n@pytest.mark.wheel\ndef test_both():\n    pass\n"
    root = project(tmp_path, extra={"test_both.py": both})
    code, _, out = run(root, "test_both.py")
    assert code == 4 and "several lanes" in out


def test_hook_names_follow_every_registration():
    names = lanes.expected_hook_names()
    lib = (lanes.PY_SRC / "lib.rs").read_text("utf-8")
    direct = set(re.findall(r"_\w+_for_test", lib))
    assert direct and direct <= names
    hooks_body = lanes._fn_body(lib, "register_test_hooks")
    for module in re.findall(r"(\w+)::register\(m\)", hooks_body):
        source = (lanes.PY_SRC / f"{module}.rs").read_text("utf-8")
        body = lanes._fn_body(source, "register")
        assert (
            set(
                re.findall(
                    r"register_function(?:_as)?\(\s*m\s*,\s*(?:\"\w+\"\s*,\s*)?(?:[\w:]+::)?(\w+?)_kit",
                    body,
                )
            )
            <= names
        )


def test_hook_parser_reads_nested_modules_and_multiline_calls(tmp_path):
    (tmp_path / "lib.rs").write_text(
        "fn other() { kit::register_function(m, not_a_hook_kit)?; }\n"
        '#[cfg(feature = "test-hooks")]\n'
        "fn register_test_hooks(m: &Bound<'_, PyModule>) -> PyResult<()> {\n"
        "    inner::register(m)?;\n"
        "    kit::register_function(\n        m,\n        a::b::_spread_kit,\n    )?;\n"
        '    if true { kit::register_function_as(m, "_alias", _braced_kit)?; }\n'
        "    Ok(())\n}\n"
    )
    (tmp_path / "inner").mkdir()
    (tmp_path / "inner" / "mod.rs").write_text(
        "pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {\n"
        "    kit::register_function(m, _nested_kit)?;\n    Ok(())\n}\n"
    )
    assert lanes.expected_hook_names(tmp_path) == {"_spread", "_braced", "_nested"}


def test_hook_parser_refuses_to_find_nothing(tmp_path):
    (tmp_path / "lib.rs").write_text("fn register_test_hooks() {}\n")
    with pytest.raises(RuntimeError, match="stale"):
        lanes.expected_hook_names(tmp_path)


def repo_pytest(*args):
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )


def test_not_hooks_in_this_checkout_cannot_select_the_wheel_smoke():
    done = repo_pytest("--collect-only", "-q", "-m", "not hooks", "tests/test_smoke.py")
    assert "test_smoke.py::" not in done.stdout
    assert done.returncode == 4
    assert "they are in lane wheel" in done.stdout + done.stderr


class FakeNative:
    __test_hooks__ = True

    def __init__(self, file, names=()):
        self.__file__ = str(file)
        for name in names:
            setattr(self, name, None)


@pytest.mark.parametrize(
    "where, fragment",
    [
        (REPO / "python" / "rusty_pptx" / "_native.so", "editable build"),
        (
            pathlib.Path("/opt/elsewhere/rusty_pptx/_native.so"),
            "not installed in site-packages",
        ),
        (pathlib.Path("/v/lib/site-packages/rusty_pptx/_native.so"), None),
    ],
)
def test_wheel_lane_needs_the_installed_artifact(monkeypatch, where, fragment):
    monkeypatch.setattr(lanes, "_native", lambda: (FakeNative(where), None))
    problem = lanes.wheel_problem()
    assert problem is None if fragment is None else fragment in problem


def test_hooks_lane_needs_every_hook_and_the_sentinel(monkeypatch):
    names = sorted(lanes.expected_hook_names())
    full = FakeNative("x", names)
    monkeypatch.setattr(lanes, "_native", lambda: (full, None))
    assert lanes.hooks_problem() is None
    partial = FakeNative("x", names[1:])
    monkeypatch.setattr(lanes, "_native", lambda: (partial, None))
    assert names[0] in lanes.hooks_problem()
    full.__test_hooks__ = False
    monkeypatch.setattr(lanes, "_native", lambda: (full, None))
    assert "__test_hooks__" in lanes.hooks_problem()
    monkeypatch.setattr(lanes, "_native", lambda: (None, "does not import"))
    assert lanes.hooks_problem() == lanes.wheel_problem() == "does not import"


def test_validity_lane_names_each_missing_tool(monkeypatch, tmp_path):
    monkeypatch.setattr(lanes.shutil, "which", lambda name: None)
    monkeypatch.setattr(lanes, "VALIDATOR", REPO / "tools" / "missing.csproj")
    problem = lanes.validity_problem()
    for tool in ("LibreOffice", "dotnet", "pdftoppm", "tools/missing.csproj"):
        assert tool in problem


def test_standard_lane_never_needs_hooks():
    done = repo_pytest("--collect-only", "-q")
    assert done.returncode == 0, done.stdout[-2000:]
    files = sorted(
        {line.split("::")[0] for line in done.stdout.splitlines() if "::" in line}
    )
    assert files
    hooks = lanes.expected_hook_names() | {
        "binding_support",
        "xmlsupport",
        "__test_hooks__",
    }
    for rel in files:
        if rel == "tests/test_lanes.py":
            continue
        source = (REPO / rel).read_text("utf-8")
        used = sorted(name for name in hooks if re.search(rf"\b{name}\b", source))
        assert not used, f"{rel} is in the standard lane but uses {used}"
        assert not rel.startswith("tests/xml/"), rel


def test_front_door_builds_the_lane_command():
    assert front_door.command("hooks", ["-x", "tests/xml"]) == [
        sys.executable,
        "-m",
        "pytest",
        "--lane",
        "hooks",
        "--strict-markers",
        "-p",
        "no:cacheprovider",
        "-x",
        "tests/xml",
    ]
    assert front_door.LANES == lanes.LANES


@pytest.mark.parametrize(
    "argv", [["bogus"], ["hooks", "--lane", "wheel"], ["hooks", "--lane=wheel"]]
)
def test_front_door_rejects_unknown_lanes_and_overrides(argv):
    with pytest.raises(SystemExit):
        front_door.command(argv[0], argv[1:])


def test_front_door_runs_pytest_in_the_lane():
    done = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "standard",
            "--collect-only",
            "-q",
            "tests/test_smoke.py",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (
        done.returncode == 4 and "they are in lane wheel" in done.stdout + done.stderr
    )
    done = subprocess.run(
        [sys.executable, str(SCRIPT)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 2 and "scripts/test.py" in done.stdout
