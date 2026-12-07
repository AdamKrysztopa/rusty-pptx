"""Differential harness: scenario registry, the `m` facade, and the parent-side process runner.

Importable by the worker interpreters, so standard library only.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field

from tests.oracle import memory_cap
from tests.oracle.outcome import Encoder, HarnessError, HarnessFault, Outcome

REPO = pathlib.Path(__file__).resolve().parents[2]
CORPUS = REPO / "tests" / "corpus" / "upstream"
SCENARIO_DIR = REPO / "tests" / "oracle" / "scenarios"
WORKER = pathlib.Path(__file__).resolve().with_name("worker.py")
SCENARIO_ATTR = "__oracle_scenario__"
OWNER_ATTR = "__oracle_owner__"
ENDS_ATTR = "__oracle_ends_in_raise__"
MIN_RESULTS_ATTR = "__oracle_min_results__"
SCENARIO_DIR_ENV = "RUSTY_PPTX_SCENARIO_DIR"
SOURCES = (
    ".cargo/config",
    ".cargo/config.toml",
    "crates",
    "python",
    "vendor",
    "Cargo.toml",
    "Cargo.lock",
    "rust-toolchain.toml",
    "pyproject.toml",
    "contracts/public.json",
    "contracts/private-signatures.json",
    "contracts/oxml.json",
    "contracts/docstrings.json",
)


class StaleCandidate(HarnessError):
    """The candidate wheel was built from a different source tree than the checkout."""


def _named_scn(fn):
    if not fn.__name__.startswith("scn_"):
        raise ValueError(f"scenario functions are named scn_*: {fn.__name__}")
    return fn


def scenario_dir() -> pathlib.Path:
    """tests/oracle/scenarios, or the directory the harness's own tests plant fakes in."""
    override = os.environ.get(SCENARIO_DIR_ENV)
    return pathlib.Path(override).resolve() if override else SCENARIO_DIR


def scenario(
    fn=None,
    *,
    owner: str | None = None,
    ends_in_raise: str | None = None,
    min_results: int | None = None,
):
    """Register `scn_*(m, out) -> object` as a differential scenario.

    `owner="T26"` names the task that answers for the scenario. It takes precedence over the rows
    that cite the scenario and over the tasks that list its area, so it can turn a closed row's
    evidence scenario into a pending one; a task with no public row is an owner too. An exception left
    uncaught on python-pptx fails the case in every lane,
    unless `ends_in_raise="<label>"` names the last label recorded before the raise the scenario
    means to leave uncaught. `min_results=N` requires N recorded results before the end.

    Only modules under tests/oracle/scenarios/ are collected, so a scenario defined elsewhere
    would never run; that is an error.
    """

    def register(fn):
        source = pathlib.Path(fn.__code__.co_filename).resolve()
        if not source.is_relative_to(scenario_dir()):
            raise ValueError(
                f"@scenario {fn.__name__} is outside {scenario_dir()}: {source}"
            )
        setattr(_named_scn(fn), SCENARIO_ATTR, True)
        if owner is not None:
            if not re.fullmatch(r"T\d{2}", owner):
                raise ValueError(
                    f"@scenario owner is a base task id such as T26: {owner!r}"
                )
            setattr(fn, OWNER_ATTR, owner)
        if ends_in_raise is not None:
            setattr(fn, ENDS_ATTR, ends_in_raise)
        if min_results is not None:
            setattr(fn, MIN_RESULTS_ATTR, min_results)
        return fn

    return register if fn is None else register(fn)


def synthetic(fn):
    """A scenario for the harness's own tests: runnable by reference, never collected."""
    return _named_scn(fn)


def source_hash(
    root: pathlib.Path = REPO,
    *,
    timeout: float | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """Fingerprint of the wheel's sources; same algorithm as crates/rusty-pptx-py/build.rs."""
    listed = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            *SOURCES,
        ],
        check=True,
        capture_output=True,
        timeout=timeout,
        env=env,
    ).stdout
    total = hashlib.sha256()
    for path in sorted({p.decode() for p in listed.split(b"\0") if p}):
        try:
            digest = hashlib.sha256((root / path).read_bytes()).hexdigest()
        except FileNotFoundError:
            digest = "deleted"
        total.update(path.encode() + b"\0" + digest.encode() + b"\n")
    return total.hexdigest()


def ref_of(fn) -> str:
    return f"{fn.__module__}:{fn.__qualname__}"


