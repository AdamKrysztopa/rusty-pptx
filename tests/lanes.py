"""Test lanes, enforced at collection (ruling R26).

    standard  the default: every test without a lane marker
    wheel     the installed release wheel (site-packages, not an editable build)
    hooks     the test-hooks build: `uv run maturin develop --release --features rusty-pptx-py/test-hooks`
    validity  LibreOffice, dotnet, poppler's pdftoppm and tools/validator

`--lane <name>` selects one lane; `scripts/test.py <lane>` is the front door. A test belongs to the
lane its marker names, or to `standard` without one; `-m` only narrows within the selected lane.
An opt-in lane fails when its prerequisites are missing or when it selects nothing; any lane fails
when every collected test belongs to another lane (a child run that forgot `--lane`).
"""

from __future__ import annotations

import importlib
import os
import pathlib
import re
import shutil
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
PY_SRC = REPO / "crates" / "rusty-pptx-py" / "src"
VALIDATOR = REPO / "tools" / "validator" / "Validator.csproj"
LANES = ("standard", "wheel", "hooks", "validity")
OPT_IN = LANES[1:]
# Every test under these directories is in the lane; other lanes never import them.
DIRECTORY_LANES = {
    "tests/xml": "hooks",
    "tests/opc": "hooks",
    "tests/binding": "hooks",
    "tests/kit": "hooks",
    "tests/dist": "wheel",
}
# The wheel lane runs in an env holding only pytest and the wheel, so it imports nothing else.
LANE_ROOTS = {
    "wheel": (
        "tests/test_smoke.py",
        "tests/test_third_party.py",
        "tests/test_t21_performance.py",
        "tests/test_readme_examples.py",
        "tests/dist",
    )
}
# A run of the whole lane collects these only while the variable naming their input is set: CI has
# no benchmark result (named on the command line, that test runs and fails without it), and churn
# is a nightly budget.
ON_REQUEST = {
    "tests/test_t21_performance.py": "RUSTY_PPTX_W2LITE_RESULTS",
    "tests/test_churn.py": "RUSTY_PPTX_CHURN_CYCLES",
}
# The T33a harnesses refuse to run where a process's memory cannot be measured
# (tests/child_watch.py), so a lane run there leaves them out; named on the command line they
# run and refuse.
MEASURED_ONLY = (
    "tests/stateful",
    "tests/test_thread_stress.py",
    "tests/test_churn.py",
    "tests/test_t33a_findings.py",
)
MEASURED_PLATFORMS = ("darwin", "linux")
HOOKS_BUILD = "uv run maturin develop --release --features rusty-pptx-py/test-hooks"


def _fn_body(source: str, name: str) -> str:
    match = re.search(rf"\bfn {name}\b[^{{]*\{{", source)
    if not match:
        return ""
    depth, start = 1, match.end()
    for at in range(start, len(source)):
        depth += {"{": 1, "}": -1}.get(source[at], 0)
        if depth == 0:
            return source[start:at]
    raise ValueError(f"unbalanced braces in fn {name}")


def _collect(src: pathlib.Path, body: str, names: set[str], seen: set[str]) -> None:
    names.update(
        re.findall(
            r"register_function(?:_as)?\(\s*m\s*,\s*(?:\"[^\"]*\"\s*,\s*)?(?:[\w:]+::)?(\w+?)_kit\s*,?\s*\)",
            body,
        )
    )
    for module in re.findall(r"\b(\w+)::register\(\s*m\s*\)", body):
        if module in seen:
            continue
        seen.add(module)
        path = src / f"{module}.rs"
        if not path.is_file():
            path = src / module / "mod.rs"
        _collect(src, _fn_body(path.read_text("utf-8"), "register"), names, seen)


def expected_hook_names(src: pathlib.Path = PY_SRC) -> frozenset[str]:
    """Every function `register_test_hooks` adds to `_native`, following `<module>::register(m)`."""
    body = _fn_body((src / "lib.rs").read_text("utf-8"), "register_test_hooks")
    names: set[str] = set()
    _collect(src, body, names, set())
    if not names:
        raise RuntimeError(f"no test hooks found under {src}: the hook parser is stale")
    return frozenset(names)


def _native():
    try:
        return importlib.import_module("rusty_pptx._native"), None
    except ImportError as error:
        return None, f"rusty_pptx._native does not import ({error})"


