"""FP14 controller: freezes a three-way plan, then runs it one fresh worker at a time.

    python -m bench.fp14_run --dry-run [--plan PLAN]
    python -m bench.fp14_run --prepare --plan PLAN --staged DIR --wheel WHEEL \
        --lane 3.13:ORACLE:CANDIDATE ...
    python -m bench.fp14_run --official --plan PLAN --staged DIR --out RECEIPT \
        --deadline 13:00 [--after R ...] [--rows required|deferred]
    python -m bench.fp14_run --smoke --plan PLAN --staged DIR --out RECEIPT
    python -m bench.fp14_run --stage DIR --lane 3.13:ORACLE:CANDIDATE   # then --fixtures DIR

ORACLE has python-pptx 1.0.2; CANDIDATE has the wheel and nothing else. `--prepare` builds the
inputs and expectations into DIR, which a run only checks and reads, and which the operator
deletes. Everything else lives in a temporary directory that is deleted on every exit, a SIGKILL
of this process included.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import itertools
import json
import os
import platform
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.append(str(REPO))

from bench import fp14_fixtures, fp14_jobs, fp14_watch, protocol
from bench.run import _cpu_model, _governor, _power, environment, reps_for
from tests import child_watch

WORKER = REPO / "bench" / "fp14_worker.py"
# Everything a run or a report can execute; test_every_file_the_harness_can_execute_is_frozen
# follows the imports.
RUNNER_GLOBS = (
    "bench/*.py",
    "scripts/fetch_external_corpus.py",
    "tests/*.py",
    "tests/fast/*.py",
    "tests/oracle/*.py",
    "tests/oracle/canon/*.py",
)
UNFROZEN = ("bench/fp14_text.py",)
LANES = ("3.13", "3.9")
GROUPS = ("headline", "scale", "corpus", "supplemental")
ROW_CHOICES = ("all", "required", "deferred")
REQUIRED = ("headline", "scale")
CORPUS_BLOCKS = 6
CORPUS_DECKS = 12
MEMORY_MB = fp14_watch.CEILING >> 20
MIN_FREE_BYTES = 5 * 2**30
FAILED_BLOCKS_IN_A_ROW = 3
CALIBRATION_COLD = 1
COUNT_ROUNDS = 4
# Halfway to the count's target: blocks run faster than warm-ups must still clear the minimum.
WARMUP_HEADROOM = (1 + protocol.CALIBRATION_MARGIN) / 2
AMENDMENTS = (
    (
        "2026-12-09: repetition counts come from the fastest warmed-up repetition "
        "and are raised on the warm-up blocks before they are frozen"
    ),
    (
        "2026-12-09, after the run of that day: the warm-up check asks for 112.5 ms, "
        "not 100 ms"
    ),
)
BUILD_TIMEOUT = 1800


class Refused(Exception):
    pass


class DeadlineCut(Exception):
    pass


class LoadTooHigh(Exception):
    pass


class HostChanged(DeadlineCut):
    pass


def sha256_json(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def row_orders(sides: str, blocks: int, key: str) -> list[str]:
    """Every permutation of the sides equally often (when `blocks` allows), in a seeded order."""
    if blocks <= 0:
        raise Refused(f"{key}: {blocks} blocks")
    if len(sides) < 2:
        raise Refused(f"{key}: nothing to pair with sides {sides!r}")
    permutations = ["".join(p) for p in itertools.permutations(sides)]
    orders = (permutations * (blocks // len(permutations) + 1))[:blocks]
    random.Random(f"{protocol.ORDER_SEED}:{key}").shuffle(orders)
    return orders


def matrix(
    lanes=LANES, jobs=None, groups=GROUPS, corpus=CORPUS_DECKS, blocks=None
) -> list[dict]:
    unknown = set(jobs or ()) - set(fp14_jobs.JOBS)
    if unknown:
        raise Refused(f"unknown jobs: {sorted(unknown)}")
    cells = {
        "headline": [
            (name, fp14_jobs.JOBS[name].inputs) for name in fp14_jobs.HEADLINE
        ],
        "scale": [(name, (deck,)) for name, deck in fp14_jobs.SCALE],
        "corpus": [
            (name, (f"corpus-{at:02d}",))
            for name in fp14_jobs.CORPUS_JOBS
            for at in range(corpus)
        ],
        "supplemental": [(name, (deck,)) for name, deck in fp14_jobs.SUPPLEMENTAL],
    }
    rows = []
    for group in GROUPS:
        if group not in groups:
            continue
        default = CORPUS_BLOCKS if group == "corpus" else protocol.BLOCKS
        for lane in lanes:
            for name, inputs in cells[group]:
                if jobs and name not in jobs:
                    continue
                job = fp14_jobs.JOBS[name]
                key = f"{lane}/{name}/{'+'.join(inputs)}"
                count = default if blocks is None else blocks
                rows.append(
                    {
                        "key": key,
                        "lane": lane,
                        "job": name,
                        "inputs": list(inputs),
                        "group": group,
                        "required": group in REQUIRED,
                        "sides": job.sides,
                        "unavailable": dict(job.unavailable),
                        "workers": job.threads,
                        "blocks": count,
                        "orders": row_orders(job.sides, count, key),
                    }
                )
    if not rows:
        raise Refused("the selection holds no row")
    return rows


def is_official(lanes, jobs, groups, corpus, blocks) -> bool:
    return (
        set(LANES) <= set(lanes)
        and not jobs
        and set(REQUIRED) <= set(groups)
        and (corpus == CORPUS_DECKS or "corpus" not in groups)
        and blocks is None
    )


def selected(rows: list[dict], select: str) -> list[dict]:
    """The part of a frozen plan one invocation runs; the plan and its receipts keep every row."""
    if select == "all":
        return rows
    found = [row for row in rows if row["required"] == (select == "required")]
    if not found:
        raise Refused(f"the plan has no {select} row")
    return found


def describe(rows: list[dict]) -> str:
    lines = []
    for row in rows:
        gap = "".join(
            f" {s} unavailable: {why}" for s, why in row["unavailable"].items()
        )
        lines.append(
            f"{row['key']} [{row['group']}] sides={row['sides']} blocks={row['blocks']} "
            f"workers={row['workers']}{gap}\n    {' '.join(row['orders'])}"
        )
    samples = sum(row["blocks"] * len(row["sides"]) for row in rows)
    lines.append(f"{len(rows)} rows, {samples} timed workers")
    return "\n".join(lines)


# ---- identity

_PROBE = """
import hashlib, json, os, platform, sys, sysconfig
out = {
    "version": sys.version,
    "minor": "%d.%d" % sys.version_info[:2],
    "build": list(platform.python_build()),
    "compiler": platform.python_compiler(),
    "base_prefix": sys.base_prefix,
    "gil": getattr(sys, "_is_gil_enabled", lambda: True)()
           and not sysconfig.get_config_var("Py_GIL_DISABLED"),
}
from importlib import metadata
out["packages"] = {d.metadata["Name"]: d.version for d in metadata.distributions()}
try:
    import pptx
    out["pptx"] = {"version": pptx.__version__, "origin": pptx.__file__}