class Facade:
    """What a scenario sees as `m`: the library under test plus recording helpers."""

    def __init__(
        self,
        root: str,
        encoder: Encoder,
        out: pathlib.Path,
        indir: pathlib.Path,
        fixtures: pathlib.Path,
    ):
        self.name = root
        self.root = importlib.import_module(root)
        self.out = str(out)
        self._enc = encoder
        self._in = indir
        self._fixtures = fixtures
        self.results: list = []
        self.trace_log: list = []
        self.fixture_hashes: dict = {}
        self.copies: dict = {}
        self.generated_workbooks: list = []

    def imp(self, sub: str):
        return importlib.import_module(f"{self.name}.{sub}")

    def fixture_bytes(self, name: str) -> bytes:
        source = self._fixtures / name
        if not source.is_file():
            raise HarnessFault(f"no fixture {name!r} under {self._fixtures}")
        data = source.read_bytes()
        self.fixture_hashes[name] = hashlib.sha256(data).hexdigest()
        return data

    def fixture(self, name: str) -> str:
        """Path of a private copy of corpus file `name`."""
        target = self._in / name
        if name not in self.copies:
            data = self.fixture_bytes(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            self.copies[name] = hashlib.sha256(data).hexdigest()
        return str(target)

    def generated_workbook(self, member: str) -> None:
        """Nominate a package member holding a workbook the library generates or replaces.

        The saved-package comparator then checks its workbook facts instead of its bytes.
        """
        self.trace_log.append(f"generated_workbook {member}")
        self.generated_workbooks.append(member)

    def trace(self, label: str) -> None:
        self.trace_log.append(label)

    def record(self, label: str, value):
        self.trace_log.append(label)
        self.results.append({"label": label, "value": self._enc.encode(value)})
        return value

    def record_clock(self, label: str, value):
        """`record` for a value that may be a timestamp the library takes from the clock."""
        self.trace_log.append(label)
        self.results.append({"label": label, "value": self._enc.encode_clock(value)})
        return value

    def attempt(self, label: str, fn, /, *args, **kwargs):
        encode = self._enc.encode
        return self._attempt(encode, encode, label, fn, *args, **kwargs)

    def attempt_with_context(self, label: str, fn, /, *args, **kwargs):
        return self._attempt(
            self._enc.encode, self._enc.encode_with_context, label, fn, *args, **kwargs
        )

    def attempt_clock(self, label: str, fn, /, *args, **kwargs):
        return self._attempt(
            self._enc.encode_clock, self._enc.encode, label, fn, *args, **kwargs
        )

    def attempt_workbook(self, label: str, fn, /, *args, **kwargs):
        """`attempt` for a call returning a workbook the library generates (its bytes carry the
        generation time): the bytes are saved as a nominated file compared by workbook facts."""
        self.trace_log.append(label)
        try:
            value = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            self.results.append({"label": label, "raised": self._enc.encode(exc)})
            return None
        if type(value) is not bytes:
            self.results.append({"label": label, "value": self._enc.encode(value)})
            return value
        name = f"workbook-{len(self.generated_workbooks)}.xlsx"
        pathlib.Path(self.out, name).write_bytes(value)
        self.generated_workbooks.append(f"out/{name}")
        self.results.append(
            {"label": label, "value": {"t": "workbook", "file": f"out/{name}"}}
        )
        return value

    def _attempt(self, encode, encode_exception, label: str, fn, /, *args, **kwargs):
        self.trace_log.append(label)
        try:
            value = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            self.results.append({"label": label, "raised": encode_exception(exc)})
            return None
        self.results.append({"label": label, "value": encode(value)})
        return value

    def relate(self, label: str, a, b) -> None:
        """Record `a is b`, `==`, `!=` and hashability of both, as the scenario requests."""
        self.trace_log.append(label)
        rel = {"is": {"t": "bool", "v": a is b}}
        for key, op in (("eq", lambda: a == b), ("ne", lambda: a != b)):
            rel[key] = self._outcome_of(op)
        hashes = []
        for key, obj in (("hash_a", a), ("hash_b", b)):
            try:
                hashes.append(hash(obj))
                rel[key] = {"t": "hashable"}
            except Exception as exc:  # noqa: BLE001
                hashes.append(None)
                rel[key] = self._enc.encode(exc)
        if None not in hashes:
            rel["hash_eq"] = {"t": "bool", "v": hashes[0] == hashes[1]}
        self.results.append({"label": label, "value": {"t": "relation", "v": rel}})

    def _outcome_of(self, op):
        try:
            return self._enc.encode(op())
        except Exception as exc:  # noqa: BLE001
            return self._enc.encode(exc)


@dataclass
class Side:
    label: str
    python: str
    root: str
    forbid: list = field(default_factory=list)
    require_site_packages: bool = True
    expect_version: str | None = None
    extra_path: list = field(default_factory=list)
    fixtures: str = str(CORPUS)
    expect_source_hash: str | None = None

    def request(
        self, jobs: list, result_path: str, tmp: str, job_timeout: float
    ) -> dict:
        return {
            "repo": str(REPO),
            "root": self.root,
            "forbid": self.forbid,
            "require_site_packages": self.require_site_packages,
            "expect_version": self.expect_version,
            "extra_path": self.extra_path,
            "fixtures": self.fixtures,
            "tmp": tmp,
            "result_path": result_path,
            "job_timeout": job_timeout,
            "jobs": jobs,
        }


def default_python(label: str) -> str:
    """Interpreter for `label` ("oracle"/"candidate"): $RUSTY_PPTX_<LABEL>_PYTHON or .venv-<label>."""
    override = os.environ.get(f"RUSTY_PPTX_{label.upper()}_PYTHON")
    if override:
        return override
    venv = REPO / f".venv-{label}"
    return str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))


