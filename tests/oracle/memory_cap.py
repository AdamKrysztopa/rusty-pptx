"""The memory ceiling of a test process tree, enforced from outside the processes.

A thread inside the process cannot do it: one C call such as `list(range(10**9))` holds
the GIL until the machine is out of memory. Standard library only.
"""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys

CEILING = 2 * 2**30
"""Bytes one process may hold; `RUSTY_PPTX_MEMORY_MB` replaces it, 0 turns it off."""

if sys.platform == "darwin":

    class _Usage(ctypes.Structure):
        # struct rusage_info_v0 of <sys/resource.h>
        _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [
            (name, ctypes.c_uint64)
            for name in (
                "user_time",
                "system_time",
                "idle_wakeups",
                "interrupt_wakeups",
                "pageins",
                "wired",
                "resident",
                "footprint",
                "start",
                "exit",
            )
        ]

    _libproc = ctypes.CDLL("/usr/lib/libproc.dylib")

    def footprint(pid: int) -> int:
        """Bytes `pid` holds, compressed and swapped pages included; 0 once it is gone."""
        usage = _Usage()
        if _libproc.proc_pid_rusage(pid, 0, ctypes.byref(usage)):
            return 0
        return usage.footprint

elif sys.platform == "linux":

    def footprint(pid: int) -> int:
        """Resident and swapped bytes of `pid`; 0 once it is gone."""
        try:
            with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as f:
                return 1024 * sum(
                    int(line.split()[1])
                    for line in f
                    if line.startswith(("VmRSS:", "VmSwap:"))
                )
        except OSError:
            return 0

else:

    def footprint(pid: int) -> int:
        """No measure on this platform: the ceiling is not enforced."""
        return 0


def peak_footprint(pid: int) -> int:
    """The most `pid` ever held, the kernel's own mark: on macOS the lifetime peak of what
    `footprint` reads, on Linux the peak resident size (`VmHWM`); 0 where unmeasured."""
    if sys.platform == "darwin":
        usage = (ctypes.c_uint64 * 64)()
        if _libproc.proc_pid_rusage(pid, 4, ctypes.byref(usage)):
            return 0
        # struct rusage_info_v4: two words of uuid, then `ri_lifetime_max_phys_footprint`
        # as the 29th counter.
        return usage[30]
    if sys.platform == "linux":
        try:
            with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as f:
                return 1024 * sum(
                    int(line.split()[1]) for line in f if line.startswith("VmHWM:")
                )
        except OSError:
            return 0
    return 0


def ceiling() -> int:
    given = os.environ.get("RUSTY_PPTX_MEMORY_MB")
    return CEILING if given is None else int(given) * 2**20


def processes(root: int) -> dict[int, str]:
    """`root` and every process under it, each with the name of its program."""
    listed = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,comm="],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    children: dict[int, list[int]] = {}
    names: dict[int, str] = {}
    for line in listed.split("\n"):
        fields = line.split(None, 2)
        if len(fields) == 3:
            pid, parent = int(fields[0]), int(fields[1])
            children.setdefault(parent, []).append(pid)
            names[pid] = fields[2].rsplit("/", 1)[-1]
    found = [root]
    for pid in found:
        found.extend(children.get(pid, ()))
    return {pid: names.get(pid, "") for pid in found}


def over(
    root: int, spare: tuple[str, ...] = (), limit: int | None = None
) -> str | None:
    """Why the tree under `root` has to die: its largest process, if over `limit` (the
    ceiling). Programs named in `spare` are not measured."""
    limit = ceiling() if limit is None else limit
    if not limit or sys.platform not in ("darwin", "linux"):
        return None
    measured = [
        (footprint(pid), pid)
        for pid, name in processes(root).items()
        if name not in spare
    ]
    held, pid = max(measured, default=(0, root))
    if held <= limit:
        return None
    return f"process {pid} held {held // 2**20} MB, over the ceiling of {limit // 2**20} MB"


def kill_tree(root: int) -> None:
    for pid in reversed(processes(root)):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