except ImportError:
    out["pptx"] = None
try:
    import lxml
    out["lxml"] = True
except ImportError:
    out["lxml"] = False
try:
    import rusty_pptx
    native = rusty_pptx._native
    def sha256(path):
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    root = os.path.dirname(rusty_pptx.__file__)
    payload = {}
    for folder, folders, files in os.walk(root):
        folders[:] = [f for f in folders if f != "__pycache__"]
        for name in files:
            path = os.path.join(folder, name)
            member = os.path.relpath(path, root).replace(os.sep, "/")
            payload["rusty_pptx/" + member] = sha256(path)
    out["rusty_pptx"] = {
        "origin": rusty_pptx.__file__,
        "native": native.__file__,
        "native_sha256": sha256(native.__file__),
        "payload_sha256": hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()
        ).hexdigest(),
        "source_hash": native.__source_hash__,
        "profile": native.__build_profile__,
        "opt_level": native.__build_opt_level__,
        "test_hooks": native.__test_hooks__,
    }
except ImportError:
    out["rusty_pptx"] = None
print(json.dumps(out))
"""


def _within(deadline: float | None, timeout: float) -> float:
    if deadline is None:
        return timeout
    left = deadline - time.time()
    if left <= 0:
        raise DeadlineCut("deadline reached")
    return min(timeout, max(1.0, left))


def probe(python: str, deadline: float | None = None) -> dict:
    verdict = fp14_watch.run([python, "-I", "-c", _PROBE], _within(deadline, 120))
    if verdict.kind == "hang":
        _within(deadline, 120)
    if verdict.kind != "ok":
        raise Refused(f"{python}: {verdict.kind} {verdict.stderr[-1000:]}")
    return json.loads(verdict.stdout.splitlines()[-1])


def wheel_identity(wheel: Path) -> dict:
    with zipfile.ZipFile(wheel) as package:
        payload = {
            name: hashlib.sha256(package.read(name)).hexdigest()
            for name in package.namelist()
            if name.startswith("rusty_pptx/") and not name.endswith("/")
        }
    natives = {n: d for n, d in payload.items() if n.endswith((".so", ".pyd"))}
    if not natives:
        raise Refused(f"{wheel.name} holds no native module")
    return {
        "name": wheel.name,
        "sha256": fp14_fixtures.sha256(wheel),
        "natives": natives,
        "payload_sha256": sha256_json(payload),
    }


def identity_problems(
    lane: str, oracle: dict, candidate: dict, wheel: dict, source_hash: str
) -> list[str]:
    problems = []
    if not oracle["pptx"] or oracle["pptx"]["version"] != "1.0.2":
        problems.append("the oracle does not have python-pptx 1.0.2")
    if oracle["rusty_pptx"]:
        problems.append("the oracle has rusty_pptx installed")
    if candidate["pptx"] or candidate["lxml"]:
        problems.append("the candidate environment has python-pptx or lxml")
    for name, side in (("oracle", oracle), ("candidate", candidate)):
        if side["minor"] != lane:
            problems.append(f"the {name} is CPython {side['minor']}, not {lane}")
        if not side["gil"]:
            problems.append(f"the {name} is a free-threaded CPython")
    for key in ("version", "build", "compiler", "base_prefix"):
        if oracle[key] != candidate[key]:
            problems.append(f"oracle and candidate differ in {key}")
    library = candidate["rusty_pptx"]
    if not library:
        return [*problems, "the candidate has no rusty_pptx"]
    if library["native_sha256"] not in wheel["natives"].values():
        problems.append(
            f"the installed native module is not the one in {wheel['name']}"
        )
    if library["payload_sha256"] != wheel["payload_sha256"]:
        problems.append(
            f"the installed package is not {wheel['name']}'s, file for file"
        )
    if library["source_hash"] != source_hash:
        problems.append(
            f"stale wheel: built from {library['source_hash'][:12]}, "
            f"this checkout is {source_hash[:12]}"
        )
    if library["profile"] != "release" or library["opt_level"] != "3":
        problems.append("the wheel is not a release build")
    if library["test_hooks"]:
        problems.append("the wheel has test hooks")
    if "-packages" not in library["native"]:
        problems.append("rusty_pptx is not imported from site-packages")
    return problems


def lane_identities(
    lanes: dict[str, tuple[str, str]], wheel: dict, deadline: float | None = None
) -> dict:
    from tests.oracle.harness import source_hash

    expected = source_hash(REPO, timeout=_within(deadline, 60))
    found = {}
    for lane, (oracle_python, candidate_python) in lanes.items():
        oracle = probe(oracle_python, deadline)
        candidate = probe(candidate_python, deadline)
        problems = identity_problems(lane, oracle, candidate, wheel, expected)
        if problems:
            raise Refused(f"lane {lane}: " + "; ".join(problems))
        found[lane] = {
            "oracle_python": oracle_python,
            "candidate_python": candidate_python,
            "oracle": oracle,
            "candidate": candidate,
        }
    return found


def runner_hashes() -> dict:
    found = {
        path.relative_to(REPO).as_posix(): path
        for pattern in RUNNER_GLOBS
        for path in REPO.glob(pattern)
        if not path.name.startswith("test_") and path.name != "conftest.py"
    }
    return {
        name: fp14_fixtures.sha256(path)
        for name, path in sorted(found.items())
        if name not in UNFROZEN
    }


def host_identity() -> dict:
    """What every window of a plan must share with it."""
    mac = sys.platform == "darwin"
    return {
        "system": "macOS" if mac else platform.system(),
        "release": platform.mac_ver()[0] if mac else platform.release(),
        "arch": platform.machine(),
        "cpu": _cpu_model(),
        "power": _power(),
        "power_mode": _governor(),
    }


# ---- the run-owned directory

_REAPER = """
import os, shutil, signal, subprocess, sys
folder = sys.argv[1]
sys.stdin.buffer.read()
listed = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,command="],
                        capture_output=True, text=True).stdout
