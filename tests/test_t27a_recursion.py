"""Series, points and the series collection over elements and subclasses that re-enter the same
member: with a generator, `map` or `islice` between the levels, at every recursion limit, the outcome
is python-pptx's (an answer, or `RecursionError`) and the process exits normally. From 3.12 the depth
reached is at most one level past python-pptx's, and on 3.13 it is python-pptx's at the low limits.
At the raised limits the C stack ends the native levels first: `t27a_depths.json` holds every depth
measured on macOS arm64, and one that moves from it fails there. Other platforms enforce a lower
bound when the oracle returns a measured depth. Each case runs in its own
subprocess on both libraries, and the incoming recursion limit is restored in a `finally`."""

from __future__ import annotations

import json
import platform
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.oracle.reentry import oracle_recursed

ROOT_DIR = str(Path(__file__).resolve().parent.parent)
DEPTHS = json.loads(Path(__file__).with_name("t27a_depths.json").read_text("utf-8"))
NATIVE_BASELINE = DEPTHS.get(f"{sys.version_info[0]}.{sys.version_info[1]}", {})
MACOS_ARM64 = sys.platform == "darwin" and platform.machine() == "arm64"
PINNED = NATIVE_BASELINE if MACOS_ARM64 else {}
CALIBRATED_ENV = MACOS_ARM64 and sys.version_info[:2] == (3, 9)
# The one cell of 3.13 at a low limit where the native levels go one further.
ONE_FURTHER = {("values", 200, "direct"), ("xy_values", 200, "direct")}

SCRIPT = """
import importlib, itertools, sys
incoming = sys.getrecursionlimit()
sys.setrecursionlimit({limit})
root = {root!r}
series = importlib.import_module(root + ".chart.series")
point = importlib.import_module(root + ".chart.point")
BarSeries, SeriesCollection = series.BarSeries, series.SeriesCollection
XySeries = series.XySeries
CategoryPoints, Point = point.CategoryPoints, point.Point
CASE = {case!r}
via = {via!r}
reached = [0]
BAR = "{{http://schemas.openxmlformats.org/drawingml/2006/chart}}barChart"


def via_call(fn):
    if via == "direct":
        return fn()
    if via == "generator":
        return next(iter(fn() for _ in [0]))
    if via == "map":
        return next(iter(map(lambda _: fn(), [0])))
    return next(itertools.islice((fn() for _ in [0]), 1))


def read(el):
    if CASE == "name":
        return BarSeries(el).name
    if CASE == "index":
        return BarSeries(el).index
    if CASE == "values":
        return BarSeries(el).values
    if CASE == "xy_values":
        return XySeries(el).values
    if CASE == "invert":
        return BarSeries(el).invert_if_negative
    if CASE == "getitem":
        return SeriesCollection(el)[0]
    if CASE == "len":
        return len(SeriesCollection(el))
    if CASE == "format":
        return Point(el, 0).format
    if CASE == "points_len":
        return len(CategoryPoints(el))
    raise AssertionError(CASE)


def step():
    reached[0] += 1
    return via_call(lambda: read(Foreign()))


class Box:
    def __init__(self, member, fn):
        self._m = member
        self._fn = fn

    def __getattr__(self, name):
        if name == self._m:
            return self._fn()
        raise AttributeError(name)


class Cache:
    @property
    def ptCount_val(self):
        return len(step())

    def pt_v(self, idx):
        return 1.0


class Ser:
    def getparent(self):
        return Box("tag", lambda: (step(), BAR)[1])


class Foreign:
    def xpath(self, expr):
        return [step()]

    @property
    def idx(self):
        return Box("val", step)

    @property
    def val(self):
        return Cache()

    yVal = val

    @property
    def invertIfNegative(self):
        return Box("val", step)

    @property
    def sers(self):
        if CASE == "len":
            return (step(),)
        return (Ser(),)

    @property
    def cat_ptCount_val(self):
        return step()

    def get_or_add_dPt_for_point(self, idx):
        return step()


def points_subclass():
    class P(CategoryPoints):
        def __len__(self):
            reached[0] += 1
            return 1 if via_call(lambda: self[0]) else 1

    return P(object())


def xy_subclass():
    class XS(XySeries):
        def iter_values(self):
            reached[0] += 1
            yield from via_call(lambda: self.values)

    return XS(object())


def element_subclass():
    class XS(XySeries):
        @property
        def _element(self):
            reached[0] += 1
            return via_call(lambda: self.values)

        @_element.setter
        def _element(self, value):
            pass

    return XS(object())


def boolean_value(setter):
    parsed = importlib.import_module(root + ".oxml").parse_xml
    ns = importlib.import_module(root + ".oxml.ns").nsdecls("c")
    ser = parsed("<c:lineChart %s><c:ser/></c:lineChart>" % ns)[0]

    class Value:
        calls = 0
        __hash__ = None

        def recurse(self):
            reached[0] += 1
            member = "invert_if_negative" if setter == "invert_bool" else "smooth"
            cls = BarSeries if setter == "invert_bool" else series.LineSeries
            via_call(lambda: setattr(cls(ser), member, Value()))

        def __eq__(self, other):
            self.calls += 1
            if setter == "smooth_eq" or self.calls > 1:
                self.recurse()
                return True
            return False

        def __bool__(self):
            self.recurse()
            return True

    cls = BarSeries if setter == "invert_bool" else series.LineSeries
    member = "invert_if_negative" if setter == "invert_bool" else "smooth"
    setattr(cls(ser), member, Value())
    return "set"


try:
    if CASE in ("invert_bool", "smooth_eq", "smooth_in"):
        outcome = boolean_value(CASE)
    elif CASE == "points_subclass":
        outcome = type(len(points_subclass())).__name__
    elif CASE == "xy_subclass":
        outcome = type(xy_subclass().values).__name__
    elif CASE == "xy_element":
        outcome = type(element_subclass().values).__name__
    else:
        outcome = type(read(Foreign())).__name__
except BaseException as exc:
    outcome = type(exc).__name__
finally:
    sys.setrecursionlimit(incoming)
print(outcome)
print("depth", reached[0])
print("finished")
"""

