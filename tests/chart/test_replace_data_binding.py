"""`Chart`'s title, legend, axis and `replace_data` members, `ChartTitle` and the series
rewriters as objects, and re-entered through the user code each member reaches. Every case runs in its own subprocess on python-pptx and on
rusty_pptx: with a generator, `map`, `islice` or a subclass between the levels, at every recursion
limit, the outcome is python-pptx's (an answer, or `RecursionError`) and the process exits
normally. On 3.13 the levels reached at limits 1000 and 3000 are python-pptx's, give or take the
last one."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from oracle.reentry import oracle_recursed

ROOT = Path(__file__).resolve().parents[2]

PREAMBLE = """
import importlib
root = {root!r}
mod = importlib.import_module(root + ".chart.chart")
xw = importlib.import_module(root + ".chart.xmlwriter")
parse = importlib.import_module(root + ".oxml").parse_xml
ns = importlib.import_module(root + ".oxml.ns").nsdecls("c", "a")
Chart, ChartTitle = mod.Chart, mod.ChartTitle


def element(text):
    return parse(text.replace("NS", ns))


SPACE = (
    "<c:chartSpace NS><c:chart><c:plotArea><c:catAx/><c:valAx/></c:plotArea>"
    "<c:legend/></c:chart></c:chartSpace>"
)
TITLE = "<c:title NS><c:tx><c:strRef/></c:tx></c:title>"
"""

OBJECTS = (
    PREAMBLE
    + """
import gc, json, weakref

gc.disable()


def error(fn):
    try:
        fn()
    except Exception as exc:
        return type(exc).__name__
    return None


def proxies():
    space = element(SPACE)
    chart = Chart(space, None)
    out = {{}}
    for name in ("category_axis", "value_axis", "chart_title", "legend"):
        first, second = getattr(chart, name), getattr(chart, name)
        out[name] = [
            type(first).__name__,
            first is second,
            first == second,
            first._element is second._element,
            error(lambda: setattr(chart, name, first)),
            error(lambda: hash(first)),
        ]
    return out


def cached_format():
    title = ChartTitle(element(TITLE))
    shape = title.format
    return [
        type(shape).__name__,
        title.format is shape,
        "format" in vars(title),
        error(lambda: setattr(title, "format", shape)),
        error(lambda: delattr(title, "format")),
        title.format is shape,
        ChartTitle(title._element).format is shape,
        title.text_frame is title.text_frame,
        title == ChartTitle(title._element),
        weakref.ref(title)() is title,
    ]


def axis_classes():
    chart = Chart(element(SPACE), None)
    out = []
    for name, member in (
        ("CategoryAxis", "category_axis"),
        ("ValueAxis", "value_axis"),
        ("Legend", "legend"),
        ("ChartTitle", "chart_title"),
    ):
        saved = getattr(mod, name)
        setattr(mod, name, lambda el, name=name: [name, el.tag.split("}}")[1]])
        try:
            out.append(getattr(chart, member))
        finally:
            setattr(mod, name, saved)
    return out


def cycles():
    def format_cycle():
        title = ChartTitle(element(TITLE))
        title.format.back = title
        return weakref.ref(title)

    def frame_cycle():
        title = ChartTitle(element(TITLE))
        title.frame = title.text_frame
        return weakref.ref(title)

    def stored_cycle():
        class Holder:
            pass

        holder = Holder()
        title = ChartTitle(holder)
        holder.back = title
        return weakref.ref(title)

    def rewriter_cycle():
        class Data:
            pass

        data = Data()
        data.back = xw._CategorySeriesXmlRewriter(data)
        return weakref.ref(data.back)

    def chart_cycle():
        chart = Chart(element(SPACE), None)
        chart.kept = [chart.category_axis, chart.legend, chart.chart_title, chart]
        return weakref.ref(chart)

    refs = {{
        "title through its format": format_cycle(),
        "title through its text frame": frame_cycle(),
        "title through its element": stored_cycle(),
        "chart through its proxies": chart_cycle(),
        "rewriter through its data": rewriter_cycle(),
    }}
    gc.collect()
    return {{key: ref() is None for key, ref in refs.items()}}


