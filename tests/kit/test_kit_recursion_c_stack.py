"""Native code that recurses through user Python must raise `RecursionError`, never overflow the C
stack.

The harness of frames-audit's `tests/test_recursion_c_stack.py` (fix/frames-c-unit at 4c983e4): each
case runs in a subprocess, a crash is a non-zero return code (SIGSEGV is -11), and the small stacks
are the ones that file used. Here the target is the kit's own `_KitReenter` hook class. The
surfaces of T18-T21 and the entries F1 guards by hand (part chains, chart, placeholder, connector,
freeform, foreign accessors) are not on this base or are not guarded on it, and move with their
modules (T13e, T13l): see the T13d report.
"""

from __future__ import annotations

import os
import resource
import subprocess
import sys

import pytest

SMALL_STACK = 6 * 1024 * 1024

KIT = r"""
import itertools, sys, threading
from rusty_pptx import _native
kind, via, limit, stack = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
R = _native._KitReenter

def through(thunk):
    if via == "direct":
        return thunk()
    if via == "generator":
        def g():
            yield thunk()
        return next(g())
    return next(itertools.islice(map(thunk, [0]), 1))

class Loop:
    value = property(lambda s: sub.value, lambda s, v: setattr(sub, "value", v))
    def call(s):
        return sub.call()
    def __len__(s):
        return len(sub)
    def __eq__(s, o):
        return sub == o
    __hash__ = None
    def __next__(s):
        return next(sub)

class Sub(R):
    @property
    def value(self):
        return through(lambda *a: R.value.__get__(self))
    @value.setter
    def value(self, v):
        through(lambda *a: R.value.__set__(self, v))
    def call(self):
        return through(lambda *a: R.call(self))
    def __len__(self):
        return through(lambda *a: R.__len__(self))
    def __eq__(self, o):
        return through(lambda *a: R.__eq__(self, o))
    __hash__ = None
    def __next__(self):
        return through(lambda *a: R.__next__(self))

sub = Sub(Loop())
OPS = {
    "get": lambda: sub.value,
    "set": lambda: setattr(sub, "value", 1),
    "call": lambda: sub.call(),
    "len": lambda: len(sub),
    "eq": lambda: sub == 1,
    "iter": lambda: next(sub),
}
out = []

def work():
    sys.setrecursionlimit(limit)
    try:
        OPS[kind]()
        out.append("ok")
    except RecursionError:
        out.append("RecursionError")
    except BaseException as exc:
        out.append(type(exc).__name__)

if stack:
    threading.stack_size(stack)
    worker = threading.Thread(target=work)
    worker.start()
    worker.join()
else:
    work()
print(out[0])
"""


def run_kit(kind, via, limit, stack=0, rlimit=None):
    def small_stack():
        if rlimit is not None:
            resource.setrlimit(
                resource.RLIMIT_STACK,
                (rlimit, resource.getrlimit(resource.RLIMIT_STACK)[1]),
            )

    done = subprocess.run(
        [sys.executable, "-I", "-c", KIT, kind, via, str(limit), str(stack)],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        preexec_fn=small_stack if rlimit is not None else None,
    )
    return done.returncode, done.stdout.strip()


KINDS = ["get", "set", "call", "len", "eq", "iter"]


@pytest.mark.parametrize("limit", [10000, 100000])
@pytest.mark.parametrize("via", ["direct", "generator", "islice"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_reentrant_native_level_does_not_overflow_a_small_stack(kind, via, limit):
    assert run_kit(kind, via, limit, rlimit=SMALL_STACK) == (0, "RecursionError")


@pytest.mark.parametrize("via", ["direct", "islice"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_reentrant_native_level_survives_a_1mib_thread_at_the_default_limit(
    kind, via
):
    assert run_kit(kind, via, 1000, stack=1 << 20) == (0, "RecursionError")


@pytest.mark.parametrize("kind", KINDS)
def test_a_reentrant_native_level_survives_a_1mib_thread_at_a_high_limit(kind):
    assert run_kit(kind, "direct", 100000, stack=1 << 20) == (0, "RecursionError")