for line in listed.splitlines():
    pid, _, command = line.strip().partition(" ")
    if folder in command and "fp14_" in command and int(pid) != os.getpid():
        try:
            os.kill(int(pid), signal.SIGKILL)
        except OSError:
            pass
shutil.rmtree(folder, ignore_errors=True)
"""


def _stop(number, frame):
    raise SystemExit(128 + number)


@contextlib.contextmanager
def owned_scratch(parent: Path | None = None, need: int = MIN_FREE_BYTES):
    """A directory that is deleted on every exit. Children inherit it as their `TMPDIR`, so a
    temporary file of theirs cannot outlive a killed process."""
    folder = Path(tempfile.mkdtemp(prefix="fp14-", dir=parent)).resolve()
    reaper = None
    previous = {}
    temporary = os.environ.get("TMPDIR")
    try:
        if REPO in folder.parents:
            raise Refused(f"scratch {folder} is inside the repository")
        if shutil.disk_usage(folder).free < need:
            raise Refused(f"less than {need >> 30} GiB free for {folder}")
        reaper = subprocess.Popen(
            [sys.executable, "-I", "-c", _REAPER, str(folder)],
            stdin=subprocess.PIPE,
            start_new_session=True,
        )
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            previous[number] = signal.signal(number, _stop)
        (folder / "tmp").mkdir()
        os.environ["TMPDIR"] = str(folder / "tmp")
        yield folder
    finally:
        if temporary is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = temporary
        for number, handler in previous.items():
            signal.signal(number, handler)
        shutil.rmtree(folder, ignore_errors=True)
        if reaper is not None:
            reaper.stdin.close()
            reaper.wait()


def cap_memory() -> None:
    given = int(os.environ.get("RUSTY_PPTX_MEMORY_MB") or 0)
    os.environ["RUSTY_PPTX_MEMORY_MB"] = str(min(given or MEMORY_MB, MEMORY_MB))
    child_watch.require_measure()


# ---- workers


def _load1() -> float:
    return os.getloadavg()[0]


class Workers:
    def __init__(
        self, scratch: Path, worker=WORKER, deadline=None, load=_load1, host=None
    ):
        self.scratch, self.worker = scratch, Path(worker)
        self.deadline, self.load = deadline, load
        self.host = host or host_identity

    def _remaining(self) -> float:
        return float("inf") if self.deadline is None else self.deadline - time.time()

    def wait_for_quiet(self) -> float:
        started = time.monotonic()
        while True:
            if self._remaining() <= 0:
                raise DeadlineCut("deadline reached")
            found = self.load()
            if found <= protocol.LOAD_CEILING:
                return found
            if time.monotonic() - started >= protocol.LOAD_WAIT_SECONDS:
                raise LoadTooHigh(
                    f"load {found:.2f} for {protocol.LOAD_WAIT_SECONDS:.0f} s"
                )
            time.sleep(min(5.0, max(0.1, self._remaining())))

    def call(self, python: str, side: str, spec: dict, timeout: float) -> dict:
        folder = self.scratch / "work"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
        answer = folder / "answer.json"
        request = folder / "spec.json"
        request.write_text(
            json.dumps(
                {
                    **spec,
                    "scratch": str(folder),
                    "answer": str(answer),
                    "worker": str(self.worker),
                    "verifier": sys.executable,
                }
            ),
            encoding="utf-8",
        )
        verdict = fp14_watch.run(
            [python, "-I", str(self.worker), "--side", side, "--spec", str(request)],
            timeout,
        )
        if verdict.kind == "ok" and answer.exists():
            found = json.loads(answer.read_text(encoding="utf-8"))
            return {**found, "child_peak_bytes": verdict.peak}
        if verdict.kind == "invalid-memory":
            return {"status": "memory", "kind": verdict.kind, "error": verdict.why}
        return {
            "status": "error",
            "kind": verdict.kind,
            "error": f"{verdict.kind} {verdict.why} {verdict.stderr[-3000:]}",
        }

    def sample(
        self, python, side, row, case, phase, block, reps, state: dict, quiet=True
    ) -> dict:
        """One worker. `state` carries the side's preimports and verified outputs forward."""
        before = self.wait_for_quiet() if quiet else self.load()
        left = self._remaining()
        answer = self.call(
            python,
            side,
            {
                "mode": "sample",
                "row": row["key"],
                "job": row["job"],
                "phase": phase,
                "block": block,
                "reps": reps,
                "paths": case["paths"],
                "expected": {"sections": case["expected"]["sections"]},
                "expected_dir": case["expected_dir"],
                "preimport": sorted(state["preimport"]),
                "verified": sorted(state["verified"]),
            },
            max(1.0, min(protocol.CHILD_TIMEOUT_SECONDS, left)),
        )
        if answer.get("kind") == "hang" and self._remaining() <= 0:
            raise DeadlineCut("deadline reached during a sample")
        state["verified"].update(answer.pop("verified", ()))
        if phase in ("preflight", "calibration"):
            state["preimport"].update(answer.get("imported_while_timed", ()))
        return {
            **answer,
            "row": row["key"],
            "job": row["job"],
            "side": side,
            "phase": phase,
            "block": block,
            "reps": reps,
            "load": [before, self.load()],
        }


