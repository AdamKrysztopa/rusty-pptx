"""Run crash-matrix cells against python-pptx and rusty_pptx and give each a verdict.

One child process per (side, cell): `python -I tests/crash/child.py <json>`, timed out at `timeout`
seconds. Nothing here recurses; a native stack overflow kills the child and nothing else.
Verdicts, in this order: crash, hang, memory, family (the outcome differs), depth (the first failing
depth differs; only for `direct` calls at the default recursion limit). A cell python-pptx cannot even
build is "undriven" (red) unless the target lists it in `build_only` with a reason. A crash, hang or
memory failure of either side at any depth the depth probe tries is a red cell of that class, whatever
the thresholds say. A waiver covers one outcome pair of one cell and nothing else.
"""

from __future__ import annotations

import csv
import fnmatch
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

REPO = pathlib.Path(__file__).resolve().parents[2]
CHILD = pathlib.Path(__file__).resolve().with_name("child.py")
REGISTRY = "tests.crash.targets"
DEPTH_CEILING = 60000
RSS_LIMIT_MB = float(os.environ.get("CRASH_RSS_MB", "4096"))


@dataclass
class Side:
    label: str
    python: str
    lib: str
    extra_path: tuple = ()


@dataclass
class CellResult:
    status: str
    stage: str = ""
    outcome: str = ""
    note: str = ""

    def shown(self) -> str:
        if self.status != "ok":
            return f"{self.status}{': ' + self.note if self.note else ''}"
        return f"{self.stage}:{self.outcome}"


WINDOWS_CRASHES = {
    0xC0000005: "access violation",
    0xC000001D: "illegal instruction",
    0xC00000FD: "stack overflow",
    0xC0000374: "heap corruption",
    0xC0000409: "stack buffer overrun",
}


def exit_note(code: int, platform: str | None = None) -> str:
    """How a failed child ended: a POSIX signal (negative code), or on Windows the NTSTATUS the
    process died with (0xC0000005 and kin; os.kill there is TerminateProcess with the signal
    number as a plain exit code)."""
    if (platform or sys.platform) == "win32":
        status = code & 0xFFFFFFFF
        if status >= 0xC0000000:
            name = WINDOWS_CRASHES.get(status)
            return f"exception 0x{status:08X}" + (f" ({name})" if name else "")
        return f"exit {code}"
    return f"signal {-code}" if code < 0 else f"exit {code}"


def rss_mb(pid: int) -> float | None:
    """Resident size of `pid` in MiB, or None when nothing could say (psutil, else `tasklist` on
    Windows or `ps` elsewhere): never a made-up number."""
    try:
        import psutil
    except ImportError:
        psutil = None
    if psutil is not None:
        try:
            return psutil.Process(pid).memory_info().rss / (1024 * 1024)
        except psutil.Error:
            return None
    windows = sys.platform == "win32"
    argv = (
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"]
        if windows
        else ["ps", "-o", "rss=", "-p", str(pid)]
    )
    try:
        done = subprocess.run(argv, capture_output=True, text=True, check=False)
        if windows:
            row = next(csv.reader(io.StringIO(done.stdout.strip())))
            return int(re.sub(r"\D", "", row[-1])) / 1024
        return int(done.stdout.split()[0]) / 1024
    except (OSError, StopIteration, IndexError, ValueError, csv.Error):
        return None


