"""The recursion `Categories.flattened_labels` replaces, and the members of `Chart`, the plots and
the categories over objects that re-enter them: at every recursion limit the outcome is
python-pptx's (an answer, or `RecursionError`) and the process exits normally. At the default
limit the first failing level count and stack depth are python-pptx's, in the same harness."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tests.oracle.reentry import oracle_recursed

ROOT_DIR = str(Path(__file__).resolve().parent.parent)

PRELUDE = """
import importlib, itertools, sys
root = {root!r}
mod = lambda name: importlib.import_module(root + "." + name)
Categories = mod("chart.category").Categories
parse = mod("oxml").parse_xml
nsdecls = mod("oxml.ns").nsdecls


def x_chart(levels, leaves=2, multi=True):
    pt = lambda i, text: f'<c:pt idx="{{i}}"><c:v>{{text}}</c:v></c:pt>'
    first = "".join(pt(i, f"leaf{{i}}") for i in range(leaves))
    if multi:
        body = [first] + [pt(0, f"L{{i}}") for i in range(1, levels)]
        cache = "".join(f"<c:lvl>{{level}}</c:lvl>" for level in body)
        cat = (
            f'<c:multiLvlStrRef><c:multiLvlStrCache><c:ptCount val="{{leaves}}"/>'
            f"{{cache}}</c:multiLvlStrCache></c:multiLvlStrRef>"
        )
    else:
        cat = (
            f'<c:strRef><c:strCache><c:ptCount val="{{leaves}}"/>{{first}}'
            "</c:strCache></c:strRef>"
        )
    return parse(
        f'<c:barChart {{nsdecls("c")}}><c:ser><c:idx val="0"/><c:order val="0"/>'
        f"<c:cat>{{cat}}</c:cat></c:ser></c:barChart>"
    )


class Forced(Categories):
    pass


def at_depth(extra, call):
    if extra == 0:
        return call()
    return at_depth(extra - 1, call)


def outcome(call):
    try:
        call()
        return "answered"
    except RecursionError:
        return "RecursionError"
"""

# The first level count, or the first stack depth, at which a flattened walk raises.
BOUNDARY = (
    PRELUDE
    + """
cls = {{"walk": Categories, "statements": Forced}}[{path!r}]


def fails_levels(count):
    cats = cls(x_chart(count))
    return outcome(lambda: cats.flattened_labels) != "answered"


def fails_depth(extra):
    cats = cls(x_chart({levels}, multi={multi}))
    return outcome(lambda: at_depth(extra, lambda: cats.flattened_labels)) != "answered"


fails = fails_levels if {what!r} == "levels" else fails_depth
low, high = 1, 1200
assert not fails(low) and fails(high)
while high - low > 1:
    middle = (low + high) // 2
    if fails(middle):
        high = middle
    else:
        low = middle
print(high)
print("finished")
"""
)

DEEP = (
    PRELUDE
    + """
sys.setrecursionlimit({limit})
cls = {{"walk": Categories, "statements": Forced}}[{path!r}]
cats = cls(x_chart({levels}))
if {via!r} == "direct":
    call = lambda: cats.flattened_labels
elif {via!r} == "generator":
    call = lambda: next(c.flattened_labels for c in [cats])
elif {via!r} == "map":
    call = lambda: next(iter(map(lambda c: c.flattened_labels, [cats])))
else:
    call = lambda: next(itertools.islice((c.flattened_labels for c in [cats]), 1))
print(outcome(call))
print("finished")
"""
)

REENTRY = (
    PRELUDE
    + """
sys.setrecursionlimit({limit})
chart_mod, plot_mod = mod("chart.chart"), mod("chart.plot")
Chart, BarPlot, BubblePlot = chart_mod.Chart, plot_mod.BarPlot, plot_mod.BubblePlot
member, via = {member!r}, {via!r}
reached = [0]


def through(thunk):
    reached[0] += 1
    if via == "direct":
        return thunk()
    if via == "generator":
        return next(iter(thunk() for _ in [0]))
    if via == "map":
        return next(iter(map(lambda _: thunk(), [0])))
    return next(itertools.islice((thunk() for _ in [0]), 1))


class Foreign:
    def __getattr__(self, name):
        if name.startswith(("get_or_add", "_add", "_remove")):
            return lambda **_: step()
        return step()