print(json.dumps({{
    "proxies": proxies(),
    "format": cached_format(),
    "classes": axis_classes(),
    "cycles": cycles(),
}}))
"""
)


def child(script, **format):
    return subprocess.run(
        [sys.executable, "-c", script.format(**format)],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
        cwd=str(ROOT),
    )


@pytest.fixture(scope="module")
def facts():
    out = {}
    for lib in ("pptx", "rusty_pptx"):
        done = child(OBJECTS, root=lib)
        assert done.returncode == 0, (lib, done.returncode, done.stderr[-800:])
        out[lib] = json.loads(done.stdout.splitlines()[-1])
    return out


def test_chart_access_returns_fresh_proxies_over_one_element(facts):
    assert facts["rusty_pptx"]["proxies"] == facts["pptx"]["proxies"]


def test_chart_title_format_is_cached(facts):
    assert facts["rusty_pptx"]["format"] == facts["pptx"]["format"]


def test_axis_classes_resolved_on_chart_module(facts):
    assert facts["pptx"]["classes"][0] == ["CategoryAxis", "catAx"]
    assert facts["rusty_pptx"]["classes"] == facts["pptx"]["classes"]


@pytest.mark.parametrize(
    "name",
    [
        "deepcopy",
        "XL_CHART_TYPE",
        "_BubbleSeriesXmlRewriter",
        "_XySeriesXmlRewriter",
        "_CategorySeriesXmlRewriter",
        "_BaseSeriesXmlRewriter",
    ],
)
@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_missing_rewriter_global_raises_name_error(monkeypatch, library, name):
    from importlib import import_module
    from types import SimpleNamespace

    writer = import_module(f"{library}.chart.xmlwriter")
    base = writer._BaseSeriesXmlRewriter(None)
    monkeypatch.delattr(writer, name)
    with pytest.raises(NameError) as error:
        if name == "deepcopy":
            base._add_cloned_sers(SimpleNamespace(last_ser=1), 1)
        elif name == "_BaseSeriesXmlRewriter":
            type(base)(None)
        else:
            writer.SeriesXmlRewriterFactory(None, None)
    assert str(error.value) == f"name '{name}' is not defined"
    if sys.version_info >= (3, 10):
        assert error.value.name == name


def test_every_cycle_is_collected_like_upstream(facts):
    assert all(facts["pptx"]["cycles"].values()), facts["pptx"]["cycles"]
    assert facts["rusty_pptx"]["cycles"] == facts["pptx"]["cycles"]


SCRIPT = (
    """
import itertools, sys
incoming = sys.getrecursionlimit()
sys.setrecursionlimit({limit})
"""
    + PREAMBLE
    + """
CASE = {case!r}
via = {via!r}
reached = [0]


def via_call(fn):
    if via == "direct":
        return fn()
    if via == "generator":
        return next(iter(fn() for _ in [0]))
    if via == "map":
        return next(iter(map(lambda _: fn(), [0])))
    if via == "islice":
        return next(itertools.islice((fn() for _ in [0]), 1))

    class Through:
        def __call__(self):
            return fn()

    class Sub(Through):
        def __call__(self):
            return super().__call__()

    return Sub()()


def step(*args):
    reached[0] += 1
    return via_call(ACT)


class Foreign:
    @property
    def catAx_lst(self):
        return step()

    @property
    def valAx_lst(self):
        return step()

    @property
    def chart(self):
        return step()

    @property
    def tx_rich(self):
        return step()

    def get_or_add_title(self):
        return step()

    def get_or_add_tx_rich(self):
        return step()

    def _remove_tx(self):
        return step()


class Truthy:
    def __bool__(self):
        step()
        return True


class Listed(list):
    def __bool__(self):
        step()
        return True


class Sized(list):
    def __bool__(self):
        return True

    def __len__(self):
        step()
        return 1


class Lists:
    def __init__(self, answer):
        self.catAx_lst = self.valAx_lst = answer