def run_settings() -> dict:
    """The protocol values a plan freezes and a report judges raw samples by."""
    return {
        "alpha": protocol.ALPHA,
        "bootstrap_resamples": protocol.BOOTSTRAP_RESAMPLES,
        "bootstrap_seed": protocol.BOOTSTRAP_SEED,
        "blocks": protocol.BLOCKS,
        "warmups": protocol.WARMUPS,
        "min_timed_seconds": protocol.MIN_TIMED_SECONDS,
        "calibration_reps": protocol.CALIBRATION_REPS,
        "calibration_margin": protocol.CALIBRATION_MARGIN,
        "calibration_cold": CALIBRATION_COLD,
        "count_rounds": COUNT_ROUNDS,
        "warmup_headroom": WARMUP_HEADROOM,
        "order_seed": protocol.ORDER_SEED,
        "max_load": protocol.LOAD_CEILING,
        "load_wait_seconds": protocol.LOAD_WAIT_SECONDS,
        "child_timeout_seconds": protocol.CHILD_TIMEOUT_SECONDS,
        "memory_mb": MEMORY_MB,
    }


def _positive(values, count: int) -> bool:
    return (
        isinstance(values, list)
        and len(values) == count
        and all(type(v) is int and v > 0 for v in values)
    )


def _load_ok(readings, ceiling: float) -> bool:
    return (
        isinstance(readings, list)
        and len(readings) == 2
        and all(isinstance(v, (int, float)) and 0 <= v <= ceiling for v in readings)
    )


def sample_problem(
    sample: dict,
    identity: dict | None = None,
    *,
    row: dict,
    reps: int,
    settings: dict | None = None,
) -> tuple[str, str]:
    """("", "") for a sample that is evidence of `reps` correct operations of `row`, else
    ("invalid" | "memory" | "failed" | "load", why). The controller and the report both judge
    every sample here, from its raw fields."""
    settings = settings or run_settings()
    side = f"side {sample.get('side')}"
    if sample["status"] == "memory":
        return "memory", f"{side}: INVALID-memory: {sample['error']}"
    if sample["status"] == "wrong":
        why = [*sample.get("mismatches", ()), *sample.get("problems", ())]
        why += [f"foreign module {m}" for m in sample.get("foreign", ())]
        return "invalid", f"{side}: {why[:5]}"
    if sample["status"] != "ok":
        return "failed", f"{side}: {sample.get('error', '')[-600:]}"
    for name in ("mismatches", "problems", "foreign"):
        if sample.get(name) != []:
            return "invalid", f"{side}: {name} {sample.get(name)}"
    if (sample.get("row"), sample.get("job")) != (row["key"], row["job"]):
        return "failed", f"{side}: a sample of {sample.get('row')}"
    ceiling = settings["memory_mb"] << 20
    for name in ("child_peak_bytes", "lifetime_peak_bytes"):
        held = sample.get(name)
        if not held or not 0 < held <= ceiling:
            return "memory", f"{side}: INVALID-memory: {name} {held} B"
    if identity is not None:
        name = "pptx" if sample["side"] == "A" else "rusty_pptx"
        found = sample["origins"].get(name)
        if found is not None and found != identity[name]["origin"]:
            return "invalid", f"{side}: {name} came from {found}"
    if sample.get("digest") != row.get("expected_digest"):
        return "invalid", f"{side}: the result digest is not the expected one"
    if sample.get("reps") != reps:
        return "failed", f"{side}: {sample.get('reps')} repetitions, not {reps}"
    for name in ("wall_ns", "cpu_ns"):
        if not _positive(sample.get(name), reps):
            return "failed", f"{side}: {name} is not {reps} positive readings"
    if not sample.get("peak_rss_bytes", 0) > 0:
        return "memory", f"{side}: INVALID-memory: no peak RSS"
    late = sample.get("imported_while_timed")
    if sample["phase"] in ("warmup", "block") and late != []:
        return "failed", f"{side}: imported while timed: {(late or ['?'])[:5]}"
    if not _load_ok(sample.get("load"), float("inf")):
        return "failed", f"{side}: no load readings"
    if sample["phase"] == "block":
        timed = sum(sample["wall_ns"]) / 1e9
        if timed < settings["min_timed_seconds"]:
            return "failed", f"{side}: only {timed * 1000:.1f} ms timed"
        if not _load_ok(sample["load"], settings["max_load"]):
            return "load", f"{side}: load {max(sample['load']):.2f}"
    return "", ""


def _row_status(kind: str) -> str:
    return "incomplete" if kind == "failed" else "invalid"