def over_foreign(build, use):
    def step():
        return through(lambda: use(build(Foreign())))

    return step


def reader(name):
    return lambda proxy: getattr(proxy, name)


def writer(name, value):
    return lambda proxy: setattr(proxy, name, value)


bar = lambda el: BarPlot(el, None)
bubble = lambda el: BubblePlot(el, None)
chart = lambda el: Chart(el, None)
cats = lambda el: Categories(el)

CASES = {{
    "gap_width": (bar, reader("gap_width")),
    "gap_width=": (bar, writer("gap_width", 5)),
    "overlap": (bar, reader("overlap")),
    "overlap=": (bar, writer("overlap", 5)),
    "bubble_scale=": (bubble, writer("bubble_scale", 5)),
    "vary_by_categories": (bar, reader("vary_by_categories")),
    "vary_by_categories=": (bar, writer("vary_by_categories", True)),
    "has_data_labels": (bar, reader("has_data_labels")),
    "has_data_labels=": (bar, writer("has_data_labels", True)),
    "data_labels": (bar, reader("data_labels")),
    "chart_style": (chart, reader("chart_style")),
    "chart_style=": (chart, writer("chart_style", 5)),
    "font": (chart, reader("font")),
    "plots": (chart, reader("plots")),
    "series": (chart, reader("series")),
    "depth": (cats, reader("depth")),
    "len": (cats, len),
    "item": (cats, lambda c: c[0]),
    "iter": (cats, lambda c: next(iter(c))),
    "levels": (cats, reader("levels")),
    "flattened_labels": (cats, reader("flattened_labels")),
    "level_len": (lambda el: mod("chart.category").CategoryLevel(el), len),
    "plots_len": (lambda el: chart_mod._Plots(el, None), len),
    "plots_item": (lambda el: chart_mod._Plots(el, None), lambda p: p[0]),
    "area_type": (
        lambda el: type("P", (), {{"_element": el}})(),
        plot_mod.PlotTypeInspector._differentiate_area_chart_type,
    ),
}}

if member == "chart_type":

    class Looping(Chart):
        @property
        def plots(self):
            return through(lambda: [self.chart_type])

    looping = Looping(None, None)
    step = lambda: looping.chart_type
elif member == "inspector":

    class Inspector(plot_mod.PlotTypeInspector):
        @classmethod
        def _differentiate_bar_chart_type(cls, plot):
            return through(lambda: cls.chart_type(plot))

    plot = BarPlot(None, None)
    step = lambda: Inspector.chart_type(plot)
elif member == "compared":
    el = x_chart(1)
    plot = BarPlot(el, None)

    class Again(int):
        def __lt__(self, other):
            through(lambda: setattr(plot, "gap_width", Again(7)))
            return False

    step = lambda: setattr(plot, "gap_width", Again(7))
else:
    build, use = CASES[member]
    step = over_foreign(build, use)

try:
    step()
    print("answered")
except BaseException as exc:
    print(type(exc).__name__)
