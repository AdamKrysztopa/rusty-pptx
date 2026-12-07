"""`Marker.size/style/format` and `ChartFormat.fill/line` over an element whose attribute reads
re-enter the same member on another object: with a generator, `map` or `islice` between the
levels, at every recursion limit, the outcome is python-pptx's (an answer, or `RecursionError`)
and the process exits normally. On 3.13 the depth reached at the default limit is python-pptx's."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tests.oracle.reentry import oracle_recursed

ROOT_DIR = str(Path(__file__).resolve().parent.parent)

SCRIPT = """
import importlib, itertools, sys
sys.setrecursionlimit({limit})
root = {root!r}
Marker = importlib.import_module(root + ".chart.marker").Marker
ChartFormat = importlib.import_module(root + ".dml.chtfmt").ChartFormat
cls = {{"size": Marker, "style": Marker, "format": Marker, "fill": ChartFormat, "line": ChartFormat}}[{member!r}]
member = {member!r}
via = {via!r}
reached = [0]


def step(inner):
    reached[0] += 1
    proxy = cls(inner)
    if via == "direct":
        return getattr(proxy, member)
    if via == "generator":
        return next(iter(getattr(p, member) for p in [proxy]))
    if via == "map":
        return next(iter(map(lambda p: getattr(p, member), [proxy])))
    return next(itertools.islice((getattr(p, member) for p in [proxy]), 1))


class Foreign:
    def __getattr__(self, name):
        inner = Foreign()
        if name.startswith("get_or_add"):
            return lambda: step(inner)
        return step(inner)


try:
    outcome = type(getattr(cls(Foreign()), member)).__name__
except BaseException as exc:
    outcome = type(exc).__name__
print(outcome)
print("depth", reached[0] if {limit} == 1000 else "-")
print("finished")
"""


def run(root, limit, member, via):
    return subprocess.run(
        [
            sys.executable,
            "-c",
            SCRIPT.format(root=root, limit=limit, member=member, via=via),
        ],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
        cwd=ROOT_DIR,
    )


CASES = ("size", "style", "format", "fill", "line")
CELLS = [
    pytest.param(member, limit, via, id=f"{member}-{limit}-{via}")
    for member in CASES
    for limit in (200, 1000, 10000, 100000)
    for via in ("direct", "generator", "map", "islice")
]


def _all_but(*cases):
    return tuple(c for c in CASES if c not in cases)


# Cells where python-pptx's interpreter overflows the C stack (SIGSEGV), under any
# intermediary: python-pptx run alone on every cell, macOS arm64, CPython 3.9 to 3.15.
# Any other failure of the oracle, and an overflow elsewhere, fails the comparison.
ORACLE_OVERFLOWS = {
    (3, 9): {100000: CASES},
    (3, 10): {10000: CASES, 100000: CASES},
    (3, 11): {10000: ("size", "style"), 100000: CASES},
    (3, 12): {100000: _all_but("size", "style")},
    (3, 13): {100000: _all_but("size", "style")},
}


@pytest.mark.parametrize(("member", "limit", "via"), CELLS)
def test_reentry_ends_like_upstream(member, limit, via):
    done = run("rusty_pptx", limit, member, via)
    ours = done.stdout.split("\n")
    assert done.returncode == 0, (limit, via, done.returncode, done.stderr[-300:])
    assert ours[-2] == "finished", ours
    oracle_run = run("pptx", limit, member, via)
    if not oracle_recursed(oracle_run, ORACLE_OVERFLOWS, member, limit):
        assert ours[0] == "RecursionError", ours
        return
    oracle = oracle_run.stdout.split("\n")
    assert ours[0] == oracle[0], (ours, oracle)
    if limit == 1000 and via == "direct" and sys.version_info[:2] == (3, 13):
        assert ours[1] == oracle[1], (ours, oracle)