REENTRY = """
import importlib
series = importlib.import_module({root!r} + ".chart.series")
holder = []


class YVal:
    ptCount_val = 2

    def pt_v(self, idx):
        try:
            next(holder[0])
        except BaseException as exc:
            return type(exc).__name__ + ": " + str(exc)
        return "resumed"


class Element:
    yVal = YVal()


gen = series.XySeries(Element()).iter_values()
holder.append(gen)
print(next(gen))
print(next(gen))
print(list(gen))
print("finished")
"""


def run(script, **format):
    return subprocess.run(
        [sys.executable, "-c", script.format(**format)],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
        cwd=ROOT_DIR,
        # The 3.9 macOS pins were measured with this environment. Inheriting the
        # runner's environment changes where the main C stack runs out.
        env={} if CALIBRATED_ENV else None,
    )


CASES = (
    "name",
    "index",
    "values",
    "xy_values",
    "invert",
    "getitem",
    "len",
    "format",
    "points_len",
    "points_subclass",
    "xy_subclass",
    "xy_element",
    "invert_bool",
    "smooth_eq",
    "smooth_in",
)
CELLS = [
    pytest.param(case, limit, via, id=f"{case}-{limit}-{via}")
    for case in CASES
    for limit in (200, 1000, 10000, 100000)
    for via in ("direct", "generator", "map", "islice")
]


# Cells where python-pptx's interpreter overflows the C stack (SIGSEGV), under any
# intermediary: python-pptx run alone on every cell, macOS arm64, CPython 3.9 to 3.15.
# Any other failure of the oracle, and an overflow elsewhere, fails the comparison.
ORACLE_OVERFLOWS = {
    (3, 9): {10000: CASES, 100000: CASES},
    (3, 10): {10000: CASES, 100000: CASES},
    (3, 11): {100000: CASES},
    (3, 13): {100000: ("format",)},
}