print(reached[0] if {limit} == 1000 else "-")
print("finished")
"""
)

MEMBERS = (
    "gap_width",
    "gap_width=",
    "overlap",
    "overlap=",
    "bubble_scale=",
    "vary_by_categories",
    "vary_by_categories=",
    "has_data_labels",
    "has_data_labels=",
    "data_labels",
    "chart_style",
    "chart_style=",
    "font",
    "plots",
    "series",
    "depth",
    "len",
    "item",
    "iter",
    "levels",
    "flattened_labels",
    "level_len",
    "plots_len",
    "plots_item",
    "area_type",
    "chart_type",
    "inspector",
    "compared",
)
LIMITS = (200, 1000, 10000, 100000)
VIAS = ("direct", "generator", "map", "islice")


def run(script, **values):
    return subprocess.run(
        [sys.executable, "-c", script.format(**values)],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
        cwd=ROOT_DIR,
    )


def finished(root, script, **values):
    done = run(script, root=root, **values)
    lines = done.stdout.split("\n")
    assert done.returncode == 0 and lines[-2:] == ["finished", ""], (
        root,
        done.returncode,
        done.stderr[-600:],
    )
    return lines


def boundary(root, path, what, levels=1, multi=True):
    lines = finished(root, BOUNDARY, path=path, what=what, levels=levels, multi=multi)
    return int(lines[0])


@pytest.mark.parametrize("path", ["walk", "statements"])
def test_first_failing_level_count(path):
    ours = boundary("rusty_pptx", path, "levels")
    theirs = boundary("pptx", path, "levels")
    assert ours == theirs


@pytest.mark.parametrize(
    ("levels", "multi"),
    [(1, False), (1, True), (2, True), (40, True)],
    ids=["flat", "one-level", "two-levels", "forty-levels"],
)
@pytest.mark.parametrize("path", ["walk", "statements"])
def test_first_failing_stack_depth(path, levels, multi):
    ours = boundary("rusty_pptx", path, "depth", levels, multi)
    theirs = boundary("pptx", path, "depth", levels, multi)
    assert ours == theirs


# The largest cases keep under the memory ceiling: upstream holds a slice of the remaining levels
# and a tuple of the passed ones in every frame, so its memory grows with the square of the count.
DEEP_CELLS = [
    pytest.param(limit, levels, via, id=f"{limit}-{levels}-{via}")
    for limit, levels in (
        (200, 100),
        (200, 600),
        (1000, 600),
        (1000, 3000),
        (10000, 3000),
        (10000, 5000),
        (100000, 5000),
    )
    for via in VIAS
]


@pytest.mark.parametrize("path", ["walk", "statements"])
@pytest.mark.parametrize(("limit", "levels", "via"), DEEP_CELLS)
def test_deep_levels_end_like_upstream(path, limit, levels, via):
    values = {"limit": limit, "levels": levels, "via": via, "path": path}
    ours = finished("rusty_pptx", DEEP, **values)
    oracle_run = run(DEEP, root="pptx", **values)
    # python-pptx overflowed in none of these cells.
    oracle_recursed(
        oracle_run, {}, path, limit, outcomes=("RecursionError", "answered")
    )
    oracle = oracle_run.stdout.split("\n")
    assert ours[0] == oracle[0], (ours, oracle)


CASES = MEMBERS


def _all_but(*cases):
    return tuple(c for c in CASES if c not in cases)


# Cells where python-pptx's interpreter overflows the C stack (SIGSEGV), under any
# intermediary: python-pptx run alone on every cell, macOS arm64, CPython 3.9 to 3.15.
# Any other failure of the oracle, and an overflow elsewhere, fails the comparison.
ASSIGNED_OR_FONT = (
    "gap_width=",
    "overlap=",
    "bubble_scale=",
    "vary_by_categories=",
    "chart_style=",
    "font",
)
ORACLE_OVERFLOWS = {
    (3, 9): {10000: _all_but("iter"), 100000: CASES},
    (3, 10): {10000: CASES, 100000: CASES},
    (3, 11): {100000: CASES},
    (3, 12): {100000: ASSIGNED_OR_FONT},
    (3, 13): {100000: ASSIGNED_OR_FONT},
}


@pytest.mark.parametrize("via", VIAS)
@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("member", MEMBERS)
def test_reentry_ends_like_upstream(member, limit, via):
    ours = finished("rusty_pptx", REENTRY, member=member, limit=limit, via=via)
    oracle_run = run(REENTRY, root="pptx", member=member, limit=limit, via=via)
    if not oracle_recursed(oracle_run, ORACLE_OVERFLOWS, member, limit):
        assert ours[0] == "RecursionError", ours
        return
    oracle = oracle_run.stdout.split("\n")
    assert ours[0] == oracle[0], (ours, oracle)


@pytest.mark.parametrize("member", MEMBERS)
def test_first_failing_depth_of_a_direct_reentry(member):
    ours = finished("rusty_pptx", REENTRY, member=member, limit=1000, via="direct")
    oracle = finished("pptx", REENTRY, member=member, limit=1000, via="direct")
    if member == "compared" and sys.version_info[:2] == (3, 11):
        # CPython 3.11 counts a builtin call only until its instruction specializes, so upstream's
        # lap costs more in the first laps than in the later ones: measured 111 laps against 109.
        assert ours[0] == oracle[0] and 0 <= int(ours[1]) - int(oracle[1]) <= 2, (
            ours,
            oracle,
        )
        return
    assert ours[:2] == oracle[:2]
