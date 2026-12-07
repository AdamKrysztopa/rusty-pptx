"""The native loops over a caller's iterables, against python-pptx: they keep no more of what the
iterable yields than upstream's loop variable does, and they run pending signal handlers while
they go. Every case runs in its own subprocess, under a timeout and a bounded iterable."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

PREAMBLE = """
import gc, importlib, itertools, json, signal, sys, weakref

root = sys.argv[1]
case = sys.argv[2]
module = lambda name: importlib.import_module(root + "." + name)
chart_data = module("chart.data")
xw = module("chart.xmlwriter")
XL = module("enum.chart").XL_CHART_TYPE
parse = module("oxml").parse_xml
ns = module("oxml.ns").nsdecls("c")


def new_ser():
    return parse("<c:ser %s><c:idx val='0'/><c:order val='0'/></c:ser>" % ns)


class Series:
    name = name_ref = categories_ref = values_ref = x_values_ref = "r"
    y_values_ref = bubble_sizes_ref = "r"
    number_format = "General"
    index = 0
    values = x_values = y_values = bubble_sizes = ()

    def __init__(self, **given):
        self.__dict__.update(given)

    def __len__(self):
        return 1


class Categories:
    are_dates = are_numeric = False
    depth = leaf_count = 1
    number_format = "General"
    levels = ()

    def __init__(self, items=None, **given):
        self.items = items
        self.__dict__.update(given)

    def __iter__(self):
        return iter(self.items() if self.items else ())


def rewrite(kind, series):
    getattr(xw, "_%sSeriesXmlRewriter" % kind)(None)._rewrite_ser_data(
        new_ser(), series, False
    )
"""

LIVE = (
    PREAMBLE
    + """
refs, seen = [], []


def fresh(obj):
    refs.append(weakref.ref(obj))
    return obj


def live():
    seen.append(sum(ref() is not None for ref in refs))


class Value:
    def __format__(self, spec):
        live()
        return "1"

    def __str__(self):
        live()
        return "1"


def values():
    for _ in range(6):
        yield fresh(Value())


class Values:
    def __len__(self):
        return 6

    def __iter__(self):
        return values()


class Category:
    @property
    def label(self):
        live()
        return "l"

    def numeric_str_val(self, date_1904):
        live()
        return "1"


def categories():
    for _ in range(6):
        yield fresh(Category())


class Level(list):
    pass


def levels():
    for _ in range(6):
        yield fresh(Level([(0, Value())]))


def pairs():
    for _ in range(6):
        yield (0, fresh(Value()))


class Named(Series):
    @property
    def name(self):
        live()
        return "n"


class Fresh:
    def __iter__(self):
        for _ in range(6):
            yield fresh(Named(categories=Categories(depth=1, leaf_count=0)))

    def __len__(self):
        return 6

    categories = Categories(depth=1, leaf_count=0)


shared = Value()
counts = []


class Counted:
    def __format__(self, spec):
        return "1"


def repeated():
    one = Counted()
    for _ in range(200):
        counts.append(sys.getrefcount(one))
        yield one


CASES = {
    "values": lambda: rewrite(
        "Category", Series(categories=Categories(), values=values())
    ),
    "x_values": lambda: rewrite("Xy", Series(x_values=Values())),
    "y_values": lambda: rewrite("Xy", Series(y_values=Values())),
    "bubble_sizes": lambda: rewrite("Bubble", Series(bubble_sizes=Values())),
    "category_labels": lambda: rewrite(
        "Category", Series(categories=Categories(categories))
    ),
    "numeric_categories": lambda: rewrite(
        "Category", Series(categories=Categories(categories, are_numeric=True))
    ),
    "levels": lambda: rewrite(
        "Category", Series(categories=Categories(depth=2, levels=levels()))
    ),
    "level_pairs": lambda: rewrite(
        "Category", Series(categories=Categories(depth=2, levels=[pairs()]))
    ),
    "chart_writer_series": lambda: xw.ChartXmlWriter(
        XL.COLUMN_CLUSTERED, Fresh()
    ).xml,
    "one_value_repeated": lambda: rewrite(
        "Category", Series(categories=Categories(), values=repeated())
    ),
}
CASES[case]()
gc.collect()
if case == "one_value_repeated":
    print(json.dumps([counts[-1] - counts[10]]))
