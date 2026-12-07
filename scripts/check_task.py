#!/usr/bin/env python3
"""Per-task selection, coverage and verification (execution contract E1, E3, E6).

    check_task.py T<nn> --manifest   rows the task owns, with upstream locations (E1)
    check_task.py T<nn> --coverage   upstream lines/branches that no scenario reaches (E3)
    check_task.py T<nn>              the E6 gate: ordered steps, first failure stops
    check_task.py T<nn> --all        manifest, coverage, then the gate
    check_task.py T<nn> --dry-run    the gate's step plan; nothing is run or touched

T<nn> may name a sub-task (T13a). The gate's evidence steps come from contracts/task-evidence.toml
(Rust filters, pytest selectors per lane, scenario areas, artifacts, coverage and ledger
obligations); every pytest run goes through scripts/test.py <lane>. The gate rebuilds the release
wheel into .venv-candidate before any evidence is collected. Steps that depend on the differential
harness (scripts/oracle_envs.py, tests/zoo) fail with "T04 harness not present" while it is absent.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

import ci_receipt
import gen_divergences
import lane_lock
import oracle_envs

REPO = pathlib.Path(__file__).resolve().parent.parent
CONTRACTS = REPO / "contracts"
TASK_ID = re.compile(r"^T(\d{2})([a-z]?)$", re.IGNORECASE)
LANES = gen_divergences.LANES
PENDING = re.compile(r"^scn_pending_(\w+)$")
SDIST_SRC = re.compile(r"^src/(pptx/.+\.py):\d+$")
ARTIFACT_ENV = "RUSTY_PPTX_ARTIFACT_MANIFEST"
WIN = os.name == "nt"

Check = Callable[[], "tuple[bool, str]"]
# The dev environment gets the test-hooks build; the candidate env keeps the release wheel.
HOOKS_BUILD = [
    "maturin",
    "develop",
    "--release",
    "--features",
    "rusty-pptx-py/test-hooks",
]


class CheckError(Exception):
    pass


def parse_task(arg: str) -> str:
    match = TASK_ID.match(arg)
    if not match:
        raise CheckError(f"task must look like T07 or T13a, got {arg!r}")
    return f"T{match.group(1)}{match.group(2).lower()}"


def _load(name: str, root: pathlib.Path = REPO) -> dict:
    return json.loads((root / "contracts" / name).read_text("utf-8"))


@dataclass
class Manifest:
    task: str
    public: list[dict]
    oxml: list[dict]
    tests: list[dict]
    behave: list[dict]

    def owns_rows(self) -> bool:
        return bool(self.public or self.oxml or self.tests or self.behave)

    def tests_by_disposition(self) -> dict[str, list[dict]]:
        grouped: dict[str, list[dict]] = {}
        for test in self.tests:
            grouped.setdefault(test["disposition"].split(":")[0], []).append(test)
        return grouped

    def scenario_areas(self, extra=()) -> list[str]:
        areas = set(extra)
        for test in self.tests:
            kind, _, ids = test["disposition"].partition(":")
            if kind != "covered-by":
                continue
            for ident in ids.split(","):
                match = PENDING.match(ident)
                if match:
                    areas.add(match.group(1))
        return sorted(areas)

    def owned_classes(self) -> list[str]:
        return sorted(
            {
                row["id"].rsplit(".", 1)[-1]
                for row in self.public
                if row["kind"] == "class"
            }
        )

    def scoped(self, modules: list[str]) -> Manifest:
        """The rows defined in `modules` (a sub-task's own files), with every test and case kept."""
        keep = set(modules)

        def own(row: dict) -> bool:
            match = SDIST_SRC.match(row.get("defined_at", ""))
            return bool(match) and match.group(1) in keep

        return dataclasses.replace(
            self,
            public=[r for r in self.public if own(r)],
            oxml=[r for r in self.oxml if own(r)],
        )

    def modules(self) -> set[str]:
        files = set()
        for row in self.public + self.oxml:
            match = SDIST_SRC.match(row.get("defined_at", ""))
            if match:
                files.add(match.group(1))
        return files


def load_manifest(task: str, root: pathlib.Path = REPO) -> Manifest:
    return Manifest(
        task=task,
        public=[r for r in _load("public.json", root)["rows"] if r["owner"] == task],
        oxml=[r for r in _load("oxml.json", root)["rows"] if r["owner"] == task],
        tests=[
            t for t in _load("upstream-tests.json", root)["tests"] if t["owner"] == task
        ],
        behave=[c for c in _load("behave.json", root)["cases"] if c["owner"] == task],
    )


def location(row: dict) -> str:
    return row.get("defined_at") or "no upstream source line"


def render_manifest(manifest: Manifest) -> str:
    out = [f"{manifest.task} manifest"]
    out.append(f"\npublic rows ({len(manifest.public)})")
    for row in manifest.public:
        evidence = ", ".join(row.get("evidence") or []) or "no evidence yet"
        out.append(f"  {row['id']}  [{row['kind']}]  {location(row)}  ({evidence})")
    out.append(f"\noxml rows ({len(manifest.oxml)})")
    for row in manifest.oxml:
        out.append(f"  {row['id']}  [{row['kind']}]  {location(row)}")
    grouped = manifest.tests_by_disposition()
    out.append(f"\nupstream tests ({len(manifest.tests)})")
    for kind in sorted(grouped):
        out.append(f"  {kind} ({len(grouped[kind])})")
        for test in grouped[kind]:
            suffix = "" if kind != "covered-by" else f"  -> {test['disposition'][11:]}"
            out.append(f"    {test['id']}{suffix}")
    out.append(f"\nbehave cases ({len(manifest.behave)})")
    for case in manifest.behave:
        out.append(f"  {case['id']}  {case.get('name', '')}")
    return "\n".join(out)


@dataclass
class Step:
    name: str
    argv: list[str] | None = None
    check: Check | None = None
    prepare: Callable[[], None] | None = None
    cleanup: Callable[[], None] | None = None
    env: dict[str, str] | None = None
    note: str = ""
    cwd: pathlib.Path | None = None
    verify: Callable[[str], tuple[bool, str]] | None = None


# A caller's pytest options can deselect evidence while every step still exits 0.
CALLER_PYTEST = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")


def step_env(env: dict[str, str] | None = None) -> dict[str, str]:
    inherited = {k: v for k, v in os.environ.items() if k not in CALLER_PYTEST}
    return dict(inherited, **(env or {}))


def default_runner(argv: list[str], env: dict[str, str] | None = None) -> int:
    merged = step_env(env)
    return subprocess.run(argv, env=merged, cwd=REPO, check=False).returncode


def default_output_runner(
    argv: list[str], env: dict[str, str] | None = None, cwd: pathlib.Path | None = None
) -> tuple[int, str]:
    """Run `argv`, echo its output, and return (exit code, combined output)."""
    merged = step_env(env)
    done = subprocess.run(
        argv,
        env=merged,
        cwd=cwd or REPO,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(done.stdout, end="")
    return done.returncode, done.stdout


def verify_cargo_ran(paths: list[str]):
    """A cargo divergence test counts only when the run reported `test <path> ... ok`."""

    def verify(output: str) -> tuple[bool, str]:
        for path in paths:
            found = re.findall(
                rf"^test {re.escape(path)} \.\.\. (\w+)", output, re.MULTILINE
            )
            if not found:
                return False, f"divergence cargo test did not run: {path}"
            if found != ["ok"] * len(found):
                return False, f"divergence cargo test {path} was {', '.join(found)}"
        return True, ""

    return verify


PYTEST_STATUS = re.compile(r"^(PASSED|FAILED|ERROR|XFAIL|XPASS)\s+(\S+)", re.MULTILINE)


def verify_pytest_ran(ids: list[str], what: str = "divergence test"):
    """A selector counts only when `-rA` reports PASSED for every node it selected, and it
    selected at least one; skips and xfails fail. A selector is a node id, a file or a directory."""

    def selects(wanted: str, node: str) -> bool:
        if node == wanted or node.startswith((wanted + "[", wanted + "::")):
            return True
        return node.split("::")[0].startswith(wanted.rstrip("/") + "/")

    def verify(output: str) -> tuple[bool, str]:
        # -rA also echoes passing tests' captured output, which may quote other runs.
        output = output.rpartition("short test summary info")[2]
        skipped = re.search(r"^SKIPPED.*$", output, re.MULTILINE)
        if skipped:
            return False, f"{what} skipped: {skipped.group(0)}"
        statuses: dict[str, list[str]] = {}
        for status, node in PYTEST_STATUS.findall(output):
            statuses.setdefault(node, []).append(status)
        for wanted in ids:
            nodes = {n: s for n, s in statuses.items() if selects(wanted, n)}
            if not nodes:
                return False, f"{what} did not run: {wanted}"
            for node, found in nodes.items():
                if found != ["PASSED"] * len(found):
                    return False, f"{what} {node} was {', '.join(found)}"
        return True, ""

    return verify


def run_gate(steps: list[Step], runner=default_runner, output_runner=None) -> int:
    output_runner = output_runner or default_output_runner
    prepared: list[Step] = []
    try:
        for step in steps:
            print(f"\n== {step.name}")
            if step.check:
                ok, message = step.check()
                if message:
                    print(message)
                if not ok:
                    print(f"FAILED: {step.name}")
                    return 1
            if step.prepare:
                prepared.append(step)
                try:
                    step.prepare()
                except CheckError as error:
                    print(error)
                    print(f"FAILED: {step.name}")
                    return 1
            if step.note:
                print(step.note)
            if step.argv and step.verify:
                print("$ " + " ".join(step.argv))
                sys.stdout.flush()
                code, output = output_runner(step.argv, step.env, step.cwd)
                ok, message = (False, "") if code != 0 else step.verify(output)
                if message:
                    print(message)
                if not ok:
                    print(f"FAILED: {step.name}")
                    return 1
            elif step.argv:
                print("$ " + " ".join(step.argv))
                sys.stdout.flush()
                if runner(step.argv, step.env) != 0:
                    print(f"FAILED: {step.name}")
                    return 1
    finally:
        for step in prepared:
            if step.cleanup:
                step.cleanup()
    print("\nall gate steps passed")
    return 0


def clean_wheels(root: pathlib.Path) -> None:
    for wheel in (root / "dist").glob("rusty_pptx-*.whl"):
        wheel.unlink()


def plan_text(steps: list[Step]) -> str:
    """The step plan as text; reading it runs nothing and touches nothing."""
    out = []
    for number, step in enumerate(steps, 1):
        out.append(f"{number:2}. {step.name}")
        if step.argv:
            out.append("      $ " + " ".join(step.argv))
        if step.env:
            out.append("      env " + ", ".join(sorted(step.env)))
        if step.check:
            out.append("      precondition checked before running")
        if step.prepare:
            out.append("      prepare hook (runs only in a real gate)")
        if step.cleanup:
            out.append("      cleanup hook (runs only in a real gate)")
        if step.note:
            out.append(f"      note: {step.note}")
    return "\n".join(out)


def venv_python(root: pathlib.Path, name: str) -> pathlib.Path:
    return root / name / ("Scripts/python.exe" if WIN else "bin/python")


def require_harness(root: pathlib.Path, rel: str) -> Check:
    def check() -> tuple[bool, str]:
        if (root / rel).exists():
            return True, ""
        return False, f"T04 harness not present: {rel} is missing"

    return check


def _owners():
    """tests/oracle/owners.py (standard library only), loaded by path: the scripts directory is
    the only entry on sys.path here."""
    import importlib.util

    path = REPO / "tests" / "oracle" / "owners.py"
    spec = importlib.util.spec_from_file_location("oracle_owners", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_pending_empty(root: pathlib.Path = REPO) -> tuple[bool, str]:
    """A task owning every public row closes the last pending case: every owner of a row or of a
    scenario (declared, or listing its area in an evidence table) is in contracts/closed-tasks.toml
    and contracts/pending-passing.txt is empty."""
    owners = _owners()
    rows = owners.load_ledger(root).values()
    tables = owners.evidence_tables(root)
    try:
        declared = owners.declared_scenario_owners(root)
    except ValueError as error:
        return False, str(error)
    named = (
        {r["owner"] for r in rows}
        | declared
        | {t[:3] for t, table in tables.items() if table.get("scenarios")}
    )
    open_owners = sorted(named - owners.closed_tasks(root))
    listed = owners.pending_passing(root)
    problems = []
    if open_owners:
        problems.append(f"owners not in closed-tasks.toml: {', '.join(open_owners)}")
    if listed:
        problems.append(
            f"pending-passing.txt lists {len(listed)} case(s), e.g. {listed[0]}"
        )
    if problems:
        return False, "; ".join(problems)
    return True, "every owner closed, no pending case listed"


def check_ledger(rows: list[dict], kind: str = "public") -> tuple[bool, str]:
    bare = [row["id"] for row in rows if not row.get("evidence")]
    if bare:
        shown = ", ".join(bare[:5])
        return False, f"{len(bare)} {kind} row(s) have no evidence: {shown}"
    return True, f"{len(rows)} {kind} rows have evidence"


def check_oxml_ledger(root: pathlib.Path = REPO) -> tuple[bool, str]:
    return check_ledger(_load("oxml.json", root)["rows"], "oxml")


def verify_behave_full(count: int):
    """Every case of contracts/behave.json ran and passed; the ratchet is not the suite."""

    def verify(output: str) -> tuple[bool, str]:
        totals = re.findall(r"^(\d+)/(\d+) cases passed$", output, re.MULTILINE)
        if totals != [(str(count), str(count))]:
            shown = ", ".join(f"{a}/{b}" for a, b in totals) or "no total"
            return False, f"behave must pass {count}/{count} cases; reported {shown}"
        return True, ""

    return verify


def verify_no_pending(output: str) -> tuple[bool, str]:
    """The plugin itself reports a collection with differential cases and none pending."""
    found = re.search(
        r"^differential cases collected: ([1-9]\d*), pending: 0$", output, re.MULTILINE
    )
    if not found:
        return (
            False,
            "the collection did not report differential cases with none pending",
        )
    return True, ""


def check_no_placeholders(root: pathlib.Path = REPO) -> tuple[bool, str]:
    left = [
        t["disposition"]
        for t in _load("upstream-tests.json", root)["tests"]
        if "scn_pending_" in t["disposition"]
    ]
    if left:
        names = sorted(set(re.findall(r"scn_pending_\w+", " ".join(left))))
        return False, (
            f"{len(left)} upstream test(s) still covered by a placeholder: {', '.join(names)}"
        )
    return True, "no upstream test is covered by a placeholder"


def check_gap_file(name: str, root: pathlib.Path = REPO) -> tuple[bool, str]:
    """A list of rows known to differ (tests/test_surface_parity.py) is empty."""
    text = (root / "contracts" / name).read_text("utf-8")
    gaps = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    if gaps:
        return False, f"{len(gaps)} row(s) listed in contracts/{name}, e.g. {gaps[0]}"
    return True, f"contracts/{name} is empty"


# python-pptx 1.0.2's own score under pyright 1.1.414 `--verifytypes` (T30a).
PYRIGHT_BAR = 0.459
PYRIGHT = ["uv", "run", "pyright", "--verifytypes", "rusty_pptx"]
PYRIGHT += ["--ignoreexternal", "--outputjson"]


def pyright_ok(output: str) -> tuple[bool, str]:
    try:
        score = json.loads(output)["typeCompleteness"]["completenessScore"]
    except (ValueError, KeyError, TypeError):
        return False, f"pyright reported no completeness score: {output[:500]}"
    message = f"pyright type completeness {score:.1%}, bar {PYRIGHT_BAR:.1%}"
    return score >= PYRIGHT_BAR, message


def check_pyright(root: pathlib.Path = REPO) -> tuple[bool, str]:
    # Exit 1 means only "not every symbol is typed", so the score decides.
    done = subprocess.run(
        PYRIGHT, cwd=root, env=step_env(), capture_output=True, text=True, check=False
    )
    return pyright_ok(done.stdout)


SKIP_PRIVATE = "RUSTY_PPTX_SKIP_PRIVATE_LANE"
PRIVATE_INPUTS = (
    "features/steps/test_files/calibriz.ttf",
    "tests/private/calibriz.ttf",
    "tests/upstream_unit/src/test_files/calibriz.ttf",
)
PRIVATE_TESTS = (
    "tests/test_behave_runner.py",
    "tests/test_t22g_raqm.py",
    "tests/oracle/scenarios/test_text_layout.py",
)


def check_private_inputs(root: pathlib.Path = REPO) -> tuple[bool, str]:
    if SKIP_PRIVATE in os.environ:
        return False, f"{SKIP_PRIVATE} is set; unset it, the private lane must run"
    absent = [rel for rel in PRIVATE_INPUTS if not (root / rel).is_file()]
    if absent:
        return False, f"private-lane inputs absent: {', '.join(absent)}"
    return True, ""


def check_owned_in_ratchet(
    manifest: Manifest, ratchet: pathlib.Path
) -> tuple[bool, str]:
    listed = set(ratchet.read_text("utf-8").split()) if ratchet.exists() else set()
    missing = [c["id"] for c in manifest.behave if c["id"] not in listed]
    if missing:
        return False, (
            f"{len(missing)} owned case(s) not in {ratchet.name}, e.g. {missing[0]}; "
            "run scripts/run_behave.py --update-ratchet"
        )
    return True, ""


EVIDENCE_KEYS = (
    "parent",
    "modules",
    "rust",
    "pytest",
    "scenarios",
    "artifacts",
    "coverage",
    "ledger",
    "upstream_unit",
    "crash",
    "ci",
)
RUST_KEYS = {"package", "target", "filter"}
CARGO_TARGET = re.compile(r"^(lib|test:[\w-]+)$")
AREA = re.compile(r"^\w+$")
MODULE = re.compile(r"^pptx/.+\.py$")
DEFERRED = re.compile(r"^deferred to (T\d{2}[a-z]?): \S.*$")


@dataclass
class Evidence:
    """A task's obligations from contracts/task-evidence.toml."""

    task: str
    parent: str | None = None
    modules: list = field(default_factory=list)
    rust: list = field(default_factory=list)
    pytest: dict = field(default_factory=dict)
    scenarios: object = "manifest"
    artifacts: bool = True
    coverage: str = "upstream"
    ledger: str = "owned"
    upstream_unit: str = "owned"
    crash: object = None
    ci: list = field(default_factory=list)
    declared: bool = True

    @property
    def owner(self) -> str:
        """The task whose ledger rows this one works on."""
        return self.parent or self.task

    def deferred_to(self, key: str) -> str | None:
        match = DEFERRED.match(getattr(self, key))
        return match.group(1) if match else None

    def selector_count(self) -> int:
        scenarios = self.scenarios if isinstance(self.scenarios, list) else []
        return (
            len(self.rust)
            + sum(len(v) for v in self.pytest.values())
            + len(scenarios)
            + (self.scenarios == "manifest")
        )


CRASH_NA = re.compile(r"^n/a: \S")
CRASH_PYTHONS = ("3.9", "3.14")


def crash_targets() -> dict:
    """tests/crash/targets.py (standard library only), loaded by path."""
    import importlib.util

    path = REPO / "tests" / "crash" / "targets.py"
    spec = importlib.util.spec_from_file_location("crash_targets", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.TARGETS


def _check_crash_key(task: str, crash: object) -> None:
    if crash is None:
        return
    if isinstance(crash, str):
        if not CRASH_NA.match(crash):
            raise CheckError(
                f'task-evidence {task}: crash is a target list or "n/a: <reason>"'
            )
        return
    known = crash_targets()
    if not (isinstance(crash, list) and crash and all(t in known for t in crash)):
        raise CheckError(
            f"task-evidence {task}: crash lists registered targets ({', '.join(sorted(known))}); "
            f"got {crash!r}"
        )


def _check_ci_key(task: str, ci: object) -> None:
    jobs = ci_receipt.job_names((REPO / ci_receipt.WORKFLOW).read_text("utf-8"))
    if not isinstance(ci, list) or not all(j in jobs for j in ci):
        raise CheckError(
            f"task-evidence {task}: ci lists jobs of {ci_receipt.WORKFLOW} ({', '.join(jobs)}); got {ci!r}"
        )


def _check_evidence_table(task: str, table: dict) -> None:
    unknown = sorted(set(table) - set(EVIDENCE_KEYS))
    if unknown:
        raise CheckError(f"task-evidence {task}: unknown keys {unknown}")
    for sel in table.get("rust", []):
        if (
            not isinstance(sel, dict)
            or not set(sel) <= RUST_KEYS
            or "package" not in sel
        ):
            raise CheckError(
                f"task-evidence {task}: rust selector needs package [, target, filter]: {sel!r}"
            )
        if "target" in sel and not CARGO_TARGET.match(sel["target"]):
            raise CheckError(
                f"task-evidence {task}: cargo target must be lib or test:<name>"
            )
    for lane, selectors in table.get("pytest", {}).items():
        if lane not in LANES:
            raise CheckError(f"task-evidence {task}: unknown lane {lane!r}")
        if not selectors or not all(
            isinstance(s, str) and s.startswith("tests/") for s in selectors
        ):
            raise CheckError(
                f"task-evidence {task}: pytest.{lane} lists tests/... selectors"
            )
    modules = table.get("modules", [])
    if not isinstance(modules, list) or not all(
        isinstance(m, str) and MODULE.match(m) for m in modules
    ):
        raise CheckError(
            f"task-evidence {task}: modules lists upstream files such as pptx/package.py"
        )
    if modules and "parent" not in table:
        raise CheckError(
            f"task-evidence {task}: only a sub-task scopes itself to modules"
        )
    scenarios = table.get("scenarios", "manifest")
    if scenarios != "manifest" and not (
        isinstance(scenarios, list) and all(AREA.match(a) for a in scenarios)
    ):
        raise CheckError(
            f'task-evidence {task}: scenarios is "manifest" or a list of areas'
        )
    if not isinstance(table.get("artifacts", True), bool):
        raise CheckError(f"task-evidence {task}: artifacts is true or false")
    coverage = table.get("coverage", "upstream")
    if coverage != "upstream" and not re.match(r"^n/a: \S", coverage):
        raise CheckError(
            f'task-evidence {task}: coverage is "upstream" or "n/a: <reason>"'
        )
    ledger = table.get("ledger", "owned")
    if ledger not in ("owned", "all", "parent") and not DEFERRED.match(ledger):
        raise CheckError(
            f'task-evidence {task}: ledger is "owned", "all", "parent" or "deferred to T<nn>: <reason>"'
        )
    unit = table.get("upstream_unit", "owned")
    if unit != "owned" and not DEFERRED.match(unit):
        raise CheckError(
            f'task-evidence {task}: upstream_unit is "owned" or "deferred to T<nn>: <reason>"'
        )
    _check_crash_key(task, table.get("crash"))
    _check_ci_key(task, table.get("ci", []))
    base = task[:3]
    if task == "default":
        return
    if (task != base) != ("parent" in table) or table.get("parent", base) != base:
        raise CheckError(
            f"task-evidence {task}: a sub-task, and only a sub-task, names parent = {base!r}"
        )
    if ledger == "parent" and "parent" not in table:
        raise CheckError(f'task-evidence {task}: ledger = "parent" needs a parent')


def load_evidence_tables(root: pathlib.Path = REPO) -> dict[str, dict]:
    path = root / "contracts" / "task-evidence.toml"
    if not path.is_file():
        raise CheckError("contracts/task-evidence.toml is missing")
    data = tomllib.loads(path.read_text("utf-8"))
    default = data.pop("default", None)
    if default is None:
        raise CheckError("task-evidence: no [default] table")
    if "parent" in default:
        raise CheckError("task-evidence: [default] cannot name a parent")
    _check_evidence_table("default", default)
    tables = {}
    for task, table in data.items():
        if not re.match(r"^T\d{2}[a-z]?$", task):
            raise CheckError(f"task-evidence: {task!r} is not a task id")
        _check_evidence_table(task, table)
        tables[task] = {**default, **table}
    tables["default"] = default
    return tables


def load_evidence(task: str, root: pathlib.Path = REPO) -> Evidence:
    tables = load_evidence_tables(root)
    if task in tables:
        return Evidence(task=task, **tables[task])
    if len(task) > 3:
        raise CheckError(
            f"sub-task {task} has no table in contracts/task-evidence.toml; declare its evidence"
        )
    return Evidence(task=task, declared=False, **tables["default"])


def deferred_into(task: str, key: str, root: pathlib.Path = REPO) -> list[str]:
    """Tasks whose `key` obligation ("ledger" or "upstream_unit") is deferred to `task`."""
    tables = load_evidence_tables(root)
    return sorted(
        other
        for other, table in tables.items()
        if other != "default"
        and DEFERRED.match(table.get(key, ""))
        and DEFERRED.match(table[key]).group(1) == task
    )


def list_cargo_tests(
    package: str, target: str | None = None, cwd: pathlib.Path = REPO
) -> set[str]:
    """Every test path `cargo test -p <package> [target] -- --list` reports."""
    done = subprocess.run(
        ["cargo", "test", "-p", package, *cargo_target_args(target), "--locked"]
        + ["--", "--list"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise CheckError(f"cargo test -p {package} -- --list failed:\n{done.stderr}")
    names = set()
    for line in done.stdout.splitlines():
        found = re.match(r"^(.+): test$", line)
        if found:
            names.add(found.group(1))
    if target and target.startswith("test:"):
        source = (
            cwd / "crates" / package / "tests" / f"{target.removeprefix('test:')}.rs"
        )
        if source.is_file():
            names |= tests_gated_to_other_os(source.read_text("utf-8"), HOST_OS)
    return names


HOST_OS = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
GATED_TEST = re.compile(
    r'#\[cfg\(target_os = "(\w+)"\)\]\s*(?:#\[[^\]]*\]\s*)*fn (\w+)'
)


def tests_gated_to_other_os(source: str, host: str) -> set[str]:
    """Tests a `cfg(target_os)` hides from `--list` on this host still exist in the source."""
    return {name for os_name, name in GATED_TEST.findall(source) if os_name != host}


def cargo_target_args(target: str | None) -> list[str]:
    if target is None:
        return []
    if target == "lib":
        return ["--lib"]
    return ["--test", target.removeprefix("test:")]


def cargo_ids_exist(
    package: str, target: str, paths: list[str], cwd: pathlib.Path = REPO
) -> tuple[bool, str]:
    """A divergence test that no longer exists must fail the gate: `--exact` on a missing name passes."""
    try:
        known = list_cargo_tests(package, target, cwd)
    except CheckError as error:
        return False, str(error)
    absent = [path for path in paths if path not in known]
    if absent:
        return False, (
            f"divergence register: no such cargo test in {package}: {', '.join(absent)}"
        )
    return True, ""


def verify_cargo_selected(label: str):
    """A Rust evidence filter counts only when it ran at least one test that passed."""

    def verify(output: str) -> tuple[bool, str]:
        results = re.findall(r"^test \S+ \.\.\. (\w+)", output, re.MULTILINE)
        passed = results.count("ok")
        if not passed:
            return False, f"rust evidence {label} selected no passing test"
        ignored = results.count("ignored")
        return True, f"{passed} passed" + (f", {ignored} ignored" if ignored else "")

    return verify


def lane_argv(lane: str, args: list[str], root: pathlib.Path) -> list[str]:
    """scripts/test.py <lane>: the wheel lane in the candidate env, the others in the dev env."""
    if lane == "wheel":
        python = str(venv_python(root, ".venv-candidate"))
        return ["uv", "run", "--no-project", "--python", python, "--with", "pytest"] + [
            "python",
            "scripts/test.py",
            lane,
            *args,
        ]
    return ["uv", "run", "python", "scripts/test.py", lane, *args]


def _note(name: str, text: str) -> Step:
    return Step(name, note=text)


def _fail(name: str, text: str) -> Step:
    return Step(name, check=lambda: (False, text))


def static_steps(
    root: pathlib.Path, darwin: bool = sys.platform == "darwin"
) -> list[Step]:
    """The lint and generated-file checks CI runs, here on this host only (one OS, one CPython).
    What other cells prove comes from the real CI run: a task's `ci` evidence key."""
    uv = ["uv", "run"]
    steps = [
        Step("cargo fmt", ["cargo", "fmt", "--all", "--check"]),
        Step("ruff check", uv + ["ruff", "check", "."]),
        Step("ruff format", uv + ["ruff", "format", "--check", "."]),
        Step(
            "declaration modules",
            uv + ["python", "scripts/check_declarations.py"],
        ),
        Step("third-party notices", uv + ["python", "scripts/check_notices.py"]),
        Step("binding kit", uv + ["python", "scripts/check_bindings.py"]),
        Step(
            "FAST schema current",
            uv + ["python", "scripts/gen_fast_schema.py", "--check"],
        ),
        Step(
            "private signatures current",
            uv + ["python", "scripts/gen_private_signatures.py", "--check"],
        ),
        Step(
            "pristine fixtures",
            uv + ["python", "scripts/vendor_upstream.py", "--verify"],
        ),
        Step(
            "core without the Python binding",
            ["cargo", "build", "-p", "rusty-pptx-core", "--no-default-features"]
            + ["--locked"],
        ),
        Step(
            "guard coverage",
            ["cargo", "run", "--quiet", "--locked", "-p", "guard-check", "--"]
            + ["crates/rusty-pptx-py/src", "crates/guard-check/allow.txt"],
        ),
    ]
    for script in (
        "gen_oxml",
        "gen_chart_templates",
        "gen_printable",
        "gen_stubs",
        "gen_docstrings",
        "gen_atoms",
    ):
        steps.append(
            Step(
                f"{script} current", uv + ["python", f"scripts/{script}.py", "--check"]
            )
        )
    font_checks = [
        ["gen_font_expected.py", "--check"],
        ["gen_font_mutants.py", "--check"],
        ["gen_font_bitmaps.py", "--check"],
        ["gen_font_corpora.py", "--check", "--outcomes"],
    ]
    for script, *flags in font_checks:
        name = f"{script[:-3]} current"
        if darwin:
            steps.append(Step(name, uv + ["python", f"scripts/{script}", *flags]))
        else:
            steps.append(
                _note(name, "skipped off macOS: expectations are Pillow-on-macOS")
            )
    return steps


def build_steps(
    root: pathlib.Path, darwin: bool = sys.platform == "darwin"
) -> list[Step]:
    uv = ["uv", "run"]
    candidate_env = require_harness(root, "scripts/oracle_envs.py")
    clippy = ["cargo", "clippy", "--workspace", "--all-targets", "--locked"]
    static = static_steps(root, darwin)
    # `gen_chart_templates` reads python-pptx from this environment.
    oracle_env = Step(
        "oracle env",
        uv + ["python", "scripts/oracle_envs.py", "oracle"],
        check=candidate_env,
    )
    at = next(i for i, step in enumerate(static) if step.name == "gen_oxml current")
    return (
        static[:at]
        + [oracle_env]
        + static[at:]
        + [
            Step("vendor upstream", uv + ["python", "scripts/vendor_upstream.py"]),
            Step("contracts", uv + ["python", "scripts/gen_contracts.py", "--check"]),
            Step(
                "divergence doc",
                uv + ["python", "scripts/gen_divergences.py", "--check"],
            ),
            Step("cargo test", ["cargo", "test", "--workspace", "--locked"]),
            Step("cargo clippy", clippy + ["--", "-D", "warnings"]),
            Step(
                "cargo clippy (test-hooks)",
                clippy
                + ["--features", "rusty-pptx-py/test-hooks", "--", "-D", "warnings"],
            ),
            Step(
                "candidate env",
                uv + ["python", "scripts/oracle_envs.py", "candidate", "--build"],
                check=candidate_env,
                prepare=lambda: clean_wheels(root),
            ),
            Step("wheel lane", lane_argv("wheel", [], root)),
            Step(
                "release wheel in the dev env",
                uv + ["python", "scripts/oracle_envs.py", "dev"],
                check=candidate_env,
            ),
            Step("standard lane", lane_argv("standard", ["-n", "auto"], root)),
            Step("hooks build", uv + HOOKS_BUILD),
            Step("hooks lane", lane_argv("hooks", ["-n", "auto"], root)),
        ]
    )


def whole_surface_steps(root: pathlib.Path) -> list[Step]:
    """What `ledger = "all"` asks beyond the owned-row steps, the zoo over every class and
    the binding kit lint."""
    uv = ["uv", "run"]

    def behave_total(output: str) -> tuple[bool, str]:
        return verify_behave_full(len(_load("behave.json", root)["cases"]))(output)

    return [
        Step(
            "behave full suite",
            uv + ["python", "scripts/run_behave.py", "--target", "rusty_pptx", "--all"],
            cwd=root,
            verify=behave_total,
        ),
        Step("pending empty", check=lambda: check_pending_empty(root)),
        Step(
            "no pending case collected",
            lane_argv("standard", ["--collect-only", "-q", "--no-pending"], root),
            cwd=root,
            verify=verify_no_pending,
        ),
        Step("no upstream placeholder", check=lambda: check_no_placeholders(root)),
        Step(
            "docstring gaps empty",
            check=lambda: check_gap_file("docstring-gaps.txt", root),
        ),
        Step(
            "class gaps empty",
            check=lambda: check_gap_file("class-gaps.txt", root),
        ),
        Step("pyright completeness", check=lambda: check_pyright(root)),
        Step(
            "import order",
            lane_argv("standard", ["-rA", "tests/test_import_order.py"], root),
            cwd=root,
            verify=verify_pytest_ran(
                ["tests/test_import_order.py"], "import order test"
            ),
        ),
        Step(
            "private lane",
            lane_argv("standard", ["-rA", *PRIVATE_TESTS], root),
            check=lambda: check_private_inputs(root),
            env={"RUSTY_PPTX_PRIVATE_LANE": "1"},
            cwd=root,
            verify=verify_pytest_ran(list(PRIVATE_TESTS), "private-lane test"),
        ),
        Step(
            "oxml evidence current",
            uv + ["python", "scripts/gen_oxml_evidence.py", "--check"],
        ),
        Step("oxml ledger", check=lambda: check_oxml_ledger(root)),
    ]


def evidence_steps(
    evidence: Evidence, root: pathlib.Path, env: dict[str, str] | None
) -> list[Step]:
    steps = []
    if not evidence.selector_count():
        steps.append(
            _fail(
                "task evidence",
                f"{evidence.task} declares no evidence selector in contracts/task-evidence.toml",
            )
        )
    for sel in evidence.rust:
        target = sel.get("target")
        flt = sel.get("filter", "")
        label = (
            f"{sel['package']}{'' if target is None else ' ' + target} {flt or '(all)'}"
        )
        steps.append(
            Step(
                f"rust evidence {label}",
                ["cargo", "test", "-p", sel["package"], *cargo_target_args(target)]
                + ["--locked", "--"]
                + ([flt] if flt else []),
                cwd=root,
                env=env,
                verify=verify_cargo_selected(label),
            )
        )
    for lane, selectors in evidence.pytest.items():
        steps.append(
            Step(
                f"pytest evidence ({lane} lane)",
                lane_argv(lane, ["-rA", *selectors], root),
                cwd=root,
                env=env,
                verify=verify_pytest_ran(selectors, what="evidence test"),
            )
        )
    return steps


def scenario_steps(
    task: str,
    areas: list[str],
    root: pathlib.Path,
    env: dict[str, str] | None,
    closing: str,
) -> list[Step]:
    """One step per area; `closing` names the tasks the run treats as closed, so a case they
    own alone must agree instead of reporting xfail."""
    steps = []
    for area in areas:
        rel = f"tests/oracle/scenarios/test_{area}.py"

        def present(rel=rel, area=area) -> tuple[bool, str]:
            if (root / rel).is_file():
                return True, ""
            return False, f"no scenarios for area {area}: {rel} does not exist"

        steps.append(
            Step(
                f"scenarios {area}",
                lane_argv("standard", [f"--closing={closing}", rel], root),
                check=present,
                env=env,
            )
        )
    return steps


def crash_step(evidence: Evidence, root: pathlib.Path) -> Step:
    """E0: the crash matrix on the oldest and newest interpreters, right after the candidate wheel
    exists. The script adds the targets whose guard sites sit in a file this branch changed, and
    fails a native change that selects none."""
    argv = ["uv", "run", "python", "scripts/crash_matrix.py"]
    # The task that closes the whole ledger runs the matrix whole, whatever its diff touched.
    argv.append("--all" if evidence.ledger == "all" else "--derive-from-diff")
    if isinstance(evidence.crash, list):
        argv += ["--targets", ",".join(evidence.crash)]
    elif isinstance(evidence.crash, str):
        argv += ["--n-a", evidence.crash]
    for version in CRASH_PYTHONS:
        argv += ["--python", version]
    return Step("E0 crash matrix", argv, cwd=root)


def register_steps(root: pathlib.Path, task: str) -> list[Step]:
    try:
        entries = gen_divergences.load_entries(root)
    except gen_divergences.RegisterError as error:
        return [_fail("divergence register", str(error))]
    pending = [e["id"] for e in entries if not e["refs"] or e["approval"] == "pending"]
    overdue = [e["id"] for e in entries if e.get("due") == task and e["id"] in pending]
    lanes: dict[str, list[str]] = {}
    cargo: dict[tuple[str, str], list[str]] = {}
    for entry in entries:
        for ref in entry["refs"]:
            if ref["kind"] == "pytest":
                lanes.setdefault(ref["lane"], []).append(ref["node"])
            else:
                cargo.setdefault((ref["package"], ref["target"]), []).append(
                    ref["path"]
                )
    steps = [
        _note(
            "divergence register",
            f"{len(entries)} entries; pending test or approval: {', '.join(pending) or 'none'}",
        )
    ]
    if overdue:
        steps.append(
            _fail(
                "divergence register (due)",
                f"due at {task} and still pending: {', '.join(overdue)}; settle the "
                "approval or the test, or move `due` with a controller ruling",
            )
        )
    for lane, nodes in lanes.items():
        steps.append(
            Step(
                f"divergence register ({lane} lane)",
                lane_argv(lane, ["-rA", *nodes], root),
                cwd=root,
                verify=verify_pytest_ran(nodes),
            )
        )
    for (package, target), paths in cargo.items():
        suffix = "" if target == "lib" else f" {target}"
        steps.append(
            Step(
                f"divergence register (cargo {package}{suffix})",
                ["cargo", "test", "-p", package, *cargo_target_args(target), "--locked"]
                + ["--", *paths, "--exact"],
                check=lambda p=package, t=target, ps=paths: cargo_ids_exist(
                    p, t, ps, root
                ),
                cwd=root,
                verify=verify_cargo_ran(paths),
            )
        )
    return steps


def gate_steps(
    manifest: Manifest,
    evidence: Evidence,
    *,
    root: pathlib.Path = REPO,
    areas: list[str] | None = None,
    deferred: dict[str, list[Manifest]] | None = None,
) -> list[Step]:
    """The E6 gate for `evidence.task`; `manifest` holds the rows of `evidence.owner`.

    `deferred` maps "ledger" / "upstream_unit" to the manifests of tasks deferring that
    obligation to this one.
    """
    task = evidence.task
    deferred = deferred or {}
    work = root / "target" / "check_task" / task
    scratch = (
        pathlib.Path(tempfile.gettempdir())
        / f"check_task-{task}-{uuid.uuid4().hex[:8]}"
    )
    artifacts = scratch / "artifacts.txt"
    uv = ["uv", "run"]
    env = {ARTIFACT_ENV: str(artifacts)} if evidence.artifacts else None
    steps = build_steps(root)
    at = next(i for i, s in enumerate(steps) if s.name == "candidate env")
    steps.insert(at + 1, crash_step(evidence, root))
    if not evidence.declared and not manifest.owns_rows():
        steps.append(
            _fail(
                "task evidence",
                f"{task} declares no evidence and owns no rows: "
                "give it a table in contracts/task-evidence.toml",
            )
        )
        evidence = dataclasses.replace(evidence, scenarios=[], artifacts=False)
        env = None

    if evidence.artifacts:

        def reset() -> None:
            shutil.rmtree(scratch, ignore_errors=True)
            scratch.mkdir(parents=True)

        steps.append(
            Step(
                "artifact manifest",
                note=f"saved packages are listed in {artifacts}",
                prepare=reset,
                cleanup=lambda: shutil.rmtree(scratch, ignore_errors=True),
            )
        )

    steps += evidence_steps(evidence, root, env)

    wanted = declared_areas(evidence, manifest, areas or [])
    if evidence.scenarios == "manifest" and not wanted:
        steps.append(
            _fail(
                "scenarios",
                f"{task} owns rows but no scenario area is known; pass --area <name> "
                "or declare scenarios in contracts/task-evidence.toml",
            )
        )
    elif not wanted:
        steps.append(_note("scenarios", f"none declared for {task}"))
    undeclared = sorted(set(manifest.scenario_areas()) - set(wanted))
    if evidence.scenarios != "manifest" and undeclared:
        steps.append(
            _note(
                "scenario placeholders",
                f"not {task}'s evidence: {', '.join(undeclared)} "
                "(their upstream tests stay covered-by pending)",
            )
        )
    steps += scenario_steps(task, wanted, root, env, evidence.owner)

    rows_task = evidence.ledger in ("owned", "all")
    receiving = deferred.get("ledger", [])
    public = manifest.public + [r for m in receiving for r in m.public]
    if evidence.ledger == "parent":
        steps.append(
            _note(
                "ledger rows",
                f"rows of {evidence.owner} close at {evidence.owner}'s gate: zoo, upstream unit, "
                "behave owned cases and surface ledger are not run here",
            )
        )
    elif public and rows_task:
        selection = ",".join([manifest.task] + [m.task for m in receiving])
        steps.append(
            Step(
                "zoo and setter matrix",
                lane_argv(
                    "standard",
                    [f"--closing={selection}", "tests/zoo"]
                    + ([] if evidence.ledger == "all" else ["--rows", selection]),
                    root,
                ),
                check=require_harness(root, "tests/zoo"),
            )
        )
    elif rows_task:
        steps.append(_note("zoo and setter matrix", "skipped: no owned public rows"))

    unit_to = evidence.deferred_to("upstream_unit")
    if evidence.ledger != "parent":
        own = (
            [] if unit_to else manifest.tests_by_disposition().get("run-unchanged", [])
        )
        received = [
            t
            for m in deferred.get("upstream_unit", [])
            for t in m.tests_by_disposition().get("run-unchanged", [])
        ]
        unchanged = own + received
        if unit_to:
            steps.append(
                _note(
                    "upstream unit run-unchanged", f"own tests {evidence.upstream_unit}"
                )
            )
        whole = evidence.ledger == "all"
        if unchanged or whole:
            args_file = work / "upstream-unit.args"

            def write_ids() -> None:
                tests = unchanged
                if whole:
                    tests = [
                        t
                        for t in _load("upstream-tests.json", root)["tests"]
                        if t["disposition"] == "run-unchanged"
                    ]
                args_file.parent.mkdir(parents=True, exist_ok=True)
                args_file.write_text("\n".join(t["id"] for t in tests) + "\n", "utf-8")

            steps.append(
                Step(
                    "upstream unit run-unchanged",
                    uv
                    + [
                        "python",
                        "scripts/run_upstream_unit.py",
                        "--target",
                        "rusty_pptx",
                    ]
                    + ["--ids-file", str(args_file)],
                    prepare=write_ids,
                )
            )
        elif not unit_to:
            steps.append(
                _note(
                    "upstream unit run-unchanged",
                    "skipped: no run-unchanged tests owned",
                )
            )

    ratchet = CONTRACTS / "behave-passing.txt"
    steps.append(
        Step("behave ratchet", uv + ["python", "scripts/run_behave.py", "--ratchet"])
    )
    if manifest.behave and evidence.ledger != "parent":
        cases_file = work / "behave-cases.txt"

        def write_cases() -> None:
            cases_file.parent.mkdir(parents=True, exist_ok=True)
            cases_file.write_text(
                "\n".join(c["id"] for c in manifest.behave) + "\n", "utf-8"
            )

        steps.append(
            Step(
                "behave owned cases",
                uv
                + ["python", "scripts/run_behave.py", "--target", "rusty_pptx"]
                + ["--cases", f"@{cases_file}"],
                check=lambda: check_owned_in_ratchet(manifest, ratchet),
                prepare=write_cases,
            )
        )
    elif evidence.ledger != "parent":
        steps.append(_note("behave owned cases", "skipped: no owned behave cases"))

    ledger_to = evidence.deferred_to("ledger")
    if evidence.ledger == "all":
        every = _load("public.json", root)["rows"]
        steps.append(Step("surface ledger", check=lambda: check_ledger(every)))
        steps += whole_surface_steps(root)
    elif evidence.ledger == "owned":
        steps.append(Step("surface ledger", check=lambda: check_ledger(public)))
    elif ledger_to:
        steps.append(
            _note(
                "surface ledger",
                f"{len(manifest.public)} public rows {evidence.ledger}",
            )
        )

    steps += register_steps(root, task)

    if evidence.artifacts:
        steps.append(
            Step(
                "validity",
                uv
                + ["python", "scripts/validate_artifacts.py", str(artifacts)]
                + ["--min-count", "1"],
            )
        )
    else:
        steps.append(
            _note(
                "validity",
                f"n/a: {task} declares no saved artifacts (artifacts = false)",
            )
        )
    if evidence.ci:
        steps.append(
            Step(
                "ci (real run)",
                check=lambda: ci_receipt.gate(root, evidence.ci, task, evidence.owner),
            )
        )
    steps.append(
        _note(
            "coverage (E3)",
            f"check_task.py {task} --coverage"
            if evidence.coverage == "upstream"
            else evidence.coverage,
        )
    )
    return steps


def declared_areas(
    evidence: Evidence, manifest: Manifest, extra: list[str]
) -> list[str]:
    if evidence.scenarios == "manifest":
        return manifest.scenario_areas(extra)
    return sorted(set(evidence.scenarios) | set(extra))


def read_coverage(data_file: pathlib.Path, modules: set[str]) -> dict[str, dict]:
    import coverage

    data = coverage.CoverageData(basename=str(data_file))
    data.read()
    measured = {}
    for name in data.measured_files():
        rel = name.replace("\\", "/").rpartition("site-packages/")[2]
        if rel not in modules:
            continue
        arcs = {(a, b) for a, b in (data.arcs(name) or []) if a > 0 and b > 0}
        lines = set(data.lines(name) or [])
        entry = measured.setdefault(rel, {"lines": set(), "arcs": set()})
        entry["lines"] |= lines
        entry["arcs"] |= arcs
    return measured


def unmeasured_runs(upstream: dict, scenario: dict) -> list[str]:
    """The runs that reached no line of the task's modules; a gap check over empty data passes."""
    return [
        label
        for label, data in (("upstream tests", upstream), ("scenarios", scenario))
        if not any(entry["lines"] for entry in data.values())
    ]


def coverage_gaps(upstream: dict, scenario: dict, allow: dict) -> dict:
    gaps = {}
    for rel, up in upstream.items():
        scn = scenario.get(rel, {"lines": set(), "arcs": set()})
        reasons = allow.get(rel, {})
        lines = sorted(n for n in up["lines"] - scn["lines"] if n not in reasons)
        arcs = sorted(a for a in up["arcs"] - scn["arcs"] if a[0] not in reasons)
        if lines or arcs:
            gaps[rel] = {"lines": lines, "arcs": arcs}
    return gaps


def load_allow(task: str, root: pathlib.Path = REPO) -> dict[str, dict[int, str]]:
    path = root / "contracts" / "coverage-reasons.toml"
    if not path.exists():
        return {}
    allow: dict[str, dict[int, str]] = {}
    for entry in tomllib.loads(path.read_text("utf-8")).get("allow", []):
        if entry["task"] == task:
            for line in entry["lines"]:
                allow.setdefault(entry["file"], {})[line] = entry["reason"]
    return allow


def coverage_steps(
    manifest: Manifest, *, root: pathlib.Path = REPO, areas: list[str] | None = None
) -> list[Step]:
    task = manifest.task
    work = root / "target" / "check_task" / task
    modules = manifest.modules()
    upstream_cov = work / "upstream.cov"
    scenario_cov = work / "scenario.cov"
    rc = work / "scenario.coveragerc"
    args_file = work / "upstream-owned.args"
    oracle = venv_python(root, ".venv-oracle")
    uv = ["uv", "run"]
    areas = manifest.scenario_areas() if areas is None else areas

    def prepare_upstream() -> None:
        work.mkdir(parents=True, exist_ok=True)
        for old in work.glob("upstream.cov*"):
            old.unlink()
        args_file.write_text("\n".join(t["id"] for t in manifest.tests) + "\n", "utf-8")

    pth: list[pathlib.Path] = []

    def prepare_scenarios() -> None:
        for old in work.glob("scenario.cov*"):
            old.unlink()
        rc.write_text(
            f"[run]\nbranch = True\nparallel = True\nsource = pptx\ndata_file = {scenario_cov}\n"
        )
        site = next((root / ".venv-oracle").glob("**/site-packages"), None)
        if site is None:
            raise CheckError(".venv-oracle has no site-packages; run oracle_envs.py")
        pth.append(site / "rusty_cov.pth")
        pth[0].write_text("import coverage; coverage.process_startup()\n")

    def remove_pth() -> None:
        for path in pth:
            path.unlink(missing_ok=True)

    def gaps_check() -> tuple[bool, str]:
        import coverage

        cov = coverage.Coverage(data_file=str(scenario_cov))
        cov.combine(strict=False)
        cov.save()
        upstream = read_coverage(upstream_cov, modules)
        scenario = read_coverage(scenario_cov, modules)
        empty = unmeasured_runs(upstream, scenario)
        if empty:
            return False, (
                f"{' and '.join(empty)} measured no line of {sorted(modules)}; "
                "the gap check would pass over nothing"
            )
        gaps = coverage_gaps(upstream, scenario, load_allow(task, root))
        if not gaps:
            return True, "scenarios reach every line and branch upstream's tests reach"
        out = []
        for rel, gap in sorted(gaps.items()):
            out.append(f"{rel}: lines {gap['lines']} arcs {gap['arcs']}")
        return False, "reached by upstream tests, not by scenarios:\n" + "\n".join(out)

    if not modules:
        return [
            Step(
                "coverage",
                check=lambda: (False, f"{task} owns no upstream source files"),
            )
        ]
    if not manifest.tests:
        return [
            Step(
                "coverage", check=lambda: (False, f"{task} owns no upstream unit tests")
            )
        ]
    steps = [
        Step("vendor upstream", uv + ["python", "scripts/vendor_upstream.py"]),
        Step(
            "upstream tests under coverage",
            uv
            + ["coverage", "run", "--branch", "--context=test", "--source=pptx"]
            + ["scripts/run_upstream_unit.py", "--target", "pptx"]
            + ["--ids-file", str(args_file)],
            prepare=prepare_upstream,
            env={"COVERAGE_FILE": str(upstream_cov)},
        ),
        Step(
            "oracle env",
            uv + ["python", "scripts/oracle_envs.py"],
            check=require_harness(root, "scripts/oracle_envs.py"),
        ),
        Step(
            "coverage in oracle env",
            ["uv", "pip", "install", "--python", str(oracle), "coverage"],
        ),
    ]
    if not areas:
        steps.append(
            Step(
                "scenarios",
                check=lambda: (False, f"no scenario area for {task}; pass --area"),
            )
        )
    for index, area in enumerate(areas):
        rel = f"tests/oracle/scenarios/test_{area}.py"
        steps.append(
            Step(
                f"scenarios {area} under coverage",
                lane_argv("standard", [rel], root),
                check=require_harness(root, rel),
                prepare=prepare_scenarios if index == 0 else None,
                cleanup=remove_pth if index == 0 else None,
                env={"COVERAGE_PROCESS_START": str(rc)},
            )
        )
    steps.append(Step("coverage gaps", check=gaps_check))
    return steps


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    ap.add_argument("task")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--manifest", action="store_true")
    mode.add_argument("--coverage", action="store_true")
    mode.add_argument("--all", action="store_true")
    ap.add_argument("--area", action="append", default=[], help="extra scenario area")
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="print the gate step plan without running any step, check, prepare or cleanup",
    )
    args = ap.parse_args(argv)
    try:
        task = parse_task(args.task)
        evidence = load_evidence(task)
    except CheckError as error:
        ap.error(str(error))
    manifest = load_manifest(evidence.owner)
    view = manifest
    if evidence.modules:
        unknown = sorted(set(evidence.modules) - manifest.modules())
        if unknown:
            ap.error(f"{task}: modules {unknown} define no row of {evidence.owner}")
        view = manifest.scoped(evidence.modules)
    if args.manifest:
        if evidence.parent:
            print(f"{task} is a sub-task of {evidence.parent}")
        print(render_manifest(view))
        return 0
    deferred = {
        key: [load_manifest(other) for other in deferred_into(task, key)]
        for key in ("ledger", "upstream_unit")
    }
    steps = gate_steps(manifest, evidence, areas=args.area, deferred=deferred)
    if args.dry_run:
        print(plan_text(steps))
        return 0
    try:
        oracle_envs.refuse_foreign_target_dir(REPO)
    except SystemExit as stop:
        ap.error(str(stop))
    with lane_lock.held(f"scripts/check_task.py {task}"):
        if args.all:
            print(render_manifest(view))
        if args.coverage or args.all:
            if evidence.coverage != "upstream":
                print(f"coverage (E3) for {task}: {evidence.coverage}")
            elif run_gate(
                coverage_steps(
                    view, areas=declared_areas(evidence, manifest, args.area)
                )
            ):
                return 1
            if args.coverage:
                return 0
        return run_gate(steps)


if __name__ == "__main__":
    sys.exit(main())