def _python(plan: dict, row: dict, side: str) -> str:
    lane = plan["lanes"][row["lane"]]
    return lane["oracle_python"] if side == "A" else lane["candidate_python"]


def _identity(plan: dict, row: dict, side: str) -> dict | None:
    lane = plan["lanes"][row["lane"]]
    return lane.get("oracle" if side == "A" else "candidate")


def _state(sides: str) -> dict:
    return {side: {"preimport": set(), "verified": set()} for side in sides}


def ran(block: dict) -> bool:
    """A block cut by the load, the deadline or a signal is neither, and runs again."""
    return bool(block.get("verified") or block.get("failed"))


def prior_blocks(receipts: list[dict], key: str) -> tuple[dict, dict, str]:
    """From earlier receipts: the attempted blocks (index -> verified), the frozen repetition
    counts, and why the row may not run again."""
    attempted: dict[int, bool] = {}
    reps: dict = {}
    closed = ""
    for receipt in receipts:
        row = receipt["rows"].get(key)
        if row is None:
            continue
        if row["status"] == "invalid":
            closed = row["reason"]
        if row["reps"]:
            if reps and reps != row["reps"]:
                raise Refused(f"{key}: earlier receipts disagree on repetitions")
            reps = row["reps"]
        for block in row["blocks"]:
            if not ran(block):
                continue
            if block["index"] in attempted:
                raise Refused(f"{key}: block {block['index']} is in two receipts")
            attempted[block["index"]] = bool(block.get("verified"))
    return attempted, reps, closed


def _count(fastest_ns: int) -> int:
    return reps_for(
        fastest_ns / 1e9, protocol.MIN_TIMED_SECONDS * protocol.CALIBRATION_MARGIN
    )


def run_row(plan, row, case, workers: Workers, record: dict, prior, checkpoint) -> None:
    attempted, reps, closed = prior

    def finish(status, reason=""):
        record["status"], record["reason"] = status, reason

    if closed:
        return finish("invalid", closed)
    if row.get("blocked"):
        return finish(row["blocked"]["status"], row["blocked"]["reason"])
    todo = [at for at in range(row["blocks"]) if at not in attempted]
    if not todo:
        done = all(attempted.values())
        return finish("complete" if done else "incomplete", "no block left to run")

    state = _state(row["sides"])

    def one(side, phase, block, count):
        sample = workers.sample(
            _python(plan, row, side),
            side,
            row,
            case,
            phase,
            block,
            count,
            state[side],
        )
        problem = sample_problem(
            sample, _identity(plan, row, side), row=row, reps=count
        )
        return sample, problem

    for side in row["sides"]:
        sample, (kind, why) = one(side, "preflight", None, 1)
        record["preflight"][side] = sample
        if kind:
            return finish(_row_status(kind), why)
    frozen = bool(reps)
    counts, fastest = dict(reps), {}
    if not frozen:
        for side in row["sides"]:
            sample, (kind, why) = one(
                side, "calibration", None, protocol.CALIBRATION_REPS
            )
            record["calibration"][side] = sample
            if kind:
                return finish(_row_status(kind), why)
            walls = sample["wall_ns"]
            fastest[side] = min(walls[CALIBRATION_COLD:] or walls)
            counts[side] = _count(fastest[side])
    for _ in range(COUNT_ROUNDS):
        for at in range(protocol.WARMUPS):
            for side in row["orders"][at % len(row["orders"])]:
                sample, (kind, why) = one(side, "warmup", at, counts[side])
                record["warmups"].append(sample)
                if kind:
                    return finish(_row_status(kind), why)
                if not frozen:
                    fastest[side] = min(fastest[side], *sample["wall_ns"])
        # a block of repetitions all as fast as the fastest seen must still clear it
        floor = protocol.MIN_TIMED_SECONDS * WARMUP_HEADROOM
        short = [
            side for side, wall in fastest.items() if counts[side] * wall < floor * 1e9
        ]
        if not short:
            break
        for side in short:
            counts[side] = _count(fastest[side])
    else:
        return finish(
            "incomplete",
            f"sides {''.join(short)} stayed under "
            f"{floor * 1000:g} ms after {COUNT_ROUNDS} rounds",
        )
    reps = record["reps"] = counts
    checkpoint()

    streak = busy = 0
    for at in todo:
        block = {"index": at, "order": row["orders"][at], "samples": {}}
        record["blocks"].append(block)
        failures = []
        try:
            for side in block["order"]:
                sample, (kind, why) = one(side, "block", at, reps[side])
                block["samples"][side] = sample
                if kind in ("invalid", "memory"):
                    block["failed"] = why
                    return finish("invalid", f"block {at}: {why}")
                if kind == "load":
                    block["cut"] = True
                    record["reason"] = record["reason"] or f"block {at}: {why}"
                    break
                if kind:
                    failures.append(why)
            if "host" in plan and workers.host() != plan["host"]:
                raise HostChanged("the host changed during the run")
        except BaseException:
            block["cut"] = True
            raise
        if block.get("cut"):
            busy += 1
        elif failures:
            block["failed"] = "; ".join(failures)
            record["reason"] = record["reason"] or f"block {at}: {block['failed']}"
            streak += 1
        else:
            block["verified"] = True
            streak = busy = 0
        checkpoint()
        if max(streak, busy) >= FAILED_BLOCKS_IN_A_ROW:
            break
    verified = sum(attempted.values()) + sum(
        bool(b.get("verified")) for b in record["blocks"]
    )
    finish("complete" if verified == row["blocks"] else "incomplete", record["reason"])