else:
    print(json.dumps(seen + [sum(ref() is not None for ref in refs)]))
"""
)

LIVE_CASES = (
    "values",
    "x_values",
    "y_values",
    "bubble_sizes",
    "category_labels",
    "numeric_categories",
    "levels",
    "level_pairs",
    "chart_writer_series",
    "one_value_repeated",
)

# A loop's iterable, whose items are all handed out by C code: after ten of them it asks the
# interpreter to handle SIGINT, as Ctrl-C would, and then it still has `COUNT` to give.
INTERRUPTING = (
    PREAMBLE
    + """
import _thread, functools, operator

COUNT = 1000
source = rest = None


def interrupted(item):
    global source, rest
    rest = itertools.repeat(item, COUNT)
    ask = iter(_thread.interrupt_main, None)
    source = itertools.chain(itertools.repeat(item, 10), ask, rest)
    return source


class Handled(Exception):
    pass


def handler(*args):
    raise Handled


class Late:
    \"\"\"An iterable that is interrupted while it is walked.\"\"\"

    def __init__(self, item):
        self.item = item

    def __iter__(self):
        return interrupted(self.item)

    def __len__(self):
        return 1


class Plain:
    def __init__(self, **given):
        self.__dict__.update(given)

"""
)

END = """
signal.signal(signal.SIGINT, handler)
# A handler that runs late can raise inside either clause below.
try:
    try:
        CASES[case]()
        outcome = "answer"
    except BaseException as exc:
        outcome = "handled" if isinstance(exc, Handled) else type(exc).__name__
except Handled:
    outcome = "handled"
left = None if rest is None else operator.length_hint(rest)
print(json.dumps([outcome, bool(left)]))
"""

SIGNALS = (
    INTERRUPTING
    + """
def series_with(**given):
    return Series(categories=given.pop("categories", Categories()), **given)


def add_series():
    chart_data.CategoryChartData().add_series("s", Late(1))


def set_categories():
    chart_data.CategoryChartData().categories = Late("a")


def own_iteration(member):
    class Data(chart_data.CategoryChartData):
        def __iter__(self):
            return interrupted(())

    getattr(Data(), member)(object())


def point_values(kind, member):
    series = getattr(chart_data, kind + "ChartData")().add_series("s")
    series._data_points = Late(Plain(x=1, y=1, bubble_size=1, value=1))
    getattr(series, member)


def leaf_count():
    categories = chart_data.Categories()
    categories._categories = Late(Plain(depth=1, leaf_count=1))
    categories.leaf_count


def workbook():
    data = chart_data.CategoryChartData()
    data.categories = ["a"]
    series = data.add_series("s")
    type(series).values = property(lambda self: Late(None))
    data.xlsx_blob


def xy_workbook():
    data = chart_data.XyChartData()
    series = data.add_series("s")
    type(series).x_values = property(lambda self: Late(None))
    data.xlsx_blob


def trim_series():
    # Everything the loop calls is written in C.
    parent = Plain(remove=id)
    ser = Plain(getparent=itertools.repeat(parent).__next__)

    class Sers:
        def __getitem__(self, tail):
            return Late(ser)

    area = Plain(sers=Sers(), iter_xCharts=tuple)
    xw._BaseSeriesXmlRewriter(None)._trim_ser_count_by(area, 1)


def trim_plots():
    area = Plain(sers=(), iter_xCharts=lambda: interrupted(Plain(sers=(1,))))
    xw._BaseSeriesXmlRewriter(None)._trim_ser_count_by(area, 1)