def oracle_side(python: str) -> Side:
    return Side("oracle", python, "pptx", forbid=["rusty_pptx"], expect_version="1.0.2")


def candidate_side(python: str, expect_source_hash: str | None = None) -> Side:
    return Side(
        "candidate",
        python,
        "rusty_pptx",
        forbid=["pptx"],
        expect_source_hash=expect_source_hash,
    )


def job(ref: str, **kwargs) -> dict:
    return {"ref": ref, "kwargs": kwargs}


def run_jobs(side: Side, jobs: list, job_timeout: float = 60.0) -> list[Outcome]:
    """Run `jobs` in fresh `side` interpreters; a crash, a hang or a worker tree over the
    memory ceiling costs only the job it hit.

    A worker that finishes its jobs but exits non-zero is rerun one job per process, so the
    bad exit lands on the job that causes it; when no job reproduces it alone, every job of
    that batch carries it.
    """
    outcomes: list[Outcome | None] = [None] * len(jobs)
    start = 0
    while start < len(jobs):
        _, results, failed, code, info = _spawn(side, jobs[start:], job_timeout)
        batch = [Outcome.from_json(data) for data in results]
        if failed is None and code != 0:
            if len(batch) == 1:
                batch[0].status, batch[0].info = (
                    "exit",
                    f"worker exited {code} after the job\n{info}",
                )
            else:
                alone = [
                    run_jobs(side, [j], job_timeout)[0]
                    for j in jobs[start : start + len(batch)]
                ]
                if all(o.status == "ok" for o in alone):
                    note = f"a batch of {len(batch)} jobs exited {code}; no job reproduces it alone"
                    for o in batch:
                        o.status, o.info = "exit", f"{note}\n{info}"
                else:
                    batch = alone
        outcomes[start : start + len(batch)] = batch
        start += len(batch)
        if failed is not None:
            outcomes[start] = Outcome(status=failed, info=f"exit {code}\n{info}")
            start += 1
    return outcomes  # type: ignore[return-value]


def probe(side: Side) -> dict:
    """The worker's meta line (origin, version, source hash) without running a job."""
    return _spawn(side, [], 60.0)[0]


