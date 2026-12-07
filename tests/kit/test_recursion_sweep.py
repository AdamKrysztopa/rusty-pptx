"""A native cycle through Python intermediaries never overflows the C stack.

kind x intermediary x limit = 6 x 5 x 4 = 120 subprocess cases per interpreter, 20 s each: the
cycle native `_KitReenter` -> Python -> intermediary -> native, at the recursion limits 200, 1000,
10000 and 100000, on the default stack. Pass = exit code 0 and either a value or `RecursionError`;
a signal (SIGSEGV, 139) is the failure the guard exists to prevent."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

PROBE = r"""
import itertools, sys
from rusty_pptx import _native
kind, via, limit = sys.argv[1], sys.argv[2], int(sys.argv[3])

def through(thunk):
    if via == "direct":
        return thunk()
    if via == "generator":
        def g():
            yield thunk()
        return next(g())
    if via == "iterator":
        class It:
            def __iter__(s):
                return s
            def __next__(s):
                return thunk()
        return next(It())
    if via == "map":
        return next(map(thunk, [0]))
    return next(itertools.islice(map(thunk, [0]), 1))

R = _native._KitReenter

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
sys.setrecursionlimit(limit)
try:
    OPS[kind]()
    print("ok")
except RecursionError:
    print("RecursionError")
except BaseException as exc:
    print(type(exc).__name__, exc)
"""

KINDS = ["get", "set", "call", "len", "eq", "iter"]
VIAS = ["direct", "generator", "iterator", "map", "islice"]
LIMITS = [200, 1000, 10000, 100000]


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("via", VIAS)
@pytest.mark.parametrize("kind", KINDS)
def test_a_cycle_through_python_ends_in_a_value_or_recursion_error(kind, via, limit):
    done = subprocess.run(
        [sys.executable, "-I", "-c", PROBE, kind, via, str(limit)],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert (done.returncode, done.stdout.split()[:1]) in (
        (0, ["RecursionError"]),
        (0, ["ok"]),
    ), (done.returncode, done.stdout[-200:], done.stderr[-300:])
