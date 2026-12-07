"""The stack a guarded native entry may use is what the main thread has below its arguments and
environment: the platform reports the stack's size from beneath them, so a child that is handed a
megabyte in `argv` has a megabyte less, and the guard must raise `RecursionError` before it, not a
segmentation fault after it.

The oracle is the exit status of a child that nests table iterators and `islice` levels deeper than
the stack holds, as `tests/test_t23_regressions.py` does with its chain in `argv`."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

CHILD = """
import itertools, sys
from types import SimpleNamespace
from rusty_pptx.oxml.table import CT_Table
from rusty_pptx.table import Table
sys.setrecursionlimit(10000)
it = Table(CT_Table.new_tbl(1, 1, 100, 100), None).iter_cells()
for _ in range(50000):
    it = itertools.islice(it, None)
    it = Table(SimpleNamespace(iter_tcs=lambda it=it: it), None).iter_cells()
try:
    next(it)
    print("yielded")
except RecursionError:
    print("RecursionError")
"""


def pieces(total, size):
    return ["x" * min(size, total - start) for start in range(0, total, size)]


def arguments(total, platform=sys.platform):
    # Windows takes a short command line, and its stack limits do not count the arguments.
    if platform == "win32":
        total = min(total, 30_000 - len(CHILD))
    return pieces(total, 100_000)


def padded_environment(total, platform=sys.platform):
    size = 30_000 if platform == "win32" else 100_000
    return {f"PADDING{i}": piece for i, piece in enumerate(pieces(total, size))}


def run(arguments=(), environment=None):
    done = subprocess.run(
        [sys.executable, "-c", CHILD, *arguments],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
        env=environment,
    )
    return done.returncode, done.stdout.split(), done.stderr[-300:]


@pytest.mark.parametrize("padding", [0, 500_000, 1_000_000])
def test_a_deep_native_chain_raises_with_a_large_argv(padding):
    assert run(arguments(padding))[:2] == (0, ["RecursionError"])


def test_the_environment_takes_stack_as_well():
    environment = {**os.environ, **padded_environment(1_000_000)}
    assert run(environment=environment)[:2] == (0, ["RecursionError"])


@pytest.mark.parametrize("total", [0, 500_000, 1_000_000])
def test_the_padding_is_one_each_platform_can_launch(total):
    # Linux refuses one string of 131072 bytes with its NUL (MAX_ARG_STRLEN); Windows a command
    # line, and a variable, over 32767 characters.
    linux = arguments(total, "linux")
    variables = padded_environment(total, "linux")
    assert all(len(a) + 1 <= 131_072 for a in linux)
    assert all(len(f"{k}={v}") + 1 <= 131_072 for k, v in variables.items())
    assert sum(map(len, linux)) == sum(map(len, variables.values())) == total
    windows = arguments(total, "win32")
    variables = padded_environment(total, "win32")
    assert len(CHILD) + sum(len(a) + 3 for a in windows) + 1_000 <= 32_767
    assert all(len(f"{k}={v}") <= 32_767 for k, v in variables.items())