class OwnSpace(Chart):
    @property
    def _chartSpace(self):
        return step()

    @_chartSpace.setter
    def _chartSpace(self, value):
        pass


class OwnTitle(ChartTitle):
    @property
    def _title(self):
        return step()

    @_title.setter
    def _title(self, value):
        pass


class SetSpace(Chart):
    @property
    def _chartSpace(self):
        return None

    @_chartSpace.setter
    def _chartSpace(self, value):
        step()


class SetTitle(ChartTitle):
    @property
    def _title(self):
        return None

    @_title.setter
    def _title(self, value):
        step()


space = element(SPACE)
title = element(TITLE)
inner = space.xpath("c:chart")[0]
tx = title.xpath("c:tx")[0]
if CASE == "own_title":
    inner.get_or_add_title = step
if CASE == "own_remove":
    inner._remove_title = step
if CASE == "own_deleted":

    class Deleted:
        def __setattr__(self, name, value):
            step()

    inner.get_or_add_autoTitleDeleted = Deleted
if CASE == "own_rich":
    tx.get_or_add_rich = step
if CASE == "own_strref":
    tx._remove_strRef = step
if CASE == "class_axis":
    mod.CategoryAxis = step
if CASE == "class_format":
    mod.ChartFormat = step
if CASE == "class_legend":
    mod.Legend = step


class Stepping:
    def __init__(self, *args):
        step()


# `super(<module global>, self).__init__` reaches `Stepping` once the global names the class
# before it in the method resolution order.
if CASE == "super_chart":
    derived = type("Derived", (Chart, Stepping), {{}})
    mod.Chart = Chart.__mro__[2]
if CASE == "super_title":
    derived = type("Derived", (ChartTitle, Stepping), {{}})
    mod.ChartTitle = ChartTitle.__mro__[1]
if CASE == "super_plots":
    Plots = mod._Plots
    derived = type("Derived", (Plots, Stepping), {{}})
    mod._Plots = Plots.__mro__[-2]

ACTS = {{
    "title_bool": lambda: setattr(Chart(space, None), "has_title", Truthy()),
    "legend_bool": lambda: setattr(Chart(space, None), "has_legend", Truthy()),
    "frame_bool": lambda: setattr(ChartTitle(title), "has_text_frame", Truthy()),
    "category": lambda: Chart(Foreign(), None).category_axis,
    "value": lambda: Chart(Foreign(), None).value_axis,
    "chart_title": lambda: Chart(Foreign(), None).chart_title,
    "has_title": lambda: Chart(Foreign(), None).has_title,
    "set_title": lambda: setattr(Chart(Foreign(), None), "has_title", True),
    "has_legend": lambda: Chart(Foreign(), None).has_legend,
    "set_legend": lambda: setattr(Chart(Foreign(), None), "has_legend", True),
    "legend": lambda: Chart(Foreign(), None).legend,
    "has_frame": lambda: ChartTitle(Foreign()).has_text_frame,
    "frame_off": lambda: setattr(ChartTitle(Foreign()), "has_text_frame", False),
    "text_frame": lambda: ChartTitle(Foreign()).text_frame,
    "list_truth": lambda: Chart(Lists(Listed()), None).category_axis,
    "list_len": lambda: Chart(Lists(Sized()), None).value_axis,
    "own_space": lambda: OwnSpace(None, None).category_axis,
    "own_title_read": lambda: OwnTitle(None).format,
    "own_title": lambda: Chart(space, None).chart_title,
    "own_remove": lambda: setattr(Chart(space, None), "has_title", False),
    "own_deleted": lambda: setattr(Chart(space, None), "has_title", False),
    "own_rich": lambda: ChartTitle(title).text_frame,
    "own_strref": lambda: setattr(ChartTitle(title), "has_text_frame", True),
    "class_axis": lambda: Chart(space, None).category_axis,
    "class_format": lambda: ChartTitle(title).format,
    "class_legend": lambda: Chart(space, None).legend,
    "super_chart": lambda: derived(space, None),
    "super_title": lambda: derived(title),
    "super_plots": lambda: derived(space, None),
    "set_space": lambda: SetSpace(space, None),
    "set_title_attribute": lambda: SetTitle(title),
}}
ACT = ACTS[CASE]