def foreign_series_values():
    global rest
    # `range` is walked natively and every `pt_v` is `next(..)`, in C.
    rest = itertools.repeat(0.0, COUNT)
    ask = iter(_thread.interrupt_main, None)
    answers = itertools.chain(itertools.repeat(0.0, 10), ask, rest)
    source = Plain(ptCount_val=COUNT, pt_v=functools.partial(next, answers))
    module("chart.series").BarSeries(Plain(val=source)).values


CASES = {
    "foreign_series_values": foreign_series_values,
    "rewrite_values": lambda: rewrite("Category", series_with(values=Late(None))),
    "rewrite_x_values": lambda: rewrite("Xy", Series(x_values=Late(None))),
    "add_series": add_series,
    "set_categories": set_categories,
    "data_point_offset": lambda: own_iteration("data_point_offset"),
    "series_index": lambda: own_iteration("series_index"),
    "xy_x_values": lambda: point_values("Xy", "x_values"),
    "xy_y_values": lambda: point_values("Xy", "y_values"),
    "bubble_sizes": lambda: point_values("Bubble", "bubble_sizes"),
    "category_values": lambda: point_values("Category", "values"),
    "leaf_count": leaf_count,
    "workbook_values": workbook,
    "workbook_x_values": xy_workbook,
    "trim_series": trim_series,
    "trim_plots": trim_plots,
}
"""
    + END
)

SIGNAL_CASES = (
    "rewrite_values",
    "rewrite_x_values",
    "add_series",
    "set_categories",
    "data_point_offset",
    "series_index",
    "xy_x_values",
    "xy_y_values",
    "bubble_sizes",
    "category_values",
    "leaf_count",
    "workbook_values",
    "workbook_x_values",
    "trim_series",
    "trim_plots",
    "foreign_series_values",
)

# Native loops python-pptx leaves to lxml.
NATIVE_ONLY = (
    INTERRUPTING
    + """
def extend():
    parent = parse("<c:chart %s><c:legend/></c:chart>" % ns)
    parent.extend(Late(parent[0]))


def slice_assign():
    parent = parse("<c:chart %s><c:legend/></c:chart>" % ns)
    parent[0:0] = Late(parent[0])


class Namespaces:
    def __contains__(self, key):
        return False

    def items(self):
        return Late(("c", "u"))


def namespaces():
    parse("<c:chart %s/>" % ns).find("c:legend", namespaces=Namespaces())


def attributes():
    parse("<c:chart %s/>" % ns).attrib.update(Late(("a", "b")))


CASES = {
    "extend": extend,
    "slice_assign": slice_assign,
    "namespaces": namespaces,
    "attributes": attributes,
}
"""
    + END
)

NATIVE_CASES = ("extend", "slice_assign", "namespaces", "attributes")


def run(script, root, case):
    done = subprocess.run(
        [sys.executable, "-c", script, root, case],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        cwd=str(ROOT),
    )
    assert done.returncode == 0, (root, case, done.returncode, done.stderr[-900:])
    return json.loads(done.stdout.splitlines()[-1])


@pytest.mark.parametrize("case", LIVE_CASES)
def test_a_loop_keeps_no_more_than_upstreams_loop_variable(case):
    upstream, ours = run(LIVE, "pptx", case), run(LIVE, "rusty_pptx", case)
    assert upstream and max(upstream) <= 7, upstream
    assert ours == upstream


@pytest.mark.parametrize("case", SIGNAL_CASES)
def test_a_loop_runs_signal_handlers_before_its_iterable_ends(case):
    assert run(SIGNALS, "pptx", case) == ["handled", True]
    assert run(SIGNALS, "rusty_pptx", case) == ["handled", True]


@pytest.mark.parametrize("case", NATIVE_CASES)
def test_a_native_only_loop_runs_signal_handlers(case):
    assert run(NATIVE_ONLY, "rusty_pptx", case) == ["handled", True]
