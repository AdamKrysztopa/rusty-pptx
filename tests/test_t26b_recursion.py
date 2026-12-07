"""Native entry points of the chart generation path re-entered through user code: a chart data
subclass whose `categories` calls `xml_bytes` again, a value whose `__format__` calls `add_chart`
again, each through a generator, `map` or `islice`, and a category hierarchy deep enough to
exhaust the stack. At every recursion limit the outcome is python-pptx's (an answer, or
`RecursionError`) and the process exits normally; where both recurse, the depth reached is of the
same order (the C stack the native levels use ends ours earlier at the large limits)."""

from __future__ import annotations

import platform
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.oracle.reentry import oracle_recursed

ROOT_DIR = str(Path(__file__).resolve().parent.parent)

PRELUDE = """
import importlib, itertools, sys
sys.setrecursionlimit({limit})
root = {root!r}
via = {via!r}
lib = importlib.import_module(root)
data = importlib.import_module(root + ".chart.data")
enum = importlib.import_module(root + ".enum.chart")
CT = enum.XL_CHART_TYPE.{ct}
depth = [0]
best = [0]


def again(fn):
    if via == "direct":
        return fn()
    if via == "generator":
        return next(iter(fn() for _ in [0]))
    if via == "map":
        return next(iter(map(lambda _: fn(), [0])))
    return next(itertools.islice((fn() for _ in [0]), 1))


def finish(run):
    try:
        run()
        print("value")
    except BaseException as exc:
        print(type(exc).__name__)
    print(best[0])
    print("finished")
"""


CATEGORIES = (
    PRELUDE
    + """
class Reentrant(data.CategoryChartData):
    @property
    def categories(self):
        depth[0] += 1
        best[0] = max(best[0], depth[0])
        try:
            again(lambda: self.xml_bytes(CT))
            return super().categories
        finally:
            depth[0] -= 1

    @categories.setter
    def categories(self, value):
        data.CategoryChartData.categories.fset(self, value)


cd = Reentrant()
cd.categories = ["a"]
cd.add_series("S", (1,))
finish(lambda: cd.xml_bytes(CT))
"""
)

FORMAT = (
    PRELUDE
    + """
prs = lib.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])


def make():
    cd = data.CategoryChartData()
    cd.categories = ["a"]
    cd.add_series("S", (Value(),))
    return cd


class Value:
    def __format__(self, spec):
        depth[0] += 1
        best[0] = max(best[0], depth[0])
        try:
            again(lambda: slide.shapes.add_chart(CT, 0, 0, 10, 10, make()))
            return "1"
        finally:
            depth[0] -= 1


finish(lambda: slide.shapes.add_chart(CT, 0, 0, 10, 10, make()))
"""
)

HIERARCHY = (
    PRELUDE
    + """
cd = data.CategoryChartData()
top = cd.add_category("x")
leaf = top
for _ in range({levels} - 1):
    leaf = leaf.add_sub_category("x")
cd.add_series("S", (1,))
finish(lambda: len(cd.xml_bytes(CT)))
"""
)


def run(script, root, limit, via, ct="COLUMN_CLUSTERED", levels=0):
    return subprocess.run(
        [
            sys.executable,
            "-c",
            script.format(root=root, limit=limit, via=via, ct=ct, levels=levels),
        ],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
        cwd=ROOT_DIR,
    )


class DepthDiffers(AssertionError):
    """Both end in `RecursionError`, at depths that are not of the same order."""


def _has_measured_legacy_depths():
    return (
        sys.version_info[:2] in ((3, 9), (3, 10), (3, 11))
        and sys.platform == "darwin"
        and platform.machine() == "arm64"
    )


def _div_297_depths(case, via):
    if via == "direct":
        return 76, 83
    if sys.version_info[:2] == (3, 11):
        return 70, 76
    return 66, 76 if case == "format" else 71


DEPTH_OWNED = pytest.mark.xfail(
    sys.version_info < (3, 12) and not _has_measured_legacy_depths(),
    reason="T13l: the per-form tables do not cover the chart writer's levels",
    raises=DepthDiffers,
    strict=True,
)
RECURSES = ("RecursionError",)
ANSWERS = ("RecursionError", "value")
CASES = ("COLUMN_CLUSTERED", "PIE", "XY_SCATTER", "format") + (
    "hierarchy-3000",
    "hierarchy-50000",
)


def _all_but(*cases):
    return tuple(c for c in CASES if c not in cases)