try:
    ACT()
    outcome = "answer"
except BaseException as exc:
    outcome = type(exc).__name__
finally:
    sys.setrecursionlimit(incoming)
print(outcome)
print("depth", reached[0])
print("finished")
"""
)

CASES = (
    "title_bool",
    "legend_bool",
    "frame_bool",
    "category",
    "value",
    "chart_title",
    "has_title",
    "set_title",
    "has_legend",
    "set_legend",
    "legend",
    "has_frame",
    "frame_off",
    "text_frame",
    "list_truth",
    "list_len",
    "own_space",
    "own_title_read",
    "own_title",
    "own_remove",
    "own_deleted",
    "own_rich",
    "own_strref",
    "class_axis",
    "class_format",
    "class_legend",
    "super_chart",
    "super_title",
    "super_plots",
    "set_space",
    "set_title_attribute",
)
CELLS = [
    pytest.param(case, limit, via, id=f"{case}-{limit}-{via}")
    for case in CASES
    for limit in (200, 1000, 10000, 100000)
    for via in ("direct", "generator", "map", "islice", "subclass")
] + [pytest.param(case, 3000, "direct", id=f"{case}-3000-direct") for case in CASES]


def _all_but(*cases):
    return tuple(c for c in CASES if c not in cases)


# Cells where python-pptx's interpreter overflows the C stack (SIGSEGV), under any
# intermediary: python-pptx run alone on every cell, macOS arm64, CPython 3.9 to 3.15.
# Any other failure of the oracle, and an overflow elsewhere, fails the comparison.
ORACLE_OVERFLOWS = {
    (3, 9): {
        10000: _all_but(
            "title_bool",
            "legend_bool",
            "frame_bool",
            "super_chart",
            "super_title",
            "super_plots",
        ),
        100000: CASES,
    },
    (3, 10): {10000: CASES, 100000: CASES},
    (3, 11): {100000: CASES},
    (3, 12): {
        100000: (
            "set_title",
            "set_legend",
            "frame_off",
            "own_remove",
            "own_strref",
        )
    },
    (3, 13): {
        100000: (
            "set_title",
            "set_legend",
            "frame_off",
            "own_title_read",
            "own_remove",
            "own_strref",
            "class_axis",
            "class_format",
        )
    },
}


@pytest.mark.parametrize(("case", "limit", "via"), CELLS)
def test_reentry_ends_like_upstream(case, limit, via):
    done = child(SCRIPT, root="rusty_pptx", limit=limit, case=case, via=via)
    ours = done.stdout.split("\n")
    assert done.returncode == 0, (limit, via, done.returncode, done.stderr[-300:])
    assert ours[-2] == "finished", ours
    oracle_run = child(SCRIPT, root="pptx", limit=limit, case=case, via=via)
    if not oracle_recursed(oracle_run, ORACLE_OVERFLOWS, case, limit):
        assert ours[0] == "RecursionError", ours
        return
    oracle = oracle_run.stdout.split("\n")
    assert ours[0] == oracle[0], (ours, oracle)
    if limit in (1000, 3000) and via == "direct" and sys.version_info[:2] == (3, 13):
        # A frame missing from a level would show as tens of levels. The one level allowed is the
        # last: upstream can run out inside the element calls it makes there, which are native here.
        ahead = int(ours[1].split()[1]) - int(oracle[1].split()[1])
        assert ahead in (0, 1), (ours, oracle)


NATIVE_RECURSED = "RecursionError\ndepth 1\nfinished\n"


@pytest.mark.parametrize(
    ("returncode", "stdout"),
    [
        (1, ""),
        (-6, ""),
        (-11, ""),
        (0, "answer\ndepth 1\nfinished\n"),
        (0, "RecursionError\n"),
    ],
    ids=["import error", "abort", "unnamed overflow", "no recursion", "cut short"],
)
def test_a_failed_oracle_run_fails_the_comparison(monkeypatch, returncode, stdout):
    runs = iter(
        [
            subprocess.CompletedProcess([], 0, NATIVE_RECURSED, ""),
            subprocess.CompletedProcess([], returncode, stdout, "ImportError: oracle"),
        ]
    )
    monkeypatch.setitem(globals(), "child", lambda *args, **kwargs: next(runs))
    with pytest.raises(AssertionError):
        test_reentry_ends_like_upstream(CASES[0], 200, "direct")


def test_a_named_overflow_cell_accepts_only_the_overflow(monkeypatch):
    overflow = subprocess.CompletedProcess([], -signal.SIGSEGV, "", "")
    failure = subprocess.CompletedProcess([], 1, "", "ImportError: oracle")
    native = subprocess.CompletedProcess([], 0, NATIVE_RECURSED, "")
    runs = iter([native, overflow, native, failure])
    monkeypatch.setitem(globals(), "child", lambda *args, **kwargs: next(runs))
    monkeypatch.setitem(
        globals(), "ORACLE_OVERFLOWS", {sys.version_info[:2]: {200: (CASES[0],)}}
    )
    test_reentry_ends_like_upstream(CASES[0], 200, "direct")
    with pytest.raises(AssertionError):
        test_reentry_ends_like_upstream(CASES[0], 200, "direct")


REPLACE_SCRIPT = """
import copy, importlib, itertools, sys
from datetime import date