def wheel_problem() -> str | None:
    native, problem = _native()
    if problem:
        return problem
    path = pathlib.Path(native.__file__).resolve()
    if path.is_relative_to(REPO / "python"):
        return f"_native loads from the checkout ({path}), an editable build; install the release wheel"
    if "site-packages" not in path.parts:
        return f"_native is not installed in site-packages: {path}"
    return None


def hooks_problem() -> str | None:
    native, problem = _native()
    if problem:
        return problem
    missing = sorted(expected_hook_names() - set(dir(native)))
    if getattr(native, "__test_hooks__", None) is not True or missing:
        shown = ", ".join(missing[:5]) or "__test_hooks__ is not True"
        return f"_native is not the test-hooks build (missing {shown}); run `{HOOKS_BUILD}`"
    return None


def validity_problem() -> str | None:
    missing = []
    if not (shutil.which("soffice") or shutil.which("libreoffice")):
        missing.append("LibreOffice (soffice)")
    if not shutil.which("dotnet"):
        missing.append("dotnet")
    if not shutil.which("pdftoppm"):
        missing.append("pdftoppm (poppler)")
    if not VALIDATOR.is_file():
        missing.append(str(VALIDATOR.relative_to(REPO)))
    return f"missing {', '.join(missing)}" if missing else None


PREREQUISITES = {
    "wheel": wheel_problem,
    "hooks": hooks_problem,
    "validity": validity_problem,
}


def pytest_addoption(parser):
    parser.addoption(
        "--lane",
        choices=LANES,
        default="standard",
        help="test lane (default standard); prefer `scripts/test.py <lane>`",
    )


def pytest_configure(config):
    lane = config.getoption("--lane")
    if lane in OPT_IN:
        problem = PREREQUISITES[lane]()
        if problem:
            raise pytest.UsageError(f"lane {lane}: {problem}")


def pytest_report_header(config):
    lane = config.getoption("--lane")
    if lane == "standard":
        return f"lane: standard (opt-in lanes: {', '.join(OPT_IN)}; scripts/test.py <lane>)"
    return f"lane: {lane}"


def _rel(path) -> str | None:
    try:
        return pathlib.Path(path).resolve().relative_to(REPO).as_posix()
    except ValueError:
        return None


def _directory_lane(path) -> str | None:
    rel = _rel(path)
    for prefix, lane in DIRECTORY_LANES.items():
        if rel is not None and (rel == prefix or rel.startswith(prefix + "/")):
            return lane
    return None


def _outside_roots(rel: str, roots: tuple[str, ...]) -> bool:
    return not any(
        rel == root or rel.startswith(root + "/") or root.startswith(rel + "/")
        for root in roots
    )


def pytest_ignore_collect(collection_path, config):
    lane = config.getoption("--lane")
    directory = _directory_lane(collection_path)
    if directory is not None and directory != lane:
        return True
    rel = _rel(collection_path)
    if rel in ON_REQUEST and not os.environ.get(ON_REQUEST[rel]):
        return True
    if (
        sys.platform not in MEASURED_PLATFORMS
        and rel is not None
        and any(rel == p or rel.startswith(p + "/") for p in MEASURED_ONLY)
    ):
        return True
    if (
        lane in LANE_ROOTS
        and rel not in (None, ".")
        and _outside_roots(rel, LANE_ROOTS[lane])
    ):
        return True
    return None


def lane_of(item) -> str:
    directory = _directory_lane(item.path)
    if directory:
        item.add_marker(directory)
    marks = sorted({m.name for m in item.iter_markers() if m.name in OPT_IN})
    if len(marks) > 1:
        raise pytest.UsageError(f"{item.nodeid} is marked for several lanes: {marks}")
    lane = marks[0] if marks else "standard"
    rel = _rel(item.path)
    if lane in LANE_ROOTS and rel is not None and _outside_roots(rel, LANE_ROOTS[lane]):
        raise pytest.UsageError(
            f"{item.nodeid} is a {lane} test outside {', '.join(LANE_ROOTS[lane])}"
        )
    return lane


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    lane = config.getoption("--lane")
    kept, dropped = [], []
    for item in items:
        (kept if lane_of(item) == lane else dropped).append(item)
    if lane in OPT_IN and not kept:
        raise pytest.UsageError(f"lane {lane} selected no tests")
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept
    if dropped and not kept:
        elsewhere = ", ".join(sorted({lane_of(item) for item in dropped}))
        raise pytest.UsageError(
            f"lane {lane} selected none of the {len(dropped)} collected tests; they are in "
            f"lane {elsewhere}: a child run must pass --lane or use scripts/test.py <lane>"
        )
