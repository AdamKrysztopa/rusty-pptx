"""Runs a probe on a thread whose stack holds the recursion limit it raises.

Before CPython 3.12 a Python call nests on the C stack, so a limit of 10000 overflows the 8 MiB main
stack and kills the interpreter; the Python class the native one is compared with dies first."""

from __future__ import annotations

import sys
import threading


def roomy(function):
    if sys.version_info >= (3, 12):
        return function()
    box = []

    def run():
        try:
            box.append((True, function()))
        except BaseException as error:  # noqa: BLE001 - raised again on the caller's thread
            box.append((False, error))

    old = threading.stack_size(512 * 1024 * 1024)
    try:
        worker = threading.Thread(target=run)
        worker.start()
        worker.join()
    finally:
        threading.stack_size(old)
    ok, value = box[0]
    if not ok:
        raise value
    return value