root = {root!r}
incoming = sys.getrecursionlimit()
CASE = {case!r}
via = {via!r}
reached = [0]
mod = importlib.import_module(root + ".chart.chart")
xw = importlib.import_module(root + ".chart.xmlwriter")
chart_data = importlib.import_module(root + ".chart.data")
XL = importlib.import_module(root + ".enum.chart").XL_CHART_TYPE
parse = importlib.import_module(root + ".oxml").parse_xml
ns = importlib.import_module(root + ".oxml.ns").nsdecls("c", "a")


def via_call(fn):
    if via == "direct":
        return fn()
    if via == "generator":
        return next(iter(fn() for _ in [0]))
    if via == "map":
        return next(iter(map(lambda _: fn(), [0])))
    if via == "islice":
        return next(itertools.islice((fn() for _ in [0]), 1))

    class Through:
        def __call__(self):
            return fn()

    class Sub(Through):
        def __call__(self):
            return super().__call__()

    return Sub()()


def step(*args):
    reached[0] += 1
    return via_call(ACT)


def category(n):
    data = chart_data.CategoryChartData()
    data.categories = ["a", "b"]
    for i in range(n):
        data.add_series("S%d" % i, (1, 2))
    return data


prs = importlib.import_module(root).Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])
chart = slide.shapes.add_chart(XL.COLUMN_CLUSTERED, 0, 0, 9, 9, category(2)).chart
two = category(2)
two_series = list(two)
space = chart._chartSpace
ser = space.xpath("c:chart/c:plotArea/c:barChart/c:ser")[0]


class Data:
    def __init__(self, at, count=2):
        self.at, self.count = at, count

    def __len__(self):
        if self.at == "len":
            step()
        return self.count

    def __iter__(self):
        if self.at == "iter":
            step()
        for item in two_series:
            if self.at == "next":
                step()
            yield Series(item, self.at)

    @property
    def xlsx_blob(self):
        if self.at == "blob":
            step()
        return b""


class Series:
    def __init__(self, target, at):
        self.target, self.at = target, at

    def __getattr__(self, name):
        if self.at == name:
            step()
        return getattr(self.target, name)

    def __len__(self):
        return len(self.target)


class OwnType(mod.Chart):
    @property
    def chart_type(self):
        step()
        return XL.COLUMN_CLUSTERED


class OwnWorkbook(mod.Chart):
    @property
    def _workbook(self):
        step()


class Rewrite(xw._CategorySeriesXmlRewriter):
    def _rewrite_ser_data(self, *args):
        step()


class Adjust(xw._CategorySeriesXmlRewriter):
    def _adjust_ser_count(self, *args):
        step()


class Add(xw._CategorySeriesXmlRewriter):
    def _add_cloned_sers(self, *args):
        step()