# Cells where python-pptx's interpreter overflows the C stack (SIGSEGV), under any
# intermediary: python-pptx run alone on every cell, macOS arm64, CPython 3.9 to 3.15.
# Any other failure of the oracle, and an overflow elsewhere, fails the comparison.
ORACLE_OVERFLOWS = {
    (3, 9): {10000: _all_but("hierarchy-3000"), 100000: _all_but("hierarchy-3000")},
    (3, 10): {10000: _all_but("hierarchy-3000"), 100000: _all_but("hierarchy-3000")},
    (3, 11): {10000: ("hierarchy-50000",), 100000: _all_but("hierarchy-3000")},
}


def agree(
    script,
    limit,
    via,
    ct="COLUMN_CLUSTERED",
    levels=0,
    depths=True,
    outcomes=RECURSES,
    without_oracle=RECURSES,
    case=None,
):
    done = run(script, "rusty_pptx", limit, via, ct, levels)
    ours = done.stdout.split()
    assert done.returncode == 0, (limit, via, done.returncode, done.stderr[-400:])
    assert ours[-1] == "finished"
    oracle_run = run(script, "pptx", limit, via, ct, levels)
    if not oracle_recursed(
        oracle_run, ORACLE_OVERFLOWS, case or ct, limit, outcomes=outcomes
    ):
        assert ours[0] in without_oracle, ours
        return
    oracle = oracle_run.stdout.split()
    assert ours[0] == oracle[0], (ours, oracle)
    if depths and limit <= 1000 and ours[0] == "RecursionError":
        mine, theirs = int(ours[1]), int(oracle[1])
        if limit == 1000 and _has_measured_legacy_depths():
            assert (theirs, mine) == _div_297_depths(case or ct, via), (
                case or ct,
                via,
                theirs,
                mine,
            )
        elif abs(mine - theirs) > max(2, theirs // 20):
            raise DepthDiffers((ours, oracle))


VIAS = ("direct", "generator", "map", "islice")
LIMITS = (200, pytest.param(1000, marks=DEPTH_OWNED), 10000, 100000)
FORMAT_CELLS = [
    pytest.param(limit, via, marks=DEPTH_OWNED if limit == 1000 else ())
    for limit in (200, 1000, 10000, 100000)
    for via in VIAS
]


@pytest.mark.parametrize("via", VIAS)
@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("ct", ("COLUMN_CLUSTERED", "PIE", "XY_SCATTER"))
def test_categories_calling_xml_bytes_ends_like_upstream(ct, limit, via):
    agree(CATEGORIES, limit, via, ct)


@pytest.mark.parametrize(("limit", "via"), FORMAT_CELLS)
def test_format_calling_add_chart_ends_like_upstream(limit, via):
    agree(FORMAT, limit, via, case="format")


def test_legacy_direct_pie_callback_depth():
    depths = []
    for root in ("pptx", "rusty_pptx"):
        done = run(CATEGORIES, root, 1000, "direct", "PIE")
        assert done.returncode == 0, (root, done.stderr)
        outcome, depth, finish = done.stdout.split()
        assert (outcome, finish) == ("RecursionError", "finished"), (root, done.stdout)
        depths.append(int(depth))
    assert all(depth > 0 for depth in depths), depths
    if _has_measured_legacy_depths():
        assert tuple(depths) == _div_297_depths("PIE", "direct")


def test_legacy_chart_depth_check_rejects_an_early_recursion_error(monkeypatch):
    module = sys.modules[__name__]
    monkeypatch.setattr(
        module, "sys", SimpleNamespace(version_info=(3, 9), platform="darwin")
    )
    monkeypatch.setattr(module, "platform", SimpleNamespace(machine=lambda: "arm64"))

    def too_early(_script, root, *_args):
        reached = 66 if root == "pptx" else 1
        return subprocess.CompletedProcess(
            [], 0, f"RecursionError\n{reached}\nfinished\n", ""
        )

    monkeypatch.setattr(module, "run", too_early)
    with pytest.raises(AssertionError) as failure:
        agree(CATEGORIES, 1000, "generator")
    assert type(failure.value) is AssertionError


@pytest.mark.parametrize(
    ("limit", "levels"),
    [
        (200, 3000),
        (1000, 3000),
        (10000, 3000),
        (100000, 3000),
        (10000, 50000),
        (100000, 50000),
    ],
)
def test_a_deep_hierarchy_ends_like_upstream(limit, levels):
    # Past 16384 levels the series columns leave the worksheet: the `ValueError` the walk ends in
    # when it does not run out of stack.
    answers = (*ANSWERS, "ValueError") if levels > 16384 else ANSWERS
    agree(
        HIERARCHY,
        limit,
        "direct",
        levels=levels,
        depths=False,
        outcomes=answers,
        without_oracle=answers,
        case=f"hierarchy-{levels}",
    )