def run_child(argv: list, timeout: float, rss_limit_mb: float) -> tuple:
    """(exit code, stdout, stderr, "" | "timeout" | "memory" | "watchdog"): the child is killed at
    the deadline, when its resident size passes the limit, or when the size cannot be read while it
    still runs (a watchdog that cannot see holds nothing)."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
        deadline = time.monotonic() + timeout
        killed = ""
        while proc.poll() is None:
            if time.monotonic() > deadline:
                killed = "timeout"
            else:
                size = rss_mb(proc.pid)
                if size is None:
                    if proc.poll() is None:
                        killed = "watchdog"
                elif size > rss_limit_mb:
                    killed = "memory"
            if killed:
                proc.kill()
                proc.wait()
                break
            time.sleep(0.05)
        out.seek(0)
        err.seek(0)
        return (
            proc.returncode,
            out.read().decode("utf-8", "replace"),
            err.read().decode("utf-8", "replace"),
            killed,
        )


def run_cell(
    side: Side,
    target: str,
    cell: dict,
    registry: str = REGISTRY,
    timeout: float = 60,
    rss_limit_mb: float | None = None,
) -> CellResult:
    spec = json.dumps(
        {
            "repo": str(REPO),
            "registry": registry,
            "target": target,
            "lib": side.lib,
            "cell": cell,
            "extra_path": list(side.extra_path),
        }
    )
    limit = RSS_LIMIT_MB if rss_limit_mb is None else rss_limit_mb
    code, stdout, stderr, killed = run_child(
        [side.python, "-I", str(CHILD), spec], timeout, limit
    )
    if killed == "timeout":
        return CellResult("timeout", note=f"no answer in {timeout:g} s")
    if killed == "memory":
        return CellResult("memory", note=f"resident size passed {limit:g} MiB")
    if killed == "watchdog":
        return CellResult(
            "unmeasured",
            note="cannot read the child's resident size (no psutil, ps or tasklist)",
        )
    lines = [ln for ln in stdout.splitlines() if ln.startswith("{")]
    if code != 0 or len(lines) != 1:
        return CellResult("crash", note=f"{exit_note(code)}; {stderr.strip()[-160:]}")
    answer = json.loads(lines[0])
    return CellResult("ok", answer["stage"], answer["outcome"])


def waiver_for(target, key: str, python: str, oracle: str, candidate: str) -> str:
    """The divergence id waiving `key` on `python` for exactly this outcome pair, else "". A waiver
    key is `cell` (any interpreter) or `<python>|cell` (that interpreter only); the cell part is a
    glob, except `depth`."""
    for pattern, (div, w_oracle, w_candidate) in target.waivers.items():
        only, bar, cell = pattern.partition("|")
        if not bar:
            only, cell = "", pattern
        if only and only != python:
            continue
        if cell == "depth" or key == "depth":
            hit = cell == key
        else:
            hit = fnmatch.fnmatchcase(key, cell)
        if hit and (w_oracle, w_candidate) == (oracle, candidate):
            return div
    return ""


def waiver(target, name: str, python: str, oracle: str, candidate: str) -> str:
    """The divergence id that covers cell `name` with this outcome pair; `depth` has its own key."""
    if name == "depth":
        return ""
    return waiver_for(target, name, python, oracle, candidate)


def verdict(oracle: CellResult, candidate: CellResult) -> str:
    """crash | hang | family | ok, or a note when python-pptx itself could not answer. A side whose
    resident size could not be read decides nothing, so the cell fails whichever side it was."""
    if "unmeasured" in (oracle.status, candidate.status):
        return "unmeasured"
    if candidate.status in ("crash", "memory"):
        return candidate.status
    if candidate.status == "timeout":
        return "hang" if oracle.status == "ok" else f"oracle-{oracle.status}"
    if oracle.status != "ok":
        return f"oracle-{oracle.status}"
    if (oracle.stage, oracle.outcome) != (candidate.stage, candidate.outcome):
        return "family"
    return "ok"


FAILING = (
    "crash",
    "memory",
    "unmeasured",
    "hang",
    "family",
    "depth",
    "undriven",
    "build-only-stale",
)
PROCESS_VERDICT = {
    "crash": "crash",
    "memory": "memory",
    "unmeasured": "unmeasured",
    "timeout": "hang",
}


@dataclass
class CellVerdict:
    cell: str
    verdict: str
    oracle: str
    candidate: str
    waived: str = ""
    owned: str = ""

    @property
    def red(self) -> bool:
        failing = self.verdict in FAILING
        return failing and not self.waived and not self.owned


@dataclass
class TargetReport:
    target: str
    verdicts: list = field(default_factory=list)
    depth: tuple | None = None

    @property
    def red(self) -> list:
        return [v for v in self.verdicts if v.red]

    @property
    def drove(self) -> int:
        """Cells where python-pptx reached the call under test, so the cell proved something."""
        return sum(1 for v in self.verdicts if v.oracle.startswith("drive:"))


def first_failing_depth(side: Side, target: str, registry: str, timeout: float):
    """(smallest depth whose outcome differs from depth 1's, by bisection, or None; every probe whose
    process crashed, hung or ran out of memory as (depth, result)). A failed probe counts as
    "differs" for the bisection and is reported on top of it, never instead."""
    failures: list = []

    def at(n: int) -> CellResult:
        cell = {"shape": f"deep{n}", "via": "direct", "limit": "default"}
        got = run_cell(side, target, cell, registry, timeout)
        if got.status != "ok":
            failures.append((n, got))
        return got

    base = at(1)
    if base.status != "ok":
        return None, failures

    def same(n: int) -> bool:
        got = at(n)
        return got.status == "ok" and (got.stage, got.outcome) == (
            base.stage,
            base.outcome,
        )

    if same(DEPTH_CEILING):
        return None, failures
    low, high = 1, DEPTH_CEILING
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if same(middle) else (low, middle)
    return high, failures


def process_failures(who: str, failures: list) -> list:
    """One red cell per kind of process failure a side showed in the depth probe, at the lowest
    depth where it did. Nothing waives these."""
    lowest: dict = {}
    for n, got in sorted(failures, key=lambda f: f[0]):
        lowest.setdefault(got.status, (n, got))
    return [
        CellVerdict(
            f"depth/{who}/deep{n}",
            PROCESS_VERDICT[status],
            got.shown() if who == "oracle" else "",
            got.shown() if who == "candidate" else "",
        )
        for status, (n, got) in lowest.items()
    ]


def run_target(
    target,
    oracle: Side,
    candidate: Side,
    *,
    jobs: int = 4,
    timeout: float = 60,
    registry: str = REGISTRY,
    depth: bool = True,
    python: str = "checkout",
) -> TargetReport:
    cells = target.cells()
    if not cells:
        raise ValueError(f"{target.id}: a target with zero cells proves nothing")
    report = TargetReport(target.id)

    def one(cell: dict) -> CellVerdict:
        o = run_cell(oracle, target.id, cell, registry, timeout)
        c = run_cell(candidate, target.id, cell, registry, timeout)
        name = f"{cell['shape']}/{cell['via']}/{cell['limit']}"
        verdict_ = verdict(o, c)
        if verdict_ == "ok" and o.stage != "drive":
            verdict_ = "build-only" if name in target.build_only else "undriven"
        elif verdict_ == "ok" and name in target.build_only:
            verdict_ = "build-only-stale"
        waived = ""
        if verdict_ == "family":
            waived = waiver(target, name, python, o.shown(), c.shown())
        return CellVerdict(name, verdict_, o.shown(), c.shown(), waived)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        report.verdicts = list(pool.map(one, cells))
    if report.drove == 0:
        raise ValueError(f"{target.id}: python-pptx never reached the call in any cell")
    if depth and any(c["shape"].startswith("deep") for c in cells):
        probed = [
            first_failing_depth(side, target.id, registry, timeout)
            for side in (oracle, candidate)
        ]
        probes = [found for found, _ in probed]
        report.depth = tuple(probes)
        for who, (_, failures) in zip(("oracle", "candidate"), probed):
            report.verdicts += process_failures(who, failures)
        if probes[0] != probes[1]:
            shown = [f"first failing depth {p}" for p in probes]
            report.verdicts.append(
                CellVerdict(
                    "depth/direct/default",
                    "depth",
                    shown[0],
                    shown[1],
                    waiver_for(target, "depth", python, *shown),
                )
            )
    return report