def _spawn(side: Side, jobs: list, job_timeout: float):
    """One worker over `jobs`: (meta, results, failed status or None, exit code, stderr)."""
    if not pathlib.Path(side.python).exists():
        raise HarnessError(
            f"{side.label} interpreter {side.python} is missing; "
            "create it with `uv run python scripts/oracle_envs.py --build`"
        )
    tmp = tempfile.mkdtemp(prefix=f"oracle-{side.label}-")
    try:
        result_path = os.path.join(tmp, "result.jsonl")
        request_path = os.path.join(tmp, "request.json")
        with open(request_path, "w", encoding="utf-8") as f:
            json.dump(side.request(jobs, result_path, tmp, job_timeout), f)
        with open(os.path.join(tmp, "stderr.txt"), "wb") as err:
            proc = subprocess.Popen(
                [side.python, "-I", str(WORKER), request_path],
                stdin=subprocess.DEVNULL,
                stdout=err,
                stderr=err,
                cwd=tmp,
            )
            lines, killed, why = _watch(proc, result_path, job_timeout)
        stderr = pathlib.Path(tmp, "stderr.txt").read_text("utf-8", "replace")[-4000:]
        finished = sum("status" in line for line in lines)
        job_log = pathlib.Path(tmp, f"j{finished}-stderr.txt")
        if finished < len(jobs) and job_log.is_file():
            with job_log.open("rb") as log:
                log.seek(max(0, job_log.stat().st_size - 4000))
                stderr += log.read().decode("utf-8", "replace")
        stderr = f"{stderr}\n{why}" if why else stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if lines and "harness_error" in lines[-1]:
        raise HarnessError(
            f"{side.label} worker: {lines[-1]['harness_error']}\n{stderr}"
        )
    if not lines or "meta" not in lines[0]:
        raise HarnessError(
            f"{side.label} worker produced no meta line (exit {proc.returncode})\n{stderr}"
        )
    meta = lines[0]["meta"]
    if side.expect_source_hash is not None and meta.get("test_hooks"):
        raise StaleCandidate(
            f"{side.label} wheel was built with test-hooks enabled; "
            "rebuild with `uv run python scripts/oracle_envs.py candidate --build`"
        )
    if side.expect_source_hash is not None and (
        meta.get("build_profile") != "release"
        or meta.get("build_opt_level") in (None, "0")
        or meta.get("debug_assertions") is not False
    ):
        raise StaleCandidate(
            f"{side.label} wheel is not a release build (profile "
            f"{meta.get('build_profile')!r}, opt-level {meta.get('build_opt_level')!r}, "
            f"debug assertions {meta.get('debug_assertions')!r}); "
            "rebuild with `uv run python scripts/oracle_envs.py candidate --build`"
        )
    if (
        side.expect_source_hash is not None
        and meta.get("source_hash") != side.expect_source_hash
    ):
        raise StaleCandidate(
            f"{side.label} wheel source hash {meta.get('source_hash')!r} != checkout "
            f"{side.expect_source_hash!r}; rebuild with `uv run python scripts/oracle_envs.py candidate --build`"
        )
    results = lines[1:]
    failed = None
    if len(results) < len(jobs):
        failed = killed or "crash"
    return meta, results, failed, proc.returncode, stderr


def _watch(
    proc: subprocess.Popen, result_path: str, job_timeout: float
) -> tuple[list[dict], str | None, str]:
    """Wait for the worker, killing its tree when no job finishes within the hang allowance
    or a process of it passes the memory ceiling: (lines, "timeout"/"memory"/None, why)."""
    hang = job_timeout * 2 + 30
    seen, last, killed, why = 0, time.monotonic(), None, ""
    looked = 0.0
    while proc.poll() is None:
        time.sleep(0.05)
        count = _count_lines(result_path)
        now = time.monotonic()
        if count != seen:
            seen, last = count, now
        elif now - last > hang:
            killed = "timeout"
        if killed is None and now - looked >= 0.2:
            looked = now
            found = memory_cap.over(proc.pid)
            if found:
                killed, why = "memory", found
        if killed:
            memory_cap.kill_tree(proc.pid)
            proc.wait()
    return _read_lines(result_path), killed, why


def _count_lines(path: str) -> int:
    try:
        with open(path, "rb") as f:
            return f.read().count(b"\n")
    except FileNotFoundError:
        return 0


def _read_lines(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    except FileNotFoundError:
        return []
    return [
        json.loads(line)
        for line in raw.splitlines(keepends=True)
        if line.endswith("\n")
    ]


def run_pair(oracle: Side, candidate: Side, jobs: list, job_timeout: float = 60.0):
    """Both sides concurrently, each in its own interpreter."""
    box: dict = {}

    def go(key, side):
        try:
            box[key] = run_jobs(side, jobs, job_timeout)
        except BaseException as exc:  # noqa: BLE001
            box[key] = exc

    threads = [
        threading.Thread(target=go, args=(k, s))
        for k, s in (("o", oracle), ("c", candidate))
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for key in ("o", "c"):
        if isinstance(box[key], BaseException):
            raise box[key]
    return box["o"], box["c"]


def perturb(outcome: Outcome) -> Outcome:
    """Copy of `outcome` whose first recorded value is changed."""
    results = json.loads(json.dumps(outcome.results))
    if not results:
        raise HarnessError("nothing to perturb: the outcome recorded no result")
    first = results[0]
    key = "value" if "value" in first else "raised"
    first[key] = {"t": "perturbed", "was": first[key]}
    return Outcome(
        status=outcome.status,
        results=results,
        trace=list(outcome.trace),
        artifacts=dict(outcome.artifacts),
        fixtures=dict(outcome.fixtures),
        window=outcome.window,
        info=outcome.info,
        dirs=list(outcome.dirs),
        deleted=list(outcome.deleted),
        generated_workbooks=list(outcome.generated_workbooks),
    )
