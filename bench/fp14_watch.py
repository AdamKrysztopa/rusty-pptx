"""One FP14 child under the memory ceiling.

The child's tree is polled through the kernel's own process calls, never `ps`, and killed over
the ceiling. A spike that rises and falls between two looks is caught afterwards: the child's
high-water mark comes from `os.wait4`, and a mark over the ceiling, or none, voids the step.
macOS has no address-space limit that would stop the allocation itself.
"""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass

from tests import child_watch
from tests.oracle import memory_cap

CEILING = 1536 * 2**20
INTERVAL = 0.1
TAIL = 1 << 16
_PROC_PPID_ONLY = 6
_RSS_UNIT = 1 if sys.platform == "darwin" else 1024


def limit() -> int:
    return min(child_watch.limit(), CEILING)


if sys.platform == "darwin":
    _libproc = ctypes.CDLL("/usr/lib/libproc.dylib")

    def children(pid: int) -> list[int]:
        found = (ctypes.c_int * 1024)()
        used = _libproc.proc_listpids(_PROC_PPID_ONLY, pid, found, ctypes.sizeof(found))
        return [p for p in found[: max(used, 0) // ctypes.sizeof(ctypes.c_int)] if p]

else:

    def children(pid: int) -> list[int]:
        found: list[int] = []
        try:
            for task in os.listdir(f"/proc/{pid}/task"):
                with open(f"/proc/{pid}/task/{task}/children", encoding="ascii") as f:
                    found += map(int, f.read().split())
        except OSError:
            pass
        return found


def tree(root: int) -> list[int]:
    """`root` and every process under it."""
    found = [root]
    for pid in found:
        found += children(pid)
    return found


footprint = memory_cap.footprint


def _kill(root: int) -> None:
    for pid in reversed(tree(root)):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


@dataclass
class Verdict:
    kind: str
    """"ok", "error", "crash", "hang", "memory" (killed over the ceiling) or
    "invalid-memory" (it exited, with a high-water mark over the ceiling or none)."""
    code: int
    stdout: str
    stderr: str
    seconds: float
    why: str
    peak: int
    """`ru_maxrss` of the child in bytes."""


def _tail(stream) -> str:
    size = stream.seek(0, os.SEEK_END)
    stream.seek(max(size - TAIL, 0))
    return stream.read().decode("utf-8", "ignore")


def run(argv: list, timeout: float, *, env=None, interval: float = INTERVAL) -> Verdict:
    child_watch.require_measure()
    ceiling = limit()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        started = time.monotonic()
        # its own session: a Ctrl-C at the terminal reaches the controller alone, which kills
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            env=env,
            start_new_session=True,
        )
        kind, why, reaped = "", "", None
        try:
            while reaped is None:
                done, status, usage = os.wait4(proc.pid, os.WNOHANG)
                if done:
                    reaped = status, usage
                    break
                if time.monotonic() - started > timeout:
                    kind, why = "hang", f"ran past {timeout:.0f} s"
                else:
                    held, pid = max((footprint(p), p) for p in tree(proc.pid))
                    if held > ceiling:
                        kind = "memory"
                        why = (
                            f"process {pid} held {held >> 20} MiB, "
                            f"over {ceiling >> 20} MiB"
                        )
                if kind:
                    _kill(proc.pid)
                    reaped = os.wait4(proc.pid, 0)[1:]
                else:
                    time.sleep(interval)
        finally:
            if reaped is None:
                _kill(proc.pid)
                reaped = os.wait4(proc.pid, 0)[1:]
            status, usage = reaped
            proc.returncode = os.waitstatus_to_exitcode(status)
        seconds = time.monotonic() - started
        texts = [_tail(out), _tail(err)]
    code = proc.returncode
    peak = usage.ru_maxrss * _RSS_UNIT
    if not kind:
        kind = "ok" if code == 0 else "crash" if code < 0 else "error"
        if kind == "ok" and not 0 < peak <= ceiling:
            kind = "invalid-memory"
            why = f"high-water mark {peak >> 20} MiB, ceiling {ceiling >> 20} MiB"
    return Verdict(kind, code, texts[0], texts[1], seconds, why, peak)