class Trim(xw._CategorySeriesXmlRewriter):
    def _trim_ser_count_by(self, *args):
        step()


class ReadData(xw._CategorySeriesXmlRewriter):
    @property
    def _chart_data(self):
        step()

    @_chart_data.setter
    def _chart_data(self, value):
        pass


class SetData(xw._CategorySeriesXmlRewriter):
    @property
    def _chart_data(self):
        return None

    @_chart_data.setter
    def _chart_data(self, value):
        step()


class Stepping:
    def __init__(self, *args):
        step()


class Key:
    def __hash__(self):
        step()
        return 0


class Types:
    def __getattr__(self, name):
        step()


class Category:
    def numeric_str_val(self, date_1904):
        step()


class Categories(list):
    are_numeric = True
    number_format = "General"
    leaf_count = 1


class Dated:
    name_ref = name = categories_ref = "x"
    categories = Categories([Category()])


class Space:
    plotArea = None

    @property
    def date_1904(self):
        step()


class Area:
    def __init__(self, at):
        self.at = at

    def _seen(self, name, value):
        if self.at == name:
            step()
        return value

    @property
    def last_ser(self):
        return self._seen("last_ser", Clone(self.at))

    @property
    def next_idx(self):
        return self._seen("next_idx", 1)

    next_order = 1

    @property
    def sers(self):
        return self._seen("sers", (Clone(self.at),))

    def iter_xCharts(self):
        self._seen("iter_xCharts", None)
        yield Plot(self.at)


class Clone:
    def __init__(self, at):
        self.at = at
        self.idx = self.order = type("Holder", (), {{}})()

    def __deepcopy__(self, memo):
        if self.at == "deepcopy":
            step()
        return Clone(self.at)

    def addnext(self, other):
        if self.at == "addnext":
            step()

    def getparent(self):
        if self.at == "getparent":
            step()
        return Parent()


class Parent:
    def remove(self, child):
        pass


class Plot:
    def __init__(self, at):
        self.at = at

    @property
    def sers(self):
        return Sized(self.at)


class Sized:
    def __init__(self, at):
        self.at = at

    def __len__(self):
        if self.at == "plot_len":
            step()
        return 1


class Count:
    def __index__(self):
        step()
        return 0

    def __neg__(self):
        step()
        return 0

    def __sub__(self, other):
        step()
        return 0


base = xw._BaseSeriesXmlRewriter(None)
category_rewriter = xw._CategorySeriesXmlRewriter(None)


def rewrite_native():
    category_rewriter._rewrite_ser_data(ser, two_series[0], False)


if CASE == "own_insert":
    ser._insert_tx = step
if CASE == "own_remove_ser":
    ser._remove_tx = step
if CASE == "parse":
    xw.parse_xml = step
if CASE == "factory_class":
    xw._CategorySeriesXmlRewriter = step
if CASE == "factory_members":
    xw.XL_CHART_TYPE = Types()
# `super(<module global>, self).__init__` reaches `Stepping`, next in the derived class's order.
if CASE == "super_rewriter":
    derived = type("Derived", (xw._BaseSeriesXmlRewriter, Stepping), {{}})
if CASE == "factory_call":
    mod.SeriesXmlRewriterFactory = step


class Done:
    def replace_series_data(self, chartSpace):
        pass


# These two recurse after the rewrite, and a whole rewrite at every level takes minutes from
# CPython 3.14 on; the levels under test are `replace_data`'s own.
if CASE in ("rd_blob", "rd_workbook"):
    mod.SeriesXmlRewriterFactory = lambda *args: Done()