@pytest.mark.parametrize(("case", "limit", "via"), CELLS)
def test_reentry_ends_like_upstream(case, limit, via):
    done = run(SCRIPT, root="rusty_pptx", limit=limit, case=case, via=via)
    ours = done.stdout.split("\n")
    assert done.returncode == 0, (limit, via, done.returncode, done.stderr[-300:])
    assert ours[-2] == "finished", ours
    oracle_run = run(SCRIPT, root="pptx", limit=limit, case=case, via=via)
    theirs = None
    if oracle_recursed(oracle_run, ORACLE_OVERFLOWS, case, limit):
        oracle = oracle_run.stdout.split("\n")
        assert ours[0] == oracle[0], (ours, oracle)
        theirs = int(oracle[1].split()[1])
    else:
        assert ours[0] == "RecursionError", ours
    compare_depth(case, limit, via, int(ours[1].split()[1]), theirs)


def compare_depth(case, limit, via, ours, theirs):
    """`theirs` is None where python-pptx's interpreter overflowed."""
    cell = (case, limit, via)
    if theirs is not None and sys.version_info >= (3, 12):
        assert ours <= theirs + 1, ("deeper than python-pptx", cell, ours, theirs)
        if limit <= 1000 and sys.version_info[:2] == (3, 13):
            assert ours == theirs + (cell in ONE_FURTHER), (cell, ours, theirs)
    if PINNED:
        was = PINNED[case][str(limit)][
            ("direct", "generator", "map", "islice").index(via)
        ]
        # The environment's size moves a depth the C stack ends by a level.
        assert abs(ours - was) <= max(2, was // 100), ("depth moved", cell, ours, was)
    elif theirs:
        index = ("direct", "generator", "map", "islice").index(via)
        reference = NATIVE_BASELINE.get(case, {}).get(str(limit))
        usual = theirs if reference is None else min(theirs, reference[index])
        # C stack sizes can differ across platforms. Require substantial progress from the
        # lower of the measured oracle depth and the port's recorded healthy depth.
        floor = max(1, usual // 2)
        assert ours >= floor, ("depth fell below portable floor", cell, ours, floor)


def test_a_generator_resumed_from_inside_itself_is_already_executing():
    ours = run(REENTRY, root="rusty_pptx")
    oracle = run(REENTRY, root="pptx")
    assert ours.returncode == 0, ours.stderr[-300:]
    assert oracle.returncode == 0, oracle.stderr[-300:]
    assert ours.stdout == oracle.stdout
    assert "generator already executing" in ours.stdout.split("\n")[0]


def test_macos_39_depth_probe_ignores_parent_environment(monkeypatch):
    monkeypatch.setenv("RUSTY_PPTX_REENTRY_TEST_PADDING", "x" * 4000)
    probe = run("import os; print('RUSTY_PPTX_REENTRY_TEST_PADDING' in os.environ)")
    assert probe.returncode == 0, probe.stderr
    isolated = (
        sys.version_info[:2] == (3, 9)
        and platform.system() == "Darwin"
        and platform.machine() == "arm64"
    )
    assert probe.stdout.strip() == ("False" if isolated else "True")


def test_unpinned_platform_rejects_an_early_recursion_error(monkeypatch):
    monkeypatch.setitem(globals(), "sys", SimpleNamespace(version_info=(3, 11)))
    monkeypatch.setitem(globals(), "PINNED", {})
    monkeypatch.setitem(globals(), "NATIVE_BASELINE", DEPTHS["3.11"])
    with pytest.raises(AssertionError, match="depth fell below"):
        compare_depth("getitem", 10000, "direct", 500, 1250)
    compare_depth("getitem", 10000, "direct", 900, 1250)


@pytest.mark.parametrize(
    ("ours", "theirs"),
    [(1500, 1250), (500, 1250)],
    ids=["deeper than upstream", "further below upstream"],
)
def test_a_depth_that_moved_at_a_raised_limit_fails(monkeypatch, ours, theirs):
    pinned = sys.platform == "darwin" and platform.machine() == "arm64"
    if ours < theirs and not pinned:
        pytest.skip("the native depths are pinned on macOS arm64")
    if ours > theirs and sys.version_info < (3, 12) and not pinned:
        pytest.skip(
            "a depth deeper than upstream's is checked from 3.12, or pinned on macOS"
        )
    runs = iter(
        subprocess.CompletedProcess(
            [], 0, f"RecursionError\ndepth {depth}\nfinished\n", ""
        )
        for depth in (ours, theirs)
    )
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: next(runs))
    with pytest.raises(AssertionError):
        test_reentry_ends_like_upstream("getitem", 10000, "direct")