def _counts(row: dict, record: dict, attempted: dict) -> None:
    done = [b for b in record["blocks"] if ran(b)]
    record["planned"] = row["blocks"]
    record["attempted"] = len(done) + len(attempted)
    record["verified"] = sum(bool(b.get("verified")) for b in done) + sum(
        attempted.values()
    )


def write_atomically(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=1), encoding="utf-8")
    os.replace(temporary, path)


def public_plan(plan: dict) -> dict:
    """The plan as a receipt carries it: expectations by digest, not in full."""
    return {k: v for k, v in plan.items() if k != "expected"}


def execute(
    plan: dict,
    cases,
    out: Path,
    workers: Workers,
    *,
    diagnostic: bool,
    after: list[dict] = (),
    meta: dict | None = None,
    select: str = "all",
) -> int:
    """Run every row of `plan` and checkpoint `out` after each block; 0 when all are complete.
    `cases` may be a callable, which then runs once `out` exists."""
    if out.exists():
        raise Refused(f"refusing to overwrite benchmark evidence: {out}")
    plan_digest = sha256_json(plan)
    for earlier in after:
        if earlier["plan_sha256"] != plan_digest:
            raise Refused("an earlier receipt belongs to another plan")
        if earlier.get("host") != plan.get("host"):
            raise Refused("an earlier receipt of another host than the plan's")
    receipt = {
        "kind": "fp14-receipt",
        "schema": 1,
        "diagnostic": diagnostic or not plan["official"],
        "plan_sha256": plan_digest,
        "plan": public_plan(plan),
        "host": workers.host(),
        "after": [sha256_json(earlier) for earlier in after],
        "invocation": dict(meta or {}, started=_now()),
        "finished": False,
        "stopped": "",
        "rows": {},
    }
    todo = selected(plan["rows"], select)
    chosen = {row["key"] for row in todo}
    priors = {}
    for row in plan["rows"]:
        priors[row["key"]] = prior_blocks(after, row["key"])
        record = {
            "status": "pending" if row["key"] in chosen else "deferred",
            "reason": "",
            "reps": {},
            "preflight": {},
            "calibration": {},
            "warmups": [],
            "blocks": [],
        }
        _counts(row, record, priors[row["key"]][0])
        receipt["rows"][row["key"]] = record

    def checkpoint():
        for row in plan["rows"]:
            _counts(row, receipt["rows"][row["key"]], priors[row["key"]][0])
        write_atomically(out, receipt)

    checkpoint()
    refused = False
    try:
        if callable(cases):
            cases = cases()
        for row in todo:
            record = receipt["rows"][row["key"]]
            try:
                run_row(
                    plan,
                    row,
                    cases.get(row["key"]),
                    workers,
                    record,
                    priors[row["key"]],
                    checkpoint,
                )
            except LoadTooHigh as refusal:
                record["status"], record["reason"] = "incomplete", str(refusal)
            checkpoint()
            print(
                f"{row['key']}: {record['status']} {record['reason'][:200]}", flush=True
            )
        receipt["finished"] = True
    except DeadlineCut as cut:
        receipt["stopped"] = str(cut)
        for record in receipt["rows"].values():
            if record["status"] == "pending":
                record["status"], record["reason"] = "incomplete", str(cut)
    except Refused:
        refused = True
        raise
    except BaseException as error:
        receipt["stopped"] = repr(error)
        raise
    finally:
        receipt["invocation"]["ended"] = _now()
        if refused:
            out.unlink()
        else:
            checkpoint()
    done = all(receipt["rows"][key]["status"] == "complete" for key in chosen)
    return 0 if done else 1


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


# ---- inputs


def materialise(plan: dict, staged: Path, fixtures: Path | None, workers: Workers):
    """Inputs and expectations under `staged`: {row key: case}, the fixture manifest and the
    expectation of each row."""
    corpus_rows = [r for r in plan["rows"] if r["group"] == "corpus"]
    names = fp14_fixtures.base_names(
        name for r in plan["rows"] if r["group"] != "corpus" for name in r["inputs"]
    )
    builder = next(iter(plan["lanes"].values()))["oracle_python"]
    root = staged / "fixtures"
    if fixtures is None:
        manifest = fp14_fixtures.stage(root, names, builder)
    else:
        source = fixtures.resolve()
        manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
        problems = fp14_fixtures.verify_staged(manifest, source)
        if problems or not set(names) <= set(manifest):
            raise Refused(f"staged fixtures differ: {problems[:3]}")
        manifest = {name: manifest[name] for name in names}
        for name in names:
            shutil.copytree(source / name, root / name)
    paths = {}
    meta = {}
    for row in plan["rows"]:
        if row["group"] != "corpus":
            paths[row["key"]] = [
                path
                for name in row["inputs"]
                for path in fp14_fixtures.input_paths(manifest, root, name)
            ]
            meta[row["key"]] = {
                name: manifest[fp14_fixtures.base_names([name])[0]]["meta"]
                for name in row["inputs"]
            }
    if corpus_rows:
        entries = fp14_fixtures.fetch_selected(staged, plan["corpus"])
        problems = fp14_fixtures.verify_staged(entries, staged)
        if problems:
            raise Refused(f"the corpus sample differs: {problems[:3]}")
        for row in corpus_rows:
            paths[row["key"]] = fp14_fixtures.input_paths(
                entries, staged, row["inputs"][0]
            )
            meta[row["key"]] = {}

    cases, expected = {}, {}
    shared: dict = {}
    for row in plan["rows"]:
        shared_key = (row["lane"], row["job"], tuple(row["inputs"]))
        if shared_key not in shared:
            folder = staged / "expected" / str(len(shared))
            answer = workers.call(
                plan["lanes"][row["lane"]]["oracle_python"],
                "A",
                {
                    "mode": "expect",
                    "job": row["job"],
                    "paths": paths[row["key"]],
                    "meta": meta[row["key"]],
                    "expected_dir": str(folder),
                },
                BUILD_TIMEOUT,
            )
            if answer.get("status") == "error":
                answer = {"sections": {}, "problems": [answer["error"][-600:]]}
            shared[shared_key] = (answer, str(folder))
        answer, folder = shared[shared_key]
        if row["group"] == "corpus":
            # a real deck may lack what the synthetic inputs are required to hold
            answer["problems"] = [
                p for p in answer["problems"] if not p.startswith("no ")
            ]
        expected[row["key"]] = answer
        cases[row["key"]] = {
            "paths": paths[row["key"]],
            "expected_dir": folder,
            "expected": answer,
        }
    return cases, manifest, expected


