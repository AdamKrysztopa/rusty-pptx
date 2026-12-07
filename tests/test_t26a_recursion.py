"""Native entry points of the chart read path re-entered through user code: a `GraphicFrame`
whose `part` reads `chart_part` again, a `Chart` whose `__init__` reads `part.chart`, each with a
generator, `map` or `islice` between the levels. At every recursion limit the outcome is
python-pptx's (an answer, or `RecursionError`) and the process exits normally."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tests.oracle.reentry import oracle_recursed

FRAME = """
import importlib, sys
sys.setrecursionlimit({limit})
root = {root!r}
lib = importlib.import_module(root)
prs = lib.Presentation("features/steps/test_files/cht-charts.pptx")
frame = next(s for sl in prs.slides for s in sl.shapes if type(s).__name__ == "GraphicFrame" and s.has_chart)
cls = type(frame)
via = {via!r}
depth = [0]

def step(frame):
    depth[0] += 1
    if via == "direct":
        return frame.chart_part
    if via == "generator":
        return next(iter(f.chart_part for f in [frame]))
    if via == "map":
        return next(iter(map(lambda f: f.chart_part, [frame])))
    import itertools
    return next(itertools.islice((f.chart_part for f in [frame]), 1))

class Reentrant(cls):
    @property
    def part(self):
        return step(self).package

sub = Reentrant(frame._element, frame._parent)
try:
    sub.chart_part
    print("value")
except BaseException as exc:
    print(type(exc).__name__)
print("finished")
"""

CHART = """
import importlib, sys, itertools
sys.setrecursionlimit({limit})
root = {root!r}
lib = importlib.import_module(root)
module = importlib.import_module(root + ".parts.chart")
real = module.Chart
via = {via!r}

class Reading(real):
    def __init__(self, chartSpace, chart_part):
        super().__init__(chartSpace, chart_part)
        if via == "direct":
            chart_part.chart
        elif via == "generator":
            next(iter(p.chart for p in [chart_part]))
        elif via == "map":
            next(iter(map(lambda p: p.chart, [chart_part])))
        else:
            next(itertools.islice((p.chart for p in [chart_part]), 1))

module.Chart = Reading
prs = lib.Presentation("features/steps/test_files/cht-charts.pptx")
frame = next(s for sl in prs.slides for s in sl.shapes if type(s).__name__ == "GraphicFrame" and s.has_chart)
try:
    frame.chart_part.chart
    print("value")
except BaseException as exc:
    print(type(exc).__name__)
print("finished")
"""


def run(script, root, limit, via):
    return subprocess.run(
        [sys.executable, "-c", script.format(root=root, limit=limit, via=via)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
        cwd=ROOT_DIR,
    )


ROOT_DIR = str(Path(__file__).resolve().parent.parent)


def cell(script, limit, via, name):
    return pytest.param(script, limit, via, id=f"{name}-{limit}-{via}")


CELLS = [
    cell(script, limit, via, name)
    for name, script in (("frame_part", FRAME), ("chart_init", CHART))
    for limit in (200, 1000, 10000, 100000)
    for via in ("direct", "generator", "map", "islice")
]


SCRIPTS = {"frame_part": FRAME, "chart_init": CHART}
CASES = tuple(SCRIPTS)

# Cells where python-pptx's interpreter overflows the C stack (SIGSEGV), under any
# intermediary: python-pptx run alone on every cell, macOS arm64, CPython 3.9 to 3.15.
# Any other failure of the oracle, and an overflow elsewhere, fails the comparison.
ORACLE_OVERFLOWS = {
    (3, 9): {10000: CASES, 100000: CASES},
    (3, 10): {10000: CASES, 100000: CASES},
    (3, 11): {10000: ("frame_part",), 100000: CASES},
    (3, 13): {100000: CASES},
    (3, 14): {100000: ("frame_part",)},
    (3, 15): {100000: ("frame_part",)},
}


@pytest.mark.parametrize(("script", "limit", "via"), CELLS)
def test_reentry_ends_like_upstream(script, limit, via):
    done = run(script, "rusty_pptx", limit, via)
    ours = done.stdout.split()
    assert done.returncode == 0, (limit, via, done.returncode, done.stderr[-300:])
    assert ours[-1] == "finished"
    case = next(name for name, text in SCRIPTS.items() if text is script)
    oracle_run = run(script, "pptx", limit, via)
    if not oracle_recursed(oracle_run, ORACLE_OVERFLOWS, case, limit):
        assert ours[0] == "RecursionError", ours
        return
    assert ours == oracle_run.stdout.split()
