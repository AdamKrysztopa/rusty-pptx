"""Run one harness process under a wall clock and a memory ceiling, from outside it.

The ceiling is the lanes', and never above their 2 GB default: `RUSTY_PPTX_MEMORY_MB` can lower
it here, while raising it (or 0, off) is for the one large-memory test of the hooks lane.
macOS and Linux only: where a process's memory cannot be measured nothing is run."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass

from tests.oracle import memory_cap

COMPILERS = ("cargo", "rustc", "clippy-driver", "cc", "clang", "ld")
"""Spared by the ceiling (rule L6.1), as in the lanes; the wall clock still holds for them."""
TAIL = 1 << 16
"""Bytes of a child's output that are read back; the rest stays on disk."""
GUARD = "RUSTY_PPTX_GUARDED"
PEAK_RSS = """
import resource, sys
def peak_rss(resource=resource, platform=sys.platform, open=open):
    # On Linux ru_maxrss also counts the spawner: execve folds the old image's high-water
    # mark into it. VmHWM is this image's alone.
    if platform == "linux":
        with open("/proc/self/status", "rb") as status:
            for line in status:
                if line.startswith(b"VmHWM:"):
                    return int(line.split()[1]) * 1024
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if platform == "darwin" else peak * 1024
"""
"""Source for a child program: the most bytes it has held itself."""
WATCHDOG = (
    PEAK_RSS
    + """
import os, threading, time
def watch(mib, seconds=float("inf"), says=""):
    def poll():
        start = time.monotonic()
        while peak_rss() < mib * 2**20 and time.monotonic() - start < seconds:
            time.sleep(0.02)
        if says:
            print(says, flush=True)
        os._exit(97)
    threading.Thread(target=poll, daemon=True).start()
"""
)
"""Source for a child program: `watch` ends it with status 97 past `mib` or `seconds`."""


class MemoryUnmeasured(RuntimeError):
    pass


def require_measure() -> None:
    """Refuse a run whose memory ceiling could not be enforced."""
    if sys.platform in ("darwin", "linux") and memory_cap.footprint(os.getpid()):
        return
    raise MemoryUnmeasured(
        f"refusing to run: the memory of a process cannot be measured on {sys.platform}, "
        "so its ceiling cannot be enforced; run on macOS or Linux"
    )


def limit() -> int:
    """Bytes one process of a harness child may hold."""
    return min(memory_cap.ceiling() or memory_cap.CEILING, memory_cap.CEILING)


def require_ceiling() -> None:
    """Refuse to start workers that another watcher, reading the environment, would allow over
    this module's ceiling (the differential harness's own)."""
    if memory_cap.ceiling() != limit():
        raise RuntimeError(
            "refusing to run: RUSTY_PPTX_MEMORY_MB would let a worker hold more than "
            f"{memory_cap.CEILING // 2**20} MB; unset it"
        )


def _kill(proc: subprocess.Popen) -> None:
    memory_cap.kill_tree(proc.pid)
    proc.wait()


@dataclass
class Verdict:
    kind: str
    """"ok", "error" (non-zero exit), "crash" (killed by a signal), "hang" or "memory"."""
    code: int
    stdout: str
    stderr: str
    seconds: float
    why: str = ""


def _tail(stream) -> str:
    size = stream.seek(0, os.SEEK_END)
    stream.seek(max(size - TAIL, 0))
    return stream.read().decode("utf-8", "ignore")


def run(
    argv: list,
    timeout: float,
    *,
    cwd=None,
    spare: tuple = (),
    env: dict | None = None,
    inherit: bool = False,
    log: pathlib.Path | None = None,
) -> Verdict:
    """The child's tree is killed after `timeout` seconds or when a process of it, other than a
    program named in `spare`, is over the memory ceiling. `inherit` leaves its output on this
    process's streams; `log` keeps its stderr in that file."""
    require_measure()
    with (
        tempfile.TemporaryFile() as out,
        open(log, "w+b") if log else tempfile.TemporaryFile() as err,
    ):
        started = time.monotonic()
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=None if inherit else out,
            stderr=None if inherit else err,
            cwd=cwd,
            env=env,
        )
        kind, why = "", ""
        try:
            while proc.poll() is None:
                time.sleep(0.1)
                if time.monotonic() - started > timeout:
                    kind, why = "hang", f"ran past {timeout:.0f} s"
                else:
                    why = memory_cap.over(proc.pid, spare=spare, limit=limit()) or ""
                    kind = "memory" if why else ""
                if kind:
                    _kill(proc)
        finally:
            if proc.poll() is None:
                _kill(proc)
        seconds = time.monotonic() - started
        texts = [_tail(out), _tail(err)]
    code = proc.returncode
    kind = kind or ("ok" if code == 0 else "crash" if code < 0 else "error")
    return Verdict(kind, code, texts[0], texts[1], seconds, why)


def guard(argv: list, timeout: float, spare: tuple = ()) -> int | None:
    """None inside the guard. Otherwise run `argv`, this program again, as a child under the
    ceiling and `timeout` seconds, and return the exit status the caller leaves with."""
    if os.environ.get(GUARD) == str(os.getppid()):
        return None
    sys.stdout.flush()
    env = {**os.environ, GUARD: str(os.getpid())}
    try:
        verdict = run(argv, timeout, spare=spare, env=env, inherit=True)
    except MemoryUnmeasured as refusal:
        print(refusal, file=sys.stderr)
        return 2
    if verdict.kind in ("hang", "memory"):
        print(f"killed: {verdict.kind}: {verdict.why}", file=sys.stderr)
        return 137
    return verdict.code if verdict.code >= 0 else 128 - verdict.code