def tree_hashes(root: Path) -> dict:
    return {
        path.relative_to(root).as_posix(): fp14_fixtures.sha256(path)
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.name != ".DS_Store"
    }


def staged_cases(plan: dict, folder: Path) -> dict:
    """The cases of a frozen plan over what `--prepare` staged, which must hold exactly the
    files the plan hashed."""
    if not folder.is_dir():
        raise Refused(f"no staged directory: {folder}")
    differs = sorted(set(tree_hashes(folder).items()) ^ set(plan["staged"].items()))
    if differs:
        raise Refused(
            f"the staged files differ from the plan: {[n for n, _ in differs[:3]]}"
        )
    cases = {}
    for row in plan["rows"]:
        expected = plan["expected"][row["key"]]
        if sha256_json(expected["sections"]) != row["expected_sha256"]:
            raise Refused(f"{row['key']}: the expectation differs from the plan")
        cases[row["key"]] = {
            "paths": [str(folder / path) for path in row["input_paths"]],
            "expected_dir": str(folder / row["expected_dir"]),
            "expected": expected,
        }
    return cases


def preflight_rows(plan: dict, cases: dict, workers: Workers) -> list[str]:
    """One untimed sample per row and side, recorded in the plan. Any failure blocks the row:
    a wrong result as invalid, an execution failure as incomplete. The sides are the job's."""
    notes = []
    for row in plan["rows"]:
        problems = cases[row["key"]]["expected"]["problems"]
        if problems:
            row["blocked"] = {
                "status": "invalid",
                "reason": f"expectation: {problems[:3]}",
            }
            notes.append(f"{row['key']}: {row['blocked']['reason']}")
            continue
        state = _state(row["sides"])
        row["preflight"] = {}
        for side in row["sides"]:
            started = time.monotonic()
            sample = workers.sample(
                _python(plan, row, side),
                side,
                row,
                cases[row["key"]],
                "preflight",
                None,
                1,
                state[side],
                quiet=False,
            )
            row["preflight"][side] = {
                "side": side,
                "status": sample["status"],
                "wall_ns": sample.get("wall_ns", []),
                "peak_rss_bytes": sample.get("peak_rss_bytes"),
                "child_peak_bytes": sample.get("child_peak_bytes"),
                "process_seconds": round(time.monotonic() - started, 3),
            }
            kind, why = sample_problem(
                sample, _identity(plan, row, side), row=row, reps=1
            )
            if not kind:
                continue
            notes.append(f"{row['key']}: {why}")
            if "blocked" not in row or _row_status(kind) == "invalid":
                row["blocked"] = {"status": _row_status(kind), "reason": why}
    return notes


# ---- command line


def _lanes(values: list[str]) -> dict[str, tuple[str, str]]:
    lanes = {}
    for value in values:
        parts = value.split(":")
        if len(parts) != 3 or parts[0] in lanes:
            raise Refused(
                f"--lane wants MINOR:ORACLE:CANDIDATE once per minor: {value}"
            )
        lanes[parts[0]] = (os.path.abspath(parts[1]), os.path.abspath(parts[2]))
    if not lanes:
        raise Refused("no --lane")
    return lanes


def deadline_epoch(value: str, now: datetime.datetime | None = None) -> float:
    now = now or datetime.datetime.now().astimezone()
    if len(value) <= 5:
        hour, minute = (int(part) for part in value.split(":"))
        moment = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    else:
        moment = datetime.datetime.fromisoformat(value).astimezone()
    if moment <= now:
        raise Refused(f"the deadline {value} is past")
    return moment.timestamp()


def prepare(args) -> int:
    if args.plan.exists():
        raise Refused(f"refusing to overwrite a frozen plan: {args.plan}")
    folder = _new_directory(args.staged, "--staged")
    lanes = _lanes(args.lane)
    wheel = wheel_identity(args.wheel)
    corpus_decks = 0 if args.no_corpus else CORPUS_DECKS
    groups = [g for g in args.groups if g != "corpus" or corpus_decks]
    rows = matrix(tuple(lanes), args.jobs, groups, corpus_decks, args.blocks)
    cap_memory()
    plan = {
        "kind": "fp14-plan",
        "schema": 1,
        "created": _now(),
        "official": is_official(lanes, args.jobs, groups, corpus_decks, args.blocks),
        "settings": run_settings(),
        "amendments": list(AMENDMENTS),
        "host": host_identity(),
        "wheel": wheel,
        "runner": runner_hashes(),
        "lanes": lane_identities(lanes, wheel),
        "corpus": None,
        "rows": rows,
    }
    plan["environment"] = environment(args.wheel)
    plan["source_hash"] = next(iter(plan["lanes"].values()))["candidate"]["rusty_pptx"][
        "source_hash"
    ]
    with owned_scratch(folder.parent) as scratch:
        if any(row["group"] == "corpus" for row in rows):
            plan["corpus"] = fp14_fixtures.prepare_corpus(
                scratch / "screen", [pair[0] for pair in lanes.values()]
            )
            shutil.rmtree(scratch / "screen")
        workers = Workers(scratch)
        staged = scratch / "staged"
        cases, manifest, expected = materialise(plan, staged, args.fixtures, workers)
        plan["fixtures"] = manifest
        plan["expected"] = expected
        for row in plan["rows"]:
            row["expected_sha256"] = sha256_json(expected[row["key"]]["sections"])
            row["expected_digest"] = fp14_jobs.digest(expected[row["key"]]["sections"])
            case = cases[row["key"]]
            row["input_files"] = len(case["paths"])
            row["input_bytes"] = sum(map(os.path.getsize, case["paths"]))
            row["input_paths"] = [
                Path(p).relative_to(staged).as_posix() for p in case["paths"]
            ]
            row["expected_dir"] = (
                Path(case["expected_dir"]).relative_to(staged).as_posix()
            )
        plan["staged"] = tree_hashes(staged)
        notes = preflight_rows(plan, cases, workers)
        if tree_hashes(staged) != plan["staged"]:
            raise Refused("a preflight changed a staged file")
        os.replace(staged, folder)
    args.plan.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(args.plan, plan)
    print("\n".join(notes))
    print(f"plan {args.plan} official={plan['official']} sha256={sha256_json(plan)}")
    return 1 if any("blocked" in row for row in plan["rows"]) else 0