ACTS = {{
    "rd_len": lambda: chart.replace_data(Data("len")),
    "rd_iter": lambda: chart.replace_data(Data("iter")),
    "rd_next": lambda: chart.replace_data(Data("next")),
    "rd_name": lambda: chart.replace_data(Data("name")),
    "rd_name_ref": lambda: chart.replace_data(Data("name_ref")),
    "rd_categories": lambda: chart.replace_data(Data("categories")),
    "rd_values": lambda: chart.replace_data(Data("values")),
    "rd_blob": lambda: chart.replace_data(Data("blob")),
    "rd_chart_type": lambda: OwnType(space, chart.part).replace_data(two),
    "rd_workbook": lambda: OwnWorkbook(space, chart.part).replace_data(two),
    "factory_call": lambda: chart.replace_data(two),
    "rw_rewrite": lambda: Rewrite(two).replace_series_data(space),
    "rw_adjust": lambda: Adjust(two).replace_series_data(space),
    "rw_add": lambda: Add(category(3)).replace_series_data(space),
    "rw_trim": lambda: Trim(category(1)).replace_series_data(space),
    "rw_chart_data": lambda: ReadData(None).replace_series_data(space),
    "rw_set_data": lambda: SetData(None),
    "super_rewriter": lambda: derived(None),
    "factory_hash": lambda: xw.SeriesXmlRewriterFactory(Key(), None),
    "factory_class": lambda: xw.SeriesXmlRewriterFactory(None, None),
    "factory_members": lambda: xw.SeriesXmlRewriterFactory(None, None),
    "numeric": lambda: category_rewriter._rewrite_ser_data(Parsed(), Dated(), False),
    "space_date": lambda: base.replace_series_data(Space()),
    "add_last": lambda: base._add_cloned_sers(Area("last_ser"), 1),
    "add_deepcopy": lambda: base._add_cloned_sers(Area("deepcopy"), 1),
    "add_next_idx": lambda: base._add_cloned_sers(Area("next_idx"), 1),
    "add_addnext": lambda: base._add_cloned_sers(Area("addnext"), 1),
    "add_index": lambda: base._add_cloned_sers(Area(""), Count()),
    "trim_sers": lambda: base._trim_ser_count_by(Area("sers"), 1),
    "trim_neg": lambda: base._trim_ser_count_by(Area(""), Count()),
    "trim_getparent": lambda: base._trim_ser_count_by(Area("getparent"), 1),
    "trim_xcharts": lambda: base._trim_ser_count_by(Area("iter_xCharts"), 1),
    "trim_len": lambda: base._trim_ser_count_by(Area("plot_len"), 1),
    "adjust_sub": lambda: base._adjust_ser_count(Area(""), Count()),
    "own_insert": rewrite_native,
    "own_remove_ser": rewrite_native,
    "parse": rewrite_native,
}}


class Parsed:
    def __getattr__(self, name):
        return lambda *args: None


ACT = ACTS[CASE]
sys.setrecursionlimit({limit})
try:
    ACT()
    outcome = "answer"
except BaseException as exc:
    outcome = type(exc).__name__
finally:
    sys.setrecursionlimit(incoming)
