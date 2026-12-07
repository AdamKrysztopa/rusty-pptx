"""Argument vectors for probes that raise the recursion limit far past what the main stack holds.

Before CPython 3.12 a Python call nests on the C stack, so a limit of 10000 overflows the 8 MiB main
stack and kills the interpreter. The probes of both libraries then run in a thread with room for it.
"""

from __future__ import annotations

import sys

LAUNCHER = """
import sys, threading
code, sys.argv[:] = sys.argv[1], ["-c", *sys.argv[2:]]
failure = []

def main():
    try:
        exec(compile(code, "<string>", "exec"), {"__name__": "__main__"})
    except BaseException as exc:
        failure.append(exc)

threading.stack_size(512 * 1024 * 1024)
worker = threading.Thread(target=main)
worker.start()
worker.join()
if failure:
    raise failure[0]
"""


def argv(code, *args, isolated=True, roomy=True):
    flags = ["-I"] if isolated else []
    if roomy and sys.version_info < (3, 12):
        return [sys.executable, *flags, "-c", LAUNCHER, code, *args]
    return [sys.executable, *flags, "-c", code, *args]