def _new_directory(path: Path, flag: str) -> Path:
    folder = path.resolve()
    if folder.exists() or REPO in folder.parents:
        raise Refused(f"{flag} wants a new directory outside the repository: {folder}")
    folder.parent.mkdir(parents=True, exist_ok=True)
    return folder


def stage_inputs(args) -> int:
    """The fixtures with their manifest in a directory that stays, to mount in a container.
    It appears whole or not at all; the operator who asked for it deletes it."""
    folder = _new_directory(args.stage, "--stage")
    lanes = _lanes(args.lane)
    groups = [g for g in args.groups if g != "corpus"]
    rows = matrix(tuple(lanes), args.jobs, groups, 0, args.blocks)
    cap_memory()
    with owned_scratch(folder.parent) as scratch:
        staged = scratch / "staged"
        manifest = fp14_fixtures.stage(
            staged,
            fp14_fixtures.base_names(name for r in rows for name in r["inputs"]),
            next(iter(lanes.values()))[0],
        )
        write_atomically(staged / "manifest.json", manifest)
        os.replace(staged, folder)
    return 0


def run(args) -> int:
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    if args.official and not plan["official"]:
        raise Refused("this plan is diagnostic; --official needs the full matrix")
    if args.official and args.deadline is None:
        raise Refused("--official needs --deadline")
    if args.out is None:
        raise Refused("--out is required")
    if args.fixtures is not None:
        raise Refused("--fixtures belongs to --prepare")
    if runner_hashes() != plan["runner"]:
        raise Refused("the runner changed since the plan was frozen")
    if run_settings() != plan["settings"]:
        raise Refused("the protocol settings changed since the plan was frozen")
    cap_memory()
    wheel = plan["wheel"]
    lanes = {
        lane: (found["oracle_python"], found["candidate_python"])
        for lane, found in plan["lanes"].items()
    }
    after = [json.loads(path.read_text(encoding="utf-8")) for path in args.after]
    deadline = None if args.deadline is None else deadline_epoch(args.deadline)

    def setup():
        host = host_identity()
        differs = [k for k, v in host.items() if plan["host"].get(k) != v]
        if differs:
            raise Refused(f"this host differs from the plan's in {differs}")
        if lane_identities(lanes, wheel, deadline) != plan["lanes"]:
            raise Refused("an interpreter or installed package changed since the plan")
        return staged_cases(plan, args.staged.resolve())

    with owned_scratch(args.scratch) as scratch:
        return execute(
            plan,
            setup,
            args.out,
            Workers(scratch, deadline=deadline),
            diagnostic=not args.official,
            after=after,
            select=args.rows,
            meta={
                "environment": environment(),
                "deadline": args.deadline,
                "argv": sys.argv[1:],
            },
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.fp14_run")
    mode = parser.add_mutually_exclusive_group(required=True)
    for name in ("prepare", "dry-run", "official", "smoke"):
        mode.add_argument(f"--{name}", action="store_true")
    mode.add_argument("--stage", type=Path, metavar="DIR")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--after", type=Path, nargs="+", default=[])
    parser.add_argument("--deadline")
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--lane", action="append", default=[])
    parser.add_argument("--jobs", nargs="+")
    parser.add_argument("--groups", nargs="+", choices=GROUPS, default=list(GROUPS))
    parser.add_argument("--blocks", type=int)
    parser.add_argument("--rows", choices=ROW_CHOICES, default="all")
    parser.add_argument("--no-corpus", action="store_true")
    parser.add_argument("--fixtures", type=Path)
    parser.add_argument("--staged", type=Path, metavar="DIR")
    parser.add_argument(
        "--scratch", type=Path, help="parent of the temporary directory"
    )
    args = parser.parse_args(argv)
    try:
        if args.dry_run:
            if args.plan:
                rows = json.loads(args.plan.read_text(encoding="utf-8"))["rows"]
            else:
                rows = matrix(LANES, args.jobs, args.groups, CORPUS_DECKS, args.blocks)
            print(describe(selected(rows, args.rows)))
            return 0
        if args.stage:
            return stage_inputs(args)
        if args.plan is None or args.staged is None:
            raise Refused("--plan and --staged are required")
        if args.prepare:
            if args.wheel is None:
                raise Refused("--prepare needs --wheel")
            return prepare(args)
        return run(args)
    except (Refused, child_watch.MemoryUnmeasured) as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