print(outcome)
print("depth", reached[0])
print("finished")
"""

REPLACE_CASES = (
    "rd_len",
    "rd_iter",
    "rd_next",
    "rd_name",
    "rd_name_ref",
    "rd_categories",
    "rd_values",
    "rd_blob",
    "rd_chart_type",
    "rd_workbook",
    "factory_call",
    "rw_rewrite",
    "rw_adjust",
    "rw_add",
    "rw_trim",
    "rw_chart_data",
    "rw_set_data",
    "super_rewriter",
    "factory_hash",
    "factory_class",
    "factory_members",
    "numeric",
    "space_date",
    "add_last",
    "add_deepcopy",
    "add_next_idx",
    "add_addnext",
    "add_index",
    "trim_sers",
    "trim_neg",
    "trim_getparent",
    "trim_xcharts",
    "trim_len",
    "adjust_sub",
    "own_insert",
    "own_remove_ser",
    "parse",
)

_DEEP = (
    "rd_len",
    "rd_iter",
    "rd_next",
    "rd_name",
    "rd_name_ref",
    "rd_categories",
    "rd_values",
    "rd_blob",
    "rd_workbook",
    "factory_call",
    "rw_rewrite",
    "rw_adjust",
    "rw_add",
    "rw_trim",
    "rw_chart_data",
)
# As `ORACLE_OVERFLOWS`, for the `replace_data` cells, measured the same way.
REPLACE_OVERFLOWS = {
    (3, 9): {
        10000: tuple(
            c
            for c in REPLACE_CASES
            if c not in ("rd_len", "super_rewriter", "factory_hash", "trim_len")
        ),
        100000: REPLACE_CASES,
    },
    (3, 10): {10000: REPLACE_CASES, 100000: REPLACE_CASES},
    (3, 11): {100000: REPLACE_CASES},
    (3, 13): {100000: _DEEP},
    (3, 14): {100000: _DEEP},
    (3, 15): {100000: _DEEP},
}

# At the last level upstream runs out inside the element properties `replace_series_data` reads
# before the override (`sers` alone is five frames deep), which are native here. A level costs both
# the same: the difference is 2 at limit 1000 and at 3000.
REPLACE_AHEAD = {
    ("rw_rewrite", 1000): (2,),
    ("rw_rewrite", 3000): (2,),
}


@pytest.mark.parametrize(
    ("case", "limit", "via"),
    [
        pytest.param(case, limit, via, id=f"{case}-{limit}-{via}")
        for case in REPLACE_CASES
        for limit in (200, 1000, 10000, 100000)
        for via in ("direct", "generator", "map", "islice", "subclass")
    ]
    + [pytest.param(c, 3000, "direct", id=f"{c}-3000-direct") for c in REPLACE_CASES],
)
def test_replace_data_reentry_ends_like_upstream(case, limit, via):
    run = {"limit": limit, "case": case, "via": via}
    done = child(REPLACE_SCRIPT, root="rusty_pptx", **run)
    ours = done.stdout.split("\n")
    assert done.returncode == 0, (run, done.returncode, done.stderr[-300:])
    assert ours[-2] == "finished", ours
    oracle_run = child(REPLACE_SCRIPT, root="pptx", **run)
    if not oracle_recursed(oracle_run, REPLACE_OVERFLOWS, case, limit):
        assert ours[0] == "RecursionError", ours
        return
    oracle = oracle_run.stdout.split("\n")
    assert ours[0] == oracle[0], (ours, oracle)
    if limit in (1000, 3000) and via == "direct" and sys.version_info[:2] == (3, 13):
        ahead = int(ours[1].split()[1]) - int(oracle[1].split()[1])
        expected = REPLACE_AHEAD.get((case, limit), (0, 1))
        assert ahead in expected, (ours, oracle)


LOCKS = """
import io, importlib, threading

root = {root!r}
prs = importlib.import_module(root).Presentation()
chart_data = importlib.import_module(root + ".chart.data")
XL = importlib.import_module(root + ".enum.chart").XL_CHART_TYPE
data = chart_data.CategoryChartData()
data.categories = ["a"]
data.add_series("s", (1,))
slide = prs.slides.add_slide(prs.slide_layouts[6])
chart = slide.shapes.add_chart(XL.COLUMN_CLUSTERED, 0, 0, 9, 9, data).chart
seen = []


def use():
    stream = io.BytesIO()
    prs.save(stream)
    seen.append(len(chart.part.blob) > 0 and len(stream.getvalue()) > 0)


def elsewhere():
    use()
    thread = threading.Thread(target=use)
    thread.start()
    thread.join(5)
    seen.append(not thread.is_alive())


class Series:
    def __init__(self, target):
        self.target = target

    def __getattr__(self, name):
        elsewhere()
        return getattr(self.target, name)

    def __len__(self):
        elsewhere()
        return len(self.target)


class Data:
    def __len__(self):
        elsewhere()
        return 3

    def __iter__(self):
        for _ in range(3):
            elsewhere()
            yield Series(next(iter(data)))

    @property
    def xlsx_blob(self):
        elsewhere()
        return b"new"


chart.replace_data(Data())
print(len(seen) > 20 and all(seen))
"""


@pytest.mark.parametrize("root", ["pptx", "rusty_pptx"])
def test_replace_data_never_holds_the_lock_in_user_code(root):
    done = child(LOCKS, root=root)
    assert (done.returncode, done.stdout) == (0, "True\n"), done.stderr[-800:]
