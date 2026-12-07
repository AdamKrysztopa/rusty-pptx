"""pytest plugin: differential items for scenarios, zoo sweep and setter matrix.

Lanes: default compares oracle (python-pptx) with candidate (rusty_pptx); `--oracle-self` runs
python-pptx on both sides (proves the oracle and the harness are deterministic);
`--perturb` runs the oracle twice, changes the second outcome's first value and requires the
comparison to report it.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import pathlib
import re
import uuid

import pytest

from tests.oracle import harness, owners
from tests.oracle.harness import (
    ENDS_ATTR,
    MIN_RESULTS_ATTR,
    OWNER_ATTR,
    REPO,
    SCENARIO_ATTR,
    StaleCandidate,
    candidate_side,
    default_python,
    oracle_side,
    perturb,
    run_pair,
)
from tests.oracle.outcome import compare

CHUNK_JOBS = 400
PENDING_REASON = "owner task pending"
CLOSING_ENV = "RUSTY_PPTX_CLOSING"
CASE_KEY = "oracle_case_key"
KEY_KINDS = ("scenario", "setter", "parameter", "sweep")
MANIFEST_ENV = "RUSTY_PPTX_ARTIFACT_MANIFEST"
PACKAGE_SUFFIX = ".pptx"


def record_artifacts(manifest: pathlib.Path, key: str, oracle, candidate) -> None:
    """Keep every file both sides saved under `<manifest>.files/` and append
    `candidate_path<TAB>oracle_path` per saved package pair to `manifest` (for the Open XML
    validator, which opens every listed file as a zip): scratch files under `in/` stay out."""
    shared = sorted(
        name
        for name in oracle.artifacts.keys() & candidate.artifacts.keys()
        if name.endswith(PACKAGE_SUFFIX)
    )
    if not shared:
        return
    root = manifest.with_name(manifest.name + ".files")
    slot = (
        root / f"{hashlib.sha256(key.encode()).hexdigest()[:16]}-{uuid.uuid4().hex[:8]}"
    )
    lines = []
    for name in shared:
        paths = []
        for side, outcome in (("candidate", candidate), ("oracle", oracle)):
            path = slot / side / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(outcome.artifacts[name])
            paths.append(str(path.resolve()))
        lines.append("\t".join(paths) + "\n")
    with open(manifest, "a", encoding="utf-8") as f:
        f.write("".join(lines))


def pytest_addoption(parser):
    group = parser.getgroup("oracle", "differential harness")
    group.addoption(
        "--oracle-self", action="store_true", help="run python-pptx on both sides"
    )
    group.addoption(
        "--perturb", action="store_true", help="require detection of a planted change"
    )
    group.addoption(
        "--oracle-python", default=None, help="interpreter with python-pptx only"
    )
    group.addoption(
        "--candidate-python",
        default=None,
        help="interpreter with the rusty_pptx wheel only",
    )
    group.addoption(
        "--rows",
        default=None,
        help="comma-separated ledger row globs or owner task ids (T17) selecting differential items",
    )
    group.addoption(
        "--job-timeout", type=float, default=60.0, help="seconds per differential job"
    )
    group.addoption(
        "--closing",
        default=None,
        help="comma-separated task ids treated as closed for this run (also $"
        + CLOSING_ENV
        + "): their cases must agree, never xfail",
    )
    group.addoption(
        "--no-pending",
        action="store_true",
        help="fail when a collected case is pending by the committed contracts (the gate that "
        "closes the whole ledger)",
    )
    group.addoption(
        "--update-pending",
        action="store_true",
        help="add the pending cases that now agree to contracts/pending-passing.txt",
    )
    group.addoption(
        "--oracle-contracts",
        default=None,
        help="directory holding public.json, task-evidence.toml, closed-tasks.toml and "
        "pending-passing.txt (the harness's own tests plant fakes here)",
    )


def pytest_configure(config):
    config._differential = Differential(config)


def pytest_report_header(config):
    d = config._differential
    return [
        f"oracle: {d.oracle.python} | candidate: {d.candidate.python} ({d.candidate.root}) | lane: {d.lane}"
    ]


def pytest_pycollect_makeitem(collector, name, obj):
    if not getattr(obj, SCENARIO_ATTR, False):
        return None
    path = pathlib.Path(str(collector.path)).resolve()
    if not path.is_relative_to(harness.scenario_dir()):
        return None
    module = ".".join(path.relative_to(REPO).with_suffix("").parts)
    ref = f"{module}:{name}"
    case = ScenarioCase(
        name,
        ref,
        owner=getattr(obj, OWNER_ATTR, None),
        ends=getattr(obj, ENDS_ATTR, None),
        min_results=getattr(obj, MIN_RESULTS_ATTR, None),
    )
    return ScenarioItem.from_parent(collector, name=name, case=case)


class DifferenceFound(AssertionError):
    """The sides disagree. Pending rows xfail only on this, never on a harness error."""


class ScenarioDied(Exception):
    """A scenario ended before its checkpoint on python-pptx. Not a DifferenceFound: no pending
    mark can absorb it, because two identical aborts agree with each other and prove nothing."""


class ScenarioCase:
    def __init__(
        self,
        name: str,
        ref: str,
        owner: str | None = None,
        ends: str | None = None,
        min_results: int | None = None,
    ):
        self.id = name
        self.key = f"scenario:{ref}"
        self.owner = owner
        self.ends = ends
        self.min_results = min_results
        self.area = ref.split(":")[0].rsplit(".", 1)[1].split("_", 1)[1]
        self.rows = ()
        self.jobs = (("scenario", {"ref": ref, "kwargs": {}}),)
        self.isolated = True


class ScenarioItem(pytest.Item):
    def __init__(self, *, case, **kwargs):
        super().__init__(**kwargs)
        self.case = case

    def runtest(self):
        self.config._differential.check(self.case)

    def reportinfo(self):
        return self.path, None, f"scenario {self.name}"


@pytest.fixture(scope="session")
def differential(request):
    return request.config._differential


@pytest.fixture(scope="session")
def oracle_python(request):
    return request.config._differential.oracle.python


@pytest.fixture(scope="session")
def candidate_python(request):
    return request.config._differential.candidate_python


TEST_TREE = REPO / "tests"


def _scope(key: str) -> tuple:
    kind, _, rest = key.partition(":")
    return (kind, rest.split(":")[0]) if kind == "scenario" else (kind,)


def _case_of(item):
    if isinstance(item, ScenarioItem):
        return item.case
    callspec = getattr(item, "callspec", None)
    case = callspec.params.get("case") if callspec else None
    return case if case is not None and hasattr(case, "jobs") else None


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(session, config, items):
    d = config._differential
    selectors = [
        s.strip() for s in (config.getoption("--rows") or "").split(",") if s.strip()
    ]
    kept, dropped = [], []
    for item in items:
        case = _case_of(item)
        if case is None:
            kept.append(item)
            continue
        rows = case.rows or d.rows_citing(case.id)
        if selectors and not any(
            d.selects(sel, row) for sel in selectors for row in rows
        ):
            dropped.append(item)
            continue
        kept.append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept
    cases = [c for c in map(_case_of, items) if c is not None]
    d.register(cases)
    if d.lane != "candidate":
        return
    d.assign_states(items)
    if cases:
        d.verify_candidate()


def pytest_report_collectionfinish(config):
    return config._differential.pending_summary


def pytest_runtest_logreport(report):
    """Controller side (also under xdist): remember the pending cases that agreed."""
    if report.when != "call" or not report.passed or not hasattr(report, "wasxfail"):
        return
    key = dict(report.user_properties).get(CASE_KEY)
    if key is not None:
        _AGREED.add(key)


_AGREED: set = set()


def pytest_sessionfinish(session):
    config = session.config
    if not config.getoption("--update-pending") or hasattr(config, "workerinput"):
        return
    path = config._differential.contracts / "pending-passing.txt"
    keys = sorted(
        set(owners.pending_passing(contracts=config._differential.contracts)) | _AGREED
    )
    path.write_text("".join(f"{k}\n" for k in keys), "utf-8")
    config.pluginmanager.get_plugin("terminalreporter").write_line(
        f"pending-passing.txt: {len(_AGREED)} added, {len(keys)} listed"
    )


class Differential:
    def __init__(self, config):
        self.config = config
        self.lane = (
            "perturb"
            if config.getoption("--perturb")
            else ("self" if config.getoption("--oracle-self") else "candidate")
        )
        self.oracle = oracle_side(
            config.getoption("--oracle-python") or default_python("oracle")
        )
        self.candidate_python = config.getoption(
            "--candidate-python"
        ) or default_python("candidate")
        self.candidate = (
            oracle_side(self.oracle.python)
            if self.lane != "candidate"
            else candidate_side(self.candidate_python)
        )
        self.timeout = config.getoption("--job-timeout")
        self.cases: list = []
        self.position: dict = {}
        self.cache: dict = {}
        self._ledger = None
        self.pending_summary: list = []

    @property
    def ledger(self) -> dict:
        if self._ledger is None:
            self._ledger = owners.load_ledger(contracts=self.contracts)
        return self._ledger

    def selects(self, selector: str, row_id: str) -> bool:
        if re.fullmatch(r"T\d\d", selector):
            row = self.ledger.get(row_id)
            return row is not None and row.get("owner") == selector
        return fnmatch.fnmatchcase(row_id, selector)

    def rows_citing(self, name: str) -> tuple:
        return owners.rows_citing(self.ledger, name)

    def assign_states(self, items: list) -> None:
        """Give every case its owners and its state (owned, passing, differing) and mark the
        differing ones: strict, so a pending case that starts to agree fails the run until it
        is listed in contracts/pending-passing.txt (`--update-pending` lists it).

        Raises UsageError for a case no task owns, a ratchet entry that is stale or listed twice,
        and a `--closing` id that owns nothing.
        """
        config = self.config
        tables = owners.evidence_tables(contracts=self.contracts)
        committed = owners.closed_tasks(contracts=self.contracts)
        closed = committed | self.closing(tables, items)
        listed = owners.pending_passing(contracts=self.contracts)
        passing = frozenset(listed)
        problems = [
            f"{k} is listed twice in pending-passing.txt"
            for k in sorted({k for k in listed if listed.count(k) > 1})
        ]
        pending_keys = set()
        for item in items:
            case = _case_of(item)
            if case is None:
                continue
            try:
                case_owners = owners.owners_of(case, self.ledger, tables)
            except owners.NoOwner as exc:
                problems.append(str(exc))
                continue
            if owners.state_of(case, committed, passing, case_owners) != owners.OWNED:
                pending_keys.add(case.key)
            state = owners.state_of(case, closed, passing, case_owners)
            if state == owners.DIFFERING:
                item.user_properties.append((CASE_KEY, case.key))
                item.add_marker(
                    pytest.mark.xfail(
                        strict=not config.getoption("--update-pending"),
                        raises=DifferenceFound,
                        reason=PENDING_REASON,
                    )
                )
        problems += self.stale_entries(items, passing, pending_keys)
        if config.getoption("--no-pending"):
            if pending_keys:
                problems.append(
                    f"{len(pending_keys)} pending case(s) collected, e.g. {min(pending_keys)}"
                )
            else:
                total = sum(_case_of(item) is not None for item in items)
                self.pending_summary = [
                    f"differential cases collected: {total}, pending: 0"
                ]
        if problems:
            raise pytest.UsageError("\n".join(problems))

    @property
    def contracts(self) -> pathlib.Path:
        """The directory holding the contract files."""
        given = self.config.getoption("--oracle-contracts")
        return pathlib.Path(given).resolve() if given else REPO / "contracts"

    def closing(self, tables: dict, items: list) -> frozenset:
        """Tasks closed for this run only: `--closing T26,T27` or $RUSTY_PPTX_CLOSING. A sub-task
        closes through its parent (T26a is T26); an id that owns neither a ledger row nor a
        scenario is a usage error."""
        raw = self.config.getoption("--closing") or os.environ.get(CLOSING_ENV) or ""
        ids = [t.strip() for t in raw.split(",") if t.strip()]
        malformed = [t for t in ids if not owners.TASK_ID.match(t)]
        if malformed:
            raise pytest.UsageError(
                f"--closing {', '.join(malformed)}: not a task id (T26 or T26a)"
            )
        declared = {
            getattr(c, "owner", None) for c in map(_case_of, items) if c is not None
        }
        owning = owners.owning_tasks(self.ledger, tables, declared)
        unknown = sorted(t for t in ids if t[:3] not in owning)
        if unknown:
            raise pytest.UsageError(
                f"--closing {', '.join(unknown)}: owns nothing (no ledger row, no scenario)"
            )
        return frozenset(t[:3] for t in ids)

    def stale_entries(self, items: list, passing: frozenset, pending_keys: set) -> list:
        """Ratchet entries that name no pending case, checked for the cases this run collected.

        A selection (-k, -m, --rows, a node id, --deselect) collects fewer cases than the file
        lists, and a lane other than standard drops every case before this runs, so then
        nothing can be called stale.
        """
        config = self.config
        out = self.malformed_entries(passing)
        selected = (
            config.getoption("--lane") != "standard"
            or config.getoption("-k")
            or config.getoption("-m")
            or config.getoption("--rows")
            or config.getoption("--deselect")
            or any("::" in str(a) for a in config.args)
        )
        if selected:
            return out
        kinds = {c.key.split(":")[0] for c in map(_case_of, items) if c is not None}
        scopes = {_scope(c.key) for c in map(_case_of, items) if c is not None}
        roots = [pathlib.Path(str(a)).resolve() for a in config.args] or [TEST_TREE]
        for key in sorted(passing - pending_keys):
            kind = key.split(":")[0]
            if kind == "scenario":
                module = key.split(":")[1]
                path = REPO.joinpath(*module.split(".")).with_suffix(".py")
                collected = _scope(key) in scopes or any(
                    path == r or path.is_relative_to(r)
                    for r in roots
                    if r.is_dir() or r == path
                )
            else:
                collected = kind in kinds
            if collected:
                out.append(f"{key} is stale: not a collected pending case")
        return out

    @staticmethod
    def malformed_entries(passing) -> list:
        """Ratchet keys that no case can ever have: an unknown kind, or a scenario key whose module
        is not a file of this tree. Checked in every run, selection or not."""
        out = []
        for key in sorted(passing):
            kind, _, rest = key.partition(":")
            if kind not in KEY_KINDS or not rest:
                out.append(
                    f"{key} is malformed: a ratchet key is {' | '.join(KEY_KINDS)} + ':' + a case id"
                )
            elif kind == "scenario":
                module, _, name = rest.partition(":")
                path = REPO.joinpath(*module.split(".")).with_suffix(".py")
                if not name or not path.is_file() or not path.is_relative_to(TEST_TREE):
                    out.append(
                        f"{key} is malformed: scenario:<module>:<name> of a module under tests/"
                    )
        return out

    def verify_candidate(self) -> None:
        """Refuse a candidate wheel built from sources other than this checkout's."""
        self.candidate.expect_source_hash = harness.source_hash()
        try:
            harness.probe(self.candidate)
        except StaleCandidate as exc:
            raise pytest.UsageError(str(exc)) from exc

    def register(self, cases: list) -> None:
        self.cases = cases
        self.position = {c.key: i for i, c in enumerate(cases)}
        if len(self.position) != len(cases):
            raise pytest.UsageError("differential cases with duplicate keys")

    def _chunk(self, case) -> list:
        if case.isolated:
            return [case]
        chunk, jobs = [], 0
        start = self.position[case.key]
        for other in [case, *self.cases[start + 1 :]]:
            if other.isolated or other.key in self.cache:
                continue
            if chunk and jobs + len(other.jobs) > CHUNK_JOBS:
                break
            chunk.append(other)
            jobs += len(other.jobs)
        return chunk

    def outcomes(self, case) -> list:
        if case.key not in self.cache:
            chunk = self._chunk(case)
            jobs = [j for c in chunk for _, j in c.jobs]
            oracle, candidate = run_pair(
                self.oracle, self.candidate, jobs, self.timeout
            )
            at = 0
            for c in chunk:
                n = len(c.jobs)
                labels = [label for label, _ in c.jobs]
                self.cache[c.key] = list(
                    zip(labels, oracle[at : at + n], candidate[at : at + n])
                )
                at += n
        return self.cache.pop(case.key)

    def require_survivors(self, case, results: list) -> None:
        """The oracle outcome of every job reached the scenario's own end: its `return`, or the
        raise it declared with `ends_in_raise`. Runs before any lane logic."""
        ends = getattr(case, "ends", None)
        floor = getattr(case, "min_results", None)
        for label, o, _ in results:
            if o.status != "ok" or not o.trace:
                continue
            where = f"{case.id}[{label}]"
            last = o.trace[-2] if len(o.trace) > 1 else None
            raised = o.trace[-1] == "raise"
            if ends is None and raised:
                exc = o.results[-1].get("raised", {})
                raise ScenarioDied(
                    f"{where} raised {exc.get('type')}: {exc.get('msg')} after "
                    f"{last or 'no label'} on python-pptx; wrap the call in m.attempt "
                    "or declare ends_in_raise"
                )
            if ends is not None and (not raised or last != ends):
                raise ScenarioDied(
                    f"{where} declares ends_in_raise={ends!r} but its trace ends "
                    f"{o.trace[-2:]}"
                )
            if floor is not None and len(o.results) - 1 < floor:
                raise ScenarioDied(
                    f"{where} recorded {len(o.results) - 1} result(s) before its end; "
                    f"min_results={floor}"
                )

    def check(self, case) -> None:
        results = self.outcomes(case)
        __tracebackhide__ = True
        self.require_survivors(case, results)
        if self.lane == "perturb":
            missed = [label for label, o, c in results if not compare(o, perturb(c))]
            if missed:
                pytest.fail(f"perturbation not detected for {missed}", pytrace=False)
            return
        manifest = os.environ.get(MANIFEST_ENV)
        if manifest:
            for label, o, c in results:
                record_artifacts(pathlib.Path(manifest), f"{case.key}[{label}]", o, c)
        diffs = [
            f"[{label}] {d}"
            for label, o, c in results
            for d in compare(o, c, case_key=case.key)
        ]
        if not diffs:
            return
        __tracebackhide__ = True
        raise DifferenceFound(
            f"{case.id}: {len(diffs)} difference(s)\n" + "\n".join(diffs)
        )
