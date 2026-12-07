"""python-pptx's chart data objects (pptx.chart.data) and workbook writers (pptx.chart.xlsx)."""

import datetime as dt
import decimal
import fractions

from tests.oracle.harness import scenario

DAY = dt.date(2021, 3, 4)
STAMP = dt.datetime(2021, 3, 4, 5, 6, 7, 890123)
MISSING = object()


def mods(m):
    return m.imp("chart.data"), m.imp("chart.xlsx")


def mro_names(m, label, cls):
    m.record(label, [k.__name__ for k in cls.__mro__])


def build_category(data, categories=("a", "b", "c"), series=(), **kw):
    cd = data.CategoryChartData(**kw)
    if categories:
        cd.categories = categories
    for s in series:
        cd.add_series(*s)
    return cd


def multi_level(data):
    cd = data.CategoryChartData()
    for top, subs in (("East", ("NY", "Boston")), ("West", ("LA",))):
        cat = cd.add_category(top)
        for sub in subs:
            cat.add_sub_category(sub)
    cd.add_series("S1", (1, 2, 3))
    return cd


@scenario
def scn_chart_data_classes(m, out):
    data, xlsx = mods(m)
    for name in (
        "_BaseChartData",
        "CategoryChartData",
        "ChartData",
        "XyChartData",
        "BubbleChartData",
        "Categories",
        "Category",
        "_BaseSeriesData",
        "CategorySeriesData",
        "XySeriesData",
        "BubbleSeriesData",
        "_BaseDataPoint",
        "CategoryDataPoint",
        "XyDataPoint",
        "BubbleDataPoint",
    ):
        cls = getattr(data, name)
        mro_names(m, f"{name} mro", cls)
        m.record(f"{name} hashable", cls.__hash__ is not None)
    for name in (
        "_BaseWorkbookWriter",
        "CategoryWorkbookWriter",
        "XyWorkbookWriter",
        "BubbleWorkbookWriter",
    ):
        cls = getattr(xlsx, name)
        mro_names(m, f"{name} mro", cls)
    cd = data.CategoryChartData()
    xy = data.XyChartData()
    bubble = data.BubbleChartData()
    from collections.abc import Sequence

    for label, obj in (("category", cd), ("xy", xy), ("bubble", bubble)):
        m.record(f"{label} is Sequence", isinstance(obj, Sequence))
        m.record(f"{label} is _BaseChartData", isinstance(obj, data._BaseChartData))
        m.record(f"{label} len", len(obj))
        m.record(f"{label} number_format", obj.number_format)
        m.record(f"{label} list", list(obj))
        m.record(f"{label} bool", bool(obj))
    m.record(
        "ChartData is CategoryChartData",
        isinstance(data.ChartData(), data.CategoryChartData),
    )
    m.record("bubble is xy", isinstance(bubble, data.XyChartData))
    m.record("xy is category", isinstance(xy, data.CategoryChartData))
    m.record("categories is Sequence", isinstance(data.Categories(), Sequence))
    m.record("category is Sequence", isinstance(data.Category("x", None), Sequence))
    m.relate("two chart data", data.CategoryChartData(), data.CategoryChartData())
    m.relate("one chart data", cd, cd)
    m.relate("two categories", data.Categories(), data.Categories())
    m.relate("two category", data.Category("a", None), data.Category("a", None))
    return len(cd)


@scenario
def scn_chart_data_construction(m, out):
    data, xlsx = mods(m)
    cls = data.CategoryChartData
    for args, kwargs in (
        ((), {}),
        (("0.0",), {}),
        ((), {"number_format": "0%"}),
        ((None,), {}),
        ((14,), {}),
        (("a", "b"), {}),
        ((), {"number_format": "x", "other": 1}),
        (("a",), {"number_format": "b"}),
        ((), {"foo": 1}),
    ):
        obj = m.attempt(f"CategoryChartData{args}{kwargs}", cls, *args, **kwargs)
        if obj is not None:
            m.record(f"number_format{args}{kwargs}", obj.number_format)
    for name, args in (
        ("Categories", (1,)),
        ("Category", ()),
        ("Category", ("a",)),
        ("Category", ("a", None, 3)),
        ("CategorySeriesData", ()),
        ("CategorySeriesData", (1, 2)),
        ("XySeriesData", (1,)),
        ("BubbleSeriesData", (1, 2, 3, 4)),
        ("CategoryDataPoint", (1, 2)),
        ("XyDataPoint", (1, 2, 3)),
        ("BubbleDataPoint", (1, 2, 3, 4)),
        ("_BaseDataPoint", (1,)),
    ):
        m.attempt(f"{name}{args}", getattr(data, name), *args)
    for name, args in (
        ("CategoryWorkbookWriter", ()),
        ("XyWorkbookWriter", (1, 2)),
        ("_BaseWorkbookWriter", ()),
    ):
        m.attempt(f"{name}{args}", getattr(xlsx, name), *args)
    kw = m.attempt("Category(label=, parent=)", data.Category, label="x", parent=None)
    m.record("kw label", kw.label)
    m.attempt("Category(label, label=)", data.Category, "x", label="y")
    bare = cls.__new__(cls)
    m.attempt("uninitialised len", len, bare)
    m.attempt("uninitialised number_format", getattr, bare, "number_format")
    m.attempt("uninitialised append", bare.append, 1)
    m.attempt("uninitialised add_series", bare.add_series, "s")
    series = data.CategorySeriesData.__new__(data.CategorySeriesData)
    m.attempt("uninitialised series len", len, series)
    m.attempt("uninitialised series name", getattr, series, "name")
    m.attempt("uninitialised series index", getattr, series, "index")
    point = data.CategoryDataPoint.__new__(data.CategoryDataPoint)
    m.attempt("uninitialised point value", getattr, point, "value")
    m.attempt("uninitialised point number_format", getattr, point, "number_format")
    category = data.Category.__new__(data.Category)
    m.attempt("uninitialised category label", getattr, category, "label")
    m.attempt("uninitialised category depth", getattr, category, "depth")
    categories = data.Categories.__new__(data.Categories)
    m.attempt("uninitialised categories len", len, categories)
    m.attempt("uninitialised categories depth", getattr, categories, "depth")
    return 0


@scenario
def scn_chart_data_sequence(m, out):
    data, _ = mods(m)
    cd = build_category(data, series=[("S1", (1, 2)), ("S2", (3,)), ("S3", ())])
    m.record("len", len(cd))
    m.record("names", [s.name for s in cd])
    m.record("indexes", [s.index for s in cd])
    m.record("offsets", [s.data_point_offset for s in cd])
    m.record("lens", [len(s) for s in cd])
    for label, key in (
        ("0", 0),
        ("-1", -1),
        ("slice", slice(1, None)),
        ("rev", slice(None, None, -1)),
        ("3", 3),
        ("-4", -4),
        ("str", "a"),
        ("float", 1.0),
        ("None", None),
    ):
        got = m.attempt(f"[{label}]", cd.__getitem__, key)
        if isinstance(got, list):
            m.record(f"[{label}] names", [s.name for s in got])
    m.record("reversed", [s.name for s in reversed(cd)])
    m.record("contains", [s in cd for s in cd] + [object() in cd])
    m.record("index of", cd.index(cd[1]))
    m.attempt("index of other", cd.index, object())
    m.record("count", cd.count(cd[0]))
    m.record("series_index", [cd.series_index(s) for s in cd])
    m.attempt("series_index other", cd.series_index, object())
    m.attempt("data_point_offset other", cd.data_point_offset, object())
    other = data.CategoryChartData()
    other.add_series("o", (1,))
    m.attempt("series_index foreign", cd.series_index, other[0])
    m.attempt("offset foreign", cd.data_point_offset, other[0])
    m.record("append returns", cd.append(other[0]))
    m.record("len after append", len(cd))
    m.record("index after append", other[0].index)
    m.record("offset of appended", other[0].data_point_offset)
    s = cd[0]
    m.record("series len", len(s))
    m.record("series [0] is a point", isinstance(s[0], data.CategoryDataPoint))
    m.record("series slice", [p.value for p in s[0:2]])
    m.attempt("series [5]", s.__getitem__, 5)
    m.record("series iter", [p.value for p in s])
    m.record("series reversed", [p.value for p in reversed(s)])
    m.record("series contains", s[0] in s)
    m.record("series index method", s.index)
    m.record("series count method", s.count)
    m.attempt("series index assign", setattr, s, "index", 3)
    m.record("series append returns", s.append(s[0]))
    m.record("series len after append", len(s))
    m.attempt("number_format assign", setattr, cd, "number_format", "x")
    m.attempt("xlsx_blob assign", setattr, cd, "xlsx_blob", b"")
    m.attempt("categories delete", delattr, cd, "categories")
    m.attempt("name assign", setattr, s, "name", "x")
    m.attempt("new attribute", setattr, cd, "extra", 1)
    m.record("extra read", cd.extra)
    m.record("dict keys", sorted(vars(cd)))
    m.record("series dict keys", sorted(vars(s)))
    m.record("point dict keys", sorted(vars(s[0])))
    return len(cd)


@scenario
def scn_chart_data_series(m, out):
    data, _ = mods(m)
    cd = data.CategoryChartData(number_format="0.0")
    cd.categories = ("a", "b", "c")
    first = cd.add_series("one", (1, 2, 3))
    m.record("series class", type(first))
    m.record("name", first.name)
    m.record("number_format inherited", first.number_format)
    m.record("values", first.values)
    m.record("categories is chart categories", first.categories is cd.categories)
    m.record("categories_ref", first.categories_ref)
    m.record("values_ref", first.values_ref)
    m.record("name_ref", first.name_ref)
    m.record("chart categories_ref", cd.categories_ref)
    m.record("chart values_ref", cd.values_ref(first))
    second = cd.add_series("two", [4, 5, None], number_format="0%")
    m.record("second number_format", second.number_format)
    m.record("second values", second.values)
    third = cd.add_series(None, iter((7, 8)), None)
    m.record("third name", third.name)
    m.record("third raw", third._name)
    fourth = cd.add_series("four", values=(x * 2 for x in range(3)), number_format=14)
    m.record("fourth values", fourth.values)
    m.record("fourth number_format", fourth.number_format)
    m.attempt("add_series()", cd.add_series)
    m.attempt("add_series(values=)", cd.add_series, values=(1,))
    m.attempt("add_series(1, 2, 3, 4)", cd.add_series, 1, 2, 3, 4)
    m.attempt("add_series(name, None)", cd.add_series, "n", None)
    m.attempt("add_series(name, 5)", cd.add_series, "n", 5)
    m.attempt("add_series(name, nf=)", cd.add_series, "n", number_format="x", foo=1)
    m.attempt("add_series(name, name=)", cd.add_series, "n", name="m")
    m.record("series after failures", [s.name for s in cd])
    m.record("failed series values", cd[-1].values)
    point = first.add_data_point(9)
    m.record("point class", type(point))
    m.record("point value", point.value)
    m.record("point nf", point.number_format)
    custom = first.add_data_point(10, "0.00")
    m.record("custom point nf", custom.number_format)
    series_nf = second.add_data_point(11)
    m.record("series point inherits series nf", series_nf.number_format)
    m.attempt("add_data_point()", first.add_data_point)
    m.attempt("add_data_point(1, 2, 3)", first.add_data_point, 1, 2, 3)
    m.attempt("point value assign", setattr, point, "value", 1)
    m.attempt("point number_format assign", setattr, point, "number_format", "x")
    m.record("values after points", first.values)
    m.record("len", len(first))
    m.record("offsets", [s.data_point_offset for s in cd])
    for s in cd:
        m.record(
            f"{s.name} refs", (s.name_ref, s.values_ref, s.categories_ref, s.index)
        )
    m.attempt("x_values on category series", getattr, first, "x_values")
    m.attempt("x_values_ref on category series", getattr, first, "x_values_ref")
    m.attempt("y_values_ref on category series", getattr, first, "y_values_ref")
    m.attempt("y_values on category series", getattr, first, "y_values")
    return len(cd)


@scenario
def scn_chart_data_categories_property(m, out):
    data, _ = mods(m)
    cd = data.CategoryChartData()
    first = cd.categories
    second = cd.categories
    m.record("empty categories replaced each access", first is second)
    m.record("empty len", len(first))
    first.number_format = "0.0"
    m.record(
        "number_format lost on a replaced empty categories", cd.categories.number_format
    )
    cd.add_category("x")
    kept = cd.categories
    m.record("kept once non-empty", kept is cd.categories)
    m.record("categories class", type(kept))
    label = cd.add_category("y")
    m.record("add_category returns a Category", type(label))
    m.record("label", label.label)
    m.record("categories len", len(cd.categories))
    cd.categories = ["p", "q"]
    m.record("setter replaced", cd.categories is kept)
    m.record("labels", [c.label for c in cd.categories])
    cd.categories = ()
    m.record("empty after setter", len(cd.categories))
    cd.categories = (n for n in range(3))
    m.record("generator labels", [c.label for c in cd.categories])
    m.attempt("categories = None", setattr, cd, "categories", None)
    m.attempt("categories = 5", setattr, cd, "categories", 5)
    m.attempt("categories = 'abc'", setattr, cd, "categories", "abc")
    m.record("string categories", [c.label for c in cd.categories])
    cd.categories = [dt.date(2020, 1, 2), dt.date(2020, 1, 3)]
    m.record("are_dates", cd.categories.are_dates)
    m.record("are_numeric", cd.categories.are_numeric)
    m.record("date number_format", cd.categories.number_format)
    cd.categories.number_format = "mm/dd"
    m.record("set number_format", cd.categories.number_format)
    cd.categories.number_format = None
    m.record("reset number_format", cd.categories.number_format)
    m.attempt(
        "categories_ref empty", getattr, data.CategoryChartData(), "categories_ref"
    )
    m.record("categories_ref", cd.categories_ref)
    cd.categories = [1, 2.5, decimal.Decimal(3)]
    m.record("numeric are_dates", cd.categories.are_dates)
    m.record("numeric are_numeric", cd.categories.are_numeric)
    m.record("numeric number_format", cd.categories.number_format)
    cd.categories = [dt.datetime(2020, 1, 2, 3), "x"]
    m.record("datetime are_dates", cd.categories.are_dates)
    m.record("datetime nf", cd.categories.number_format)
    cd.categories = [None, "a"]
    m.record("none label", cd.categories[0].label)
    m.record("none are_numeric", cd.categories.are_numeric)
    m.record("none numeric_str_val", cd.categories[0].numeric_str_val())
    cd.categories = [True, 1]
    m.record("bool numeric", cd.categories.are_numeric)
    cd.categories = [fractions.Fraction(1, 2)]
    m.record("fraction numeric", cd.categories.are_numeric)
    for label, nf in (("none", None), ("zero", 0), ("text", "@")):
        cats = data.Categories()
        cats.number_format = nf
        cats.add_category("a")
        m.record(f"explicit {label}", cats.number_format)
    empty = data.Categories()
    m.record("empty are_dates", empty.are_dates)
    m.record("empty are_numeric", empty.are_numeric)
    m.record("empty number_format", empty.number_format)
    m.record("empty depth", empty.depth)
    m.record("empty leaf_count", empty.leaf_count)
    m.record("empty levels", list(empty.levels))
    return 0


@scenario
def scn_categories_hierarchy(m, out):
    data, _ = mods(m)
    cd = multi_level(data)
    cats = cd.categories
    m.record("len", len(cats))
    m.record("depth", cats.depth)
    m.record("leaf_count", cats.leaf_count)
    m.record("levels", list(cats.levels))
    m.record("are_dates", cats.are_dates)
    m.record("are_numeric", cats.are_numeric)
    m.record("number_format", cats.number_format)
    m.record("categories_ref", cd.categories_ref)
    for i, cat in enumerate(cats):
        m.record(f"[{i}] label", cat.label)
        m.record(f"[{i}] idx", cat.idx)
        m.record(f"[{i}] depth", cat.depth)
        m.record(f"[{i}] leaf_count", cat.leaf_count)
        m.record(
            f"[{i}] subs",
            [(s.label, s.idx, s.depth, s.leaf_count) for s in cat.sub_categories],
        )
        m.record(f"[{i}] index", [cat.index(s) for s in cat.sub_categories])
        m.record(f"cats.index [{i}]", cats.index(cat))
        m.attempt(f"[{i}] index foreign", cat.index, cats[0])
    m.attempt("cats.index foreign", cats.index, cats[0].sub_categories[0])
    m.attempt("cats.index object", cats.index, object())
    m.record(
        "sub_categories is stored list",
        cats[0].sub_categories is cats[0].sub_categories,
    )
    m.record("sub_categories class", type(cats[0].sub_categories))
    cats[0].sub_categories.append("raw")
    m.record("sub_categories append visible", len(cats[0].sub_categories))
    m.attempt("depth with a raw sub-category", getattr, cats[0], "depth")
    cats[0].sub_categories.pop()
    deeper = cats[0].sub_categories[0].add_sub_category("deep")
    m.record("deep class", type(deeper))
    m.attempt("uneven depth", getattr, cats, "depth")
    m.attempt("uneven category depth", getattr, cats[0], "depth")
    m.attempt("uneven levels", lambda: list(cats.levels))
    m.attempt("uneven leaf_count", getattr, cats, "leaf_count")
    m.attempt("uneven number_format", getattr, cats, "number_format")
    m.attempt("uneven are_dates", getattr, cats, "are_dates")
    m.attempt("uneven are_numeric", getattr, cats, "are_numeric")
    m.attempt("uneven categories_ref", getattr, cd, "categories_ref")
    m.attempt("uneven idx", getattr, cats[0], "idx")
    m.record("uneven deep idx", deeper.idx)
    three = data.CategoryChartData()
    for a in ("A", "B"):
        top = three.add_category(a)
        for b in ("x", "y"):
            mid = top.add_sub_category(a + b)
            mid.add_sub_category(a + b + "1")
            mid.add_sub_category(a + b + "2")
    m.record("three depth", three.categories.depth)
    m.record("three levels", list(three.categories.levels))
    m.record("three leaf_count", three.categories.leaf_count)
    m.record("three ref", three.categories_ref)
    levels = three.categories.levels
    m.record("levels is its own iterator", iter(levels) is levels)
    m.record("levels first", next(levels))
    m.record("levels rest", list(levels))
    m.record("levels exhausted", list(levels))
    m.attempt("levels next after exhaustion", next, levels)
    sub = three.categories[0].sub_categories[1]
    m.record("sub idx", sub.idx)
    m.record("sub depth", sub.depth)
    m.record("sub numeric_str_val", sub.numeric_str_val())
    m.record("sub label", sub.label)
    return three.categories.leaf_count


@scenario
def scn_category_numeric_str_val(m, out):
    data, _ = mods(m)
    for label in (
        "text",
        "",
        None,
        0,
        7,
        -3,
        2.5,
        1e20,
        float("inf"),
        True,
        decimal.Decimal("1.50"),
        fractions.Fraction(1, 3),
        dt.date(1899, 12, 31),
        dt.date(1900, 1, 1),
        dt.date(1900, 2, 28),
        dt.date(1900, 3, 1),
        dt.date(2020, 2, 29),
        dt.date(1904, 1, 1),
        dt.date(1903, 12, 31),
        dt.datetime(2020, 1, 2, 23, 59, 59),
        dt.date.min,
        dt.date.max,
        b"bytes",
        (1, 2),
    ):
        cat = data.Category(label, None)
        m.attempt(f"{label!r} label", getattr, cat, "label")
        m.attempt(f"{label!r} numeric_str_val", cat.numeric_str_val)
        m.attempt(f"{label!r} numeric_str_val(True)", cat.numeric_str_val, True)
        m.attempt(
            f"{label!r} numeric_str_val(date_1904=False)",
            cat.numeric_str_val,
            date_1904=False,
        )
        m.attempt(f"{label!r} _excel_date_number", cat._excel_date_number, False)
        m.attempt(f"{label!r} _excel_date_number 1904", cat._excel_date_number, True)
    cat = data.Category(dt.date(2020, 1, 1), None)
    m.attempt("numeric_str_val(1, 2)", cat.numeric_str_val, 1, 2)
    m.attempt("numeric_str_val(x=1)", cat.numeric_str_val, x=1)
    m.attempt("numeric_str_val(0)", cat.numeric_str_val, 0)
    m.attempt("numeric_str_val('')", cat.numeric_str_val, "")
    m.attempt("numeric_str_val(None)", cat.numeric_str_val, None)
    m.attempt("numeric_str_val(1)", cat.numeric_str_val, 1)
    return 0


@scenario
def scn_chart_data_xy_bubble(m, out):
    data, _ = mods(m)
    xy = data.XyChartData(number_format="0.00")
    s1 = xy.add_series("first")
    m.record("series class", type(s1))
    m.record("name", s1.name)
    m.record("number_format", s1.number_format)
    p = s1.add_data_point(1, 2)
    m.record("point class", type(p))
    m.record("x y", (p.x, p.y))
    m.record("point nf", p.number_format)
    s1.add_data_point(3, 4, "0%")
    s1.add_data_point(5.5, None)
    m.record("x_values", s1.x_values)
    m.record("y_values", s1.y_values)
    m.record("point nf custom", s1[1].number_format)
    s2 = xy.add_series("second", number_format="0")
    s2.add_data_point(10, 20)
    s3 = xy.add_series(None)
    s3.add_data_point(0, 0)
    s3.add_data_point(1, 1)
    m.record("s3 name", s3.name)
    for s in xy:
        m.record(
            f"{s.name!r} refs",
            (
                s.index,
                s.data_point_offset,
                s.name_ref,
                s.x_values_ref,
                s.y_values_ref,
                len(s),
            ),
        )
    m.record("chart x_values_ref", xy.x_values_ref(s2))
    m.record("chart y_values_ref", xy.y_values_ref(s2))
    m.record("chart series_name_ref", xy.series_name_ref(s2))
    m.attempt(
        "chart x_values_ref foreign",
        xy.x_values_ref,
        data.XySeriesData(None, "x", None),
    )
    m.attempt("bubble_sizes_ref on xy", getattr, xy, "bubble_sizes_ref")
    m.attempt("categories on xy", getattr, xy, "categories")
    m.attempt("categories_ref on xy", getattr, xy, "categories_ref")
    m.attempt("add_data_point(1)", s1.add_data_point, 1)
    m.attempt("add_data_point(1, 2, 3, 4)", s1.add_data_point, 1, 2, 3, 4)
    m.attempt("add_series()", xy.add_series)
    m.attempt("add_series('a', 'b', 'c')", xy.add_series, "a", "b", "c")
    m.attempt("p.x assign", setattr, p, "x", 1)
    m.attempt("values on xy series", getattr, s1, "values")
    m.attempt("bubble_sizes on xy series", getattr, s1, "bubble_sizes")
    bubble = data.BubbleChartData()
    b1 = bubble.add_series("bubbles", "0.0")
    m.record("bubble series class", type(b1))
    bp = b1.add_data_point(1, 2, 30)
    m.record("bubble point class", type(bp))
    m.record("bubble point", (bp.x, bp.y, bp.bubble_size, bp.number_format))
    b1.add_data_point(4, 5, 60, "0%")
    m.record("bubble sizes", b1.bubble_sizes)
    m.record("bubble x", b1.x_values)
    m.record("bubble point is xy point", isinstance(bp, data.XyDataPoint))
    b2 = bubble.add_series("more")
    b2.add_data_point(7, 8, 9)
    for s in bubble:
        m.record(
            f"{s.name!r} bubble refs",
            (s.name_ref, s.x_values_ref, s.y_values_ref, s.bubble_sizes_ref),
        )
    m.record("chart bubble_sizes_ref", bubble.bubble_sizes_ref(b2))
    m.attempt("bubble add_data_point(1, 2)", b1.add_data_point, 1, 2)
    m.attempt("bubble add_series()", bubble.add_series)
    m.attempt("bp.bubble_size assign", setattr, bp, "bubble_size", 1)
    m.attempt(
        "xy add_data_point on bubble (x, y, size, nf, extra)",
        b1.add_data_point,
        1,
        2,
        3,
        4,
        5,
    )
    return len(xy) + len(bubble)


def workbook(m, label, chart_data):
    return m.attempt_workbook(label, lambda: chart_data.xlsx_blob)


def refs(m, label, chart_data, layout):
    writer = chart_data._workbook_writer
    m.attempt(
        f"{label} categories_ref", lambda: chart_data.categories_ref
    ) if layout == "category" else None
    for i, s in enumerate(chart_data):
        m.attempt(f"{label} [{i}] name_ref", lambda s=s: chart_data.series_name_ref(s))
        if layout == "category":
            m.attempt(f"{label} [{i}] values_ref", lambda s=s: chart_data.values_ref(s))
        else:
            m.attempt(
                f"{label} [{i}] x_values_ref", lambda s=s: chart_data.x_values_ref(s)
            )
            m.attempt(
                f"{label} [{i}] y_values_ref", lambda s=s: chart_data.y_values_ref(s)
            )
        if layout == "bubble":
            m.attempt(
                f"{label} [{i}] bubble_sizes_ref",
                lambda s=s: chart_data.bubble_sizes_ref(s),
            )
    m.record(f"{label} writer is cached", writer is chart_data._workbook_writer)


@scenario
def scn_empty_missing_duplicate_uneven(m, out):
    data, _xlsx = mods(m)
    cases = {}
    cases["nothing"] = data.CategoryChartData()
    cases["categories only"] = build_category(data)
    cases["series without categories"] = build_category(
        data, categories=(), series=[("S1", (1, 2, 3)), ("S2", ())]
    )
    cases["empty series"] = build_category(data, series=[("S1", ()), ("S2", ())])
    cases["missing values"] = build_category(
        data, series=[("S1", (1, None, 3)), ("S2", (None, None, None)), ("S3", (1,))]
    )
    cases["series longer than categories"] = build_category(
        data, series=[("S1", (1, 2, 3, 4, 5)), ("S2", (1,))]
    )
    cases["duplicate labels"] = build_category(
        data,
        categories=("a", "a", "b", "a"),
        series=[("S", (1, 2, 3, 4)), ("S", (5, 6, 7, 8))],
    )
    cases["unnamed series"] = build_category(
        data, series=[(None, (1, 2, 3)), ("", (4, 5, 6))]
    )
    cases["unlabelled categories"] = build_category(
        data, categories=(None, "", "b"), series=[("S", (1, 2, 3))]
    )
    cd = multi_level(data)
    cases["multi level"] = cd
    uneven = data.CategoryChartData()
    uneven.add_category("A").add_sub_category("a1")
    uneven.add_category("B")
    uneven.add_series("S1", (1, 2))
    cases["non-uniform depth"] = uneven
    deep = data.CategoryChartData()
    top = deep.add_category("T")
    top.add_sub_category("x").add_sub_category("x1")
    top.add_sub_category("y").add_sub_category("y1")
    deep.add_category("U").add_sub_category("z").add_sub_category("z1")
    deep.add_series("S1", (1, 2, 3))
    deep.add_series("S2", (4, 5, 6))
    cases["three levels"] = deep
    for label, chart in cases.items():
        workbook(m, label, chart)
        refs(m, label, chart, "category")
    xy = data.XyChartData()
    cases_xy = {"xy nothing": xy}
    xy2 = data.XyChartData()
    xy2.add_series("empty")
    s = xy2.add_series("full")
    for x in range(3):
        s.add_data_point(x, x * x)
    s.add_data_point(None, None)
    xy2.add_series("dup").add_data_point(1, 1)
    xy2.add_series("dup").add_data_point(1, 1)
    cases_xy["xy mixed"] = xy2
    for label, chart in cases_xy.items():
        workbook(m, label, chart)
        refs(m, label, chart, "xy")
    bubble = data.BubbleChartData()
    bubble.add_series("none")
    bs = bubble.add_series("some")
    bs.add_data_point(1, 2, 3)
    bs.add_data_point(None, 5, None)
    bubble.add_series("dup").add_data_point(4, 5, 6)
    workbook(m, "bubble", bubble)
    refs(m, "bubble", bubble, "bubble")
    workbook(m, "bubble nothing", data.BubbleChartData())
    return len(cases)


@scenario
def scn_dates_datetimes_formats(m, out):
    data, _xlsx = mods(m)
    d = dt.date
    cases = {}
    cases["dates"] = build_category(
        data,
        categories=[
            d(2020, 1, 2),
            d(1900, 2, 28),
            d(1900, 3, 1),
            d(1899, 12, 31),
            d(1904, 1, 1),
        ],
        series=[("S", (1, 2, 3, 4, 5))],
    )
    cases["datetimes"] = build_category(
        data,
        categories=[
            dt.datetime(1900, 1, 1, 12),
            dt.datetime(1899, 12, 30, 6),
            dt.datetime(2024, 2, 29, 23, 59, 59, 999999),
            dt.datetime(2020, 1, 1),
        ],
        series=[("S", (1, 2, 3, 4))],
    )
    cases["date values"] = build_category(
        data,
        series=[
            (
                "dates",
                (
                    d(2001, 1, 1),
                    dt.datetime(1900, 1, 1),
                    dt.datetime(2020, 6, 1, 13, 14, 15),
                ),
            ),
            (
                "times",
                (dt.time(6, 0, 0, 500000), dt.time(0, 0), dt.time(23, 59, 59, 999999)),
            ),
            (
                "deltas",
                (
                    dt.timedelta(days=70, seconds=3600),
                    dt.timedelta(-1, 43200),
                    dt.timedelta(0),
                ),
            ),
        ],
    )
    cases["date series names"] = build_category(
        data,
        series=[
            (dt.datetime(2020, 1, 1, 12, 30), (1, 2, 3)),
            (d(2020, 1, 2), (4, 5, 6)),
            (dt.time(1, 2), (7, 8, 9)),
        ],
    )
    explicit = build_category(
        data, categories=[d(2020, 1, 2), d(2020, 1, 3)], series=[("S", (1, 2))]
    )
    explicit.categories.number_format = "dd/mm/yyyy"
    cases["explicit date format"] = explicit
    cases["date format none"] = build_category(
        data, categories=[d(2020, 1, 2)], series=[("S", (1,))]
    )
    cases["date format none"].categories.number_format = None
    cases["number categories"] = build_category(
        data, categories=[1, 2.5, 3], series=[("S", (1, 2, 3))]
    )
    cases["mixed categories"] = build_category(
        data, categories=[d(2020, 1, 2), "text", 3], series=[("S", (1, 2, 3))]
    )
    formats = data.CategoryChartData(number_format="0.0%")
    formats.categories = ["a", "b"]
    formats.add_series("inherit", (0.1, 0.25))
    formats.add_series("zero", (1, 2), number_format="0")
    formats.add_series("general", (1, 2), number_format="General")
    formats.add_series("int14", (40000, 40001), number_format=14)
    formats.add_series("str14", (1, 2), number_format="14")
    formats.add_series("int0", (1, 2), number_format=0)
    formats.add_series("quoted", (1, 2), number_format='"$"#,##0.00;[Red]-"$"#,##0.00')
    formats.add_series("amp", (1, 2), number_format='0 "<&>"')
    formats.add_series("dup", (3, 4), number_format="0.0%")
    formats.add_series("float", (3, 4), number_format=2.0)
    formats.add_series("bool", (3, 4), number_format=True)
    formats.add_series("large", (3, 4), number_format=40)
    formats.add_series("empty", (3, 4), number_format="")
    cases["number formats"] = formats
    point_formats = build_category(data, series=[("S", (1, 2, 3))])
    point_formats[0].add_data_point(4, "0.000")
    cases["data point format ignored"] = point_formats
    for label, number_format in (
        ("chart nf none", None),
        ("chart nf int", 3),
        ("chart nf float", 3.5),
        ("chart nf text", "#,##0"),
        ("chart nf object", object()),
    ):
        cd = data.CategoryChartData(number_format=number_format)
        cd.categories = ["a"]
        cd.add_series("S", (1,))
        cases[label] = cd
    huge = build_category(data, series=[("S", (1, 2, 3))], number_format=2**70)
    m.attempt("huge number format", lambda: type(huge.xlsx_blob))
    bad = build_category(data, series=[("S", (1, 2, 3))])
    bad.add_series("none format", (1,), number_format=None)
    cases["series nf unset inherits"] = bad
    for label, chart in cases.items():
        workbook(m, label, chart)
        m.attempt(
            f"{label} categories number_format",
            lambda c=chart: c.categories.number_format,
        )
        m.attempt(
            f"{label} series number_formats",
            lambda c=chart: [s.number_format for s in c],
        )
    xy = data.XyChartData(number_format="0.00")
    s1 = xy.add_series("a", number_format="0%")
    s1.add_data_point(0.25, 0.5)
    s1.add_data_point(dt.date(2020, 1, 1), dt.datetime(2020, 1, 1, 12))
    s2 = xy.add_series("b")
    s2.add_data_point(dt.time(5), dt.timedelta(1))
    workbook(m, "xy formats", xy)
    bubble = data.BubbleChartData(number_format=14)
    b = bubble.add_series("b", "0.0")
    b.add_data_point(dt.date(2020, 2, 2), 5, 6)
    workbook(m, "bubble formats", bubble)
    xy_bad = data.XyChartData(number_format=None)
    xy_bad.add_series("s").add_data_point(1, 2)
    workbook(m, "xy format none", xy_bad)
    return len(cases)


@scenario
def scn_columns_past_z(m, out):
    data, xlsx = mods(m)
    writer = xlsx.CategoryWorkbookWriter
    for n in (
        0,
        1,
        2,
        25,
        26,
        27,
        28,
        51,
        52,
        53,
        78,
        676,
        677,
        702,
        703,
        704,
        728,
        16383,
        16384,
        16385,
        30433,
        -1,
        -16384,
        2**31,
        2**70,
        -(2**70),
        1.0,
        1.5,
        True,
        "1",
        None,
    ):
        m.attempt(f"_column_reference({n!r})", writer._column_reference, n)
    for count in (1, 25, 26, 27, 30, 52, 53, 100, 703, 704):
        cd = build_category(
            data,
            categories=("a", "b"),
            series=[(f"S{i}", (i, i + 0.5)) for i in range(count)],
        )
        workbook(m, f"{count} series", cd)
        m.record(
            f"{count} refs",
            [(cd.series_name_ref(s), cd.values_ref(s)) for s in (cd[0], cd[-1])],
        )
    deep = multi_level(data)
    for i in range(30):
        deep.add_series(f"extra{i}", (i, i, i))
    workbook(m, "multi level wide", deep)
    m.record(
        "multi level refs",
        [(deep.series_name_ref(s), deep.values_ref(s)) for s in (deep[0], deep[-1])],
    )
    m.record("multi level categories_ref", deep.categories_ref)
    wide = data.CategoryChartData()
    wide.categories = ["a"]
    for i in range(16384):
        wide.add_series(f"S{i}", (i,))
    m.attempt("16384 series blob", lambda: type(wide.xlsx_blob))
    m.attempt("16384 series last ref", lambda: wide.values_ref(wide[-1]))
    wide.add_series("one too many", (1,))
    m.attempt("16385 series last ref", lambda: wide.values_ref(wide[-1]))
    m.attempt("16385 series blob", lambda: type(wide.xlsx_blob))
    levels = data.CategoryChartData()
    cat = levels.add_category("t")
    for depth in range(27):
        cat = cat.add_sub_category(f"d{depth}")
    levels.add_series("S", (1,))
    m.attempt("depth 28 categories_ref", getattr, levels, "categories_ref")
    m.attempt("depth 28 values_ref", levels.values_ref, levels[0])
    m.attempt("depth 28 blob", lambda: type(levels.xlsx_blob))
    many = data.XyChartData()
    for i in range(40):
        many.add_series(f"S{i}").add_data_point(i, i)
    workbook(m, "xy many", many)
    m.record("xy refs", [many.y_values_ref(s) for s in (many[0], many[-1])])
    return 0


class Float:
    def __init__(self, value):
        self.value = value

    def __float__(self):
        return self.value


class FloatError:
    def __float__(self):
        raise ZeroDivisionError("no float")


class FloatValueError:
    def __float__(self):
        raise ValueError("not a float")


class FloatTypeError:
    def __float__(self):
        raise TypeError("float() is not for this")


class Plain:
    pass


class Text(str):
    pass


class Number(int):
    pass


class Real(float):
    pass


class Moment(dt.datetime):
    pass


class Day(dt.date):
    pass


class Span(dt.timedelta):
    pass


class Rational(fractions.Fraction):
    pass


class Money(decimal.Decimal):
    pass


class StrAndLen:
    def __float__(self):
        raise ValueError("no")

    def __len__(self):
        return 3

    def __str__(self):
        return "strlen"


TRICKY = [
    "=SUM(B2:B3)",
    "{=SUM(B2:B3)}",
    "=FILTER(B2:B3,B2:B3>0)",
    "=SINGLE(A1)",
    "={1,2}",
    "=",
    "http://example.com/a b#frag",
    "https://x.com/%20already",
    "mailto:someone@example.com",
    "internal:Sheet1!A1",
    "external:c:/temp/x y.xlsx#Sheet2!A1",
    "file:///c:/dir/x y.txt",
    "ftp://f.example/[x]",
    "",
    " lead",
    "trail ",
    "<r>raw</r>",
    'a&b<c>"q"',
    "ctrl\x01\x1f",
    "_x0041_ literal",
    "line\nbreak",
    "naïve 漢字 \U0001f600",
    "HTTP://upper.case",
    "{=unterminated",
    "x" * 40000,
    "http://" + "u" * 2100,
    "file://a",
    "1.5",
    "True",
    "-0",
]


@scenario
def scn_strings_formula_and_url_dispatch(m, out):
    data, _xlsx = mods(m)
    for index in range(0, len(TRICKY), 6):
        chunk = TRICKY[index : index + 6]
        cd = data.CategoryChartData()
        cd.categories = [f"c{i}" for i in range(len(chunk))]
        cd.add_series("tricky", chunk)
        cd.add_series(chunk[0], list(range(len(chunk))))
        workbook(m, f"values {index}", cd)
        labelled = data.CategoryChartData()
        labelled.categories = chunk
        labelled.add_series(chunk[-1], list(range(len(chunk))))
        workbook(m, f"labels {index}", labelled)
    for text in TRICKY:
        cd = data.CategoryChartData()
        cd.categories = ["x"]
        cd.add_series(text, (1,))
        m.attempt(f"series name {text[:30]!r}", lambda c=cd: type(c.xlsx_blob))
    for text in (
        "=NAME()",
        "http://series.example/name",
        "internal:Sheet1!B1",
        "mailto:n@x.com",
    ):
        cd = data.CategoryChartData()
        cd.categories = ["a"]
        cd.add_series(text, (1.0,))
        workbook(m, f"name {text}", cd)
    for label, value in (
        ("None", None),
        ("True", True),
        ("False", False),
        ("int", 3),
        ("neg int", -3),
        ("big int", 2**60),
        ("huge int", 10**400),
        ("float", 2.5),
        ("tiny float", 1e-300),
        ("big float", 1.7976931348623157e308),
        ("nan", float("nan")),
        ("inf", float("inf")),
        ("-inf", float("-inf")),
        ("neg zero", -0.0),
        ("Decimal", decimal.Decimal("1.2500")),
        ("Decimal int", decimal.Decimal("100.00")),
        ("Decimal exp", decimal.Decimal("1E+2")),
        ("Decimal neg zero", decimal.Decimal("-0.0")),
        ("Decimal tiny", decimal.Decimal("0E-10")),
        ("Decimal long", decimal.Decimal("0.1000000000000000055511151231257827")),
        ("Decimal round", decimal.Decimal("9999999999999999.5")),
        ("Decimal nan", decimal.Decimal("NaN")),
        ("Decimal snan", decimal.Decimal("sNaN")),
        ("Decimal inf", decimal.Decimal("Infinity")),
        ("Decimal overflow", decimal.Decimal("1E+400")),
        ("Fraction", fractions.Fraction(1, 3)),
        ("Fraction huge", fractions.Fraction(10**400, 3)),
        ("Float object", Float(2.5)),
        ("Float nan object", Float(float("nan"))),
        ("float error", FloatError()),
        ("float value error", FloatValueError()),
        ("float type error", FloatTypeError()),
        ("plain object", Plain()),
        ("str and len", StrAndLen()),
        ("str subclass", Text("sub")),
        ("str subclass formula", Text("=1+1")),
        ("int subclass", Number(7)),
        ("float subclass", Real(0.5)),
        ("datetime subclass", Moment(2020, 1, 2, 3, 4, 5)),
        ("date subclass", Day(2020, 1, 2)),
        ("timedelta subclass", Span(days=3)),
        ("Fraction subclass", Rational(1, 7)),
        ("Decimal subclass", Money("2.50")),
        ("bytes", b"12"),
        ("bytes text", b"abc"),
        ("bytearray", bytearray(b"5")),
        ("complex", 1 + 2j),
        ("list", [1, 2]),
        ("tuple", (1,)),
        ("dict", {}),
        ("set", {1}),
        ("class", int),
        ("function", len),
        ("aware datetime", dt.datetime(2020, 1, 2, tzinfo=dt.timezone.utc)),
        ("aware time", dt.time(1, 2, tzinfo=dt.timezone(dt.timedelta(hours=2)))),
        ("min date", dt.date.min),
        ("max date", dt.date.max),
        ("min datetime", dt.datetime.min),
        ("max timedelta", dt.timedelta.max),
        ("min timedelta", dt.timedelta.min),
    ):
        for where in ("value", "name", "category"):
            cd = data.CategoryChartData()
            cd.categories = [value] if where == "category" else ["x"]
            cd.add_series(
                value if where == "name" else "S",
                (value,) if where == "value" else (1,),
            )
            workbook(m, f"{label} as {where}", cd)
        xy = data.XyChartData()
        xy.add_series("S").add_data_point(value, value)
        workbook(m, f"{label} as xy", xy)
        bubble = data.BubbleChartData()
        bubble.add_series("S").add_data_point(1, 2, value)
        workbook(m, f"{label} as bubble size", bubble)
    return len(TRICKY)


@scenario
def scn_xlsx_blob_workbook_equal(m, out):
    data, xlsx = mods(m)
    cd = build_category(
        data,
        categories=("Jan", "Feb", "Mar", "Apr"),
        series=[
            (f"Series {i + 1}", [(i + 1) * 10 + j * 1.5 for j in range(4)])
            for i in range(3)
        ],
    )
    blob = workbook(m, "plain category", cd)
    m.record("blob is bytes", type(blob))
    m.record("blob zip magic", blob[:4])
    m.record("repeatable", cd.xlsx_blob[:4])
    workbook(m, "multi level", multi_level(data))
    dates = build_category(
        data,
        categories=[dt.date(2020, 1, i) for i in range(1, 6)],
        series=[("S", (1, 2, 3, 4, 5)), ("T", (5, 4, 3, 2, 1))],
        number_format="0.0",
    )
    workbook(m, "dates", dates)
    xy = data.XyChartData()
    for name in ("a", "b"):
        s = xy.add_series(name)
        for i in range(5):
            s.add_data_point(i, i * 2.5)
    workbook(m, "xy", xy)
    bubble = data.BubbleChartData()
    for name in ("a", "b"):
        s = bubble.add_series(name)
        for i in range(3):
            s.add_data_point(i, i * 2.5, i + 10)
    workbook(m, "bubble", bubble)
    chart_data = data.ChartData()
    chart_data.categories = ["x", "y"]
    chart_data.add_series("S", (1, 2))
    workbook(m, "ChartData alias", chart_data)
    w = xlsx.CategoryWorkbookWriter(cd)
    workbook_via_writer = m.attempt_workbook("writer.xlsx_blob", lambda: w.xlsx_blob)
    m.record("writer blob bytes", type(workbook_via_writer))
    m.record(
        "writer refs", (w.categories_ref, w.series_name_ref(cd[1]), w.values_ref(cd[1]))
    )
    m.record("writer attrs", sorted(vars(w)))
    m.record("writer chart data", w._chart_data is cd)
    m.attempt_workbook("xy writer", lambda: xlsx.XyWorkbookWriter(xy).xlsx_blob)
    m.attempt_workbook(
        "bubble writer", lambda: xlsx.BubbleWorkbookWriter(bubble).xlsx_blob
    )
    m.attempt(
        "xy writer on category data", lambda: type(xlsx.XyWorkbookWriter(cd).xlsx_blob)
    )
    m.attempt(
        "category writer on xy data",
        lambda: type(xlsx.CategoryWorkbookWriter(xy).xlsx_blob),
    )
    m.attempt("base writer blob", lambda: xlsx._BaseWorkbookWriter(cd).xlsx_blob)
    m.attempt(
        "base writer populate",
        xlsx._BaseWorkbookWriter(None)._populate_worksheet,
        None,
        None,
    )
    m.attempt("writer for None", lambda: xlsx.CategoryWorkbookWriter(None).xlsx_blob)
    m.attempt(
        "writer for object", lambda: xlsx.CategoryWorkbookWriter(object()).xlsx_blob
    )
    m.attempt("xy writer for None", lambda: xlsx.XyWorkbookWriter(None).xlsx_blob)
    m.attempt(
        "writer categories_ref for None",
        lambda: xlsx.CategoryWorkbookWriter(None).categories_ref,
    )
    m.attempt("base chart data writer", lambda: data._BaseChartData()._workbook_writer)
    m.attempt("base chart data blob", lambda: data._BaseChartData().xlsx_blob)
    m.attempt("base chart data name ref", data._BaseChartData().series_name_ref, None)
    m.attempt("base chart data x ref", data._BaseChartData().x_values_ref, None)
    m.attempt("base chart data y ref", data._BaseChartData().y_values_ref, None)
    return type(blob)


@scenario(owner="T26")
def scn_chart_data_xml_bytes(m, out):
    data, _xlsx = mods(m)
    seen = []

    class Writer:
        def __init__(self, chart_type, chart_data):
            seen.append((chart_type, chart_data))

        @property
        def xml(self):
            return "<c:chartSpace>é</c:chartSpace>"

    old = getattr(data, "ChartXmlWriter", MISSING)
    data.ChartXmlWriter = Writer
    try:
        cd = build_category(data, series=[("S", (1,))])
        m.record("xml_bytes", cd.xml_bytes("a chart type"))
        m.record("_xml", cd._xml(3))
        m.record("seen", [(t, d is cd) for t, d in seen])
        m.attempt("xml_bytes()", cd.xml_bytes)
        m.attempt("xml_bytes(1, 2)", cd.xml_bytes, 1, 2)
        xy = data.XyChartData()
        m.record("xy xml_bytes", xy.xml_bytes(None))
        m.record("xy seen", [d is xy for _, d in seen[2:]])
    finally:
        if old is MISSING:
            del data.ChartXmlWriter
        else:
            data.ChartXmlWriter = old
    return len(seen)


@scenario
def scn_chart_data_hooks(m, out):
    data, _xlsx = mods(m)
    calls = []

    class Cats(data.Categories):
        def add_category(self, label):
            calls.append(("add_category", label))
            return super().add_category(label)

    class MyData(data.CategoryChartData):
        def __init__(self):
            super().__init__("0.0")
            calls.append("init")

        def append(self, series):
            calls.append(("append", series.name))
            return super().append(series)

    md = MyData()
    md.categories = ["a", "b"]
    md.add_series("S", (1, 2))
    m.record("calls", calls)
    m.record("number_format", md.number_format)
    m.record("is chart data", isinstance(md, data.CategoryChartData))
    cats = Cats()
    cats.add_category("x")
    cats.add_category("y")
    m.record("category calls", calls[2:])
    m.record("len", len(cats))
    m.record("depth", cats.depth)

    class Points(data.CategoryDataPoint):
        def __init__(self, series_data, value, number_format):
            super().__init__(series_data, value * 2, number_format)

    s = data.CategorySeriesData(md, "own", None)
    m.record("series data class", type(s))
    p = Points(s, 21, "0")
    m.record("subclass point", (p.value, p.number_format))
    s.append(p)
    m.record("values", s.values)
    m.record("series index not in chart", s.index if False else "skipped")
    m.attempt("series index", getattr, s, "index")
    m.attempt("series name_ref", getattr, s, "name_ref")
    m.attempt("series values_ref", getattr, s, "values_ref")
    md.append(s)
    m.record("series index in chart", s.index)
    m.record("series name_ref in chart", s.name_ref)
    m.record("series values_ref in chart", s.values_ref)

    class Series(data.CategorySeriesData):
        @property
        def values(self):
            return [100, 200]

    ms = Series(md, "overridden", None)
    md.append(ms)
    m.record("overridden values in workbook", md.values_ref(ms))
    m.attempt_workbook("subclass workbook", lambda: md.xlsx_blob)
    m.attempt(
        "series from an unrelated chart data",
        lambda: data.CategorySeriesData(object(), "x", None).index,
    )
    m.attempt(
        "series with mock chart data",
        lambda: data.CategorySeriesData(Plain(), "x", None).data_point_offset,
    )
    m.record("cached writer", md._workbook_writer is md._workbook_writer)
    m.record("writer class", type(md._workbook_writer))
    m.record("xy writer class", type(data.XyChartData()._workbook_writer))
    m.record("bubble writer class", type(data.BubbleChartData()._workbook_writer))
    m.attempt("writer assign", setattr, md, "_workbook_writer", 1)
    return len(calls)


SHAPES = (
    ((), {}),
    ((1,), {}),
    ((1, 2), {}),
    ((1, 2, 3), {}),
    ((1, 2, 3, 4, 5), {}),
    ((), {"bad": 1}),
    ((1,), {"bad": 1}),
    ((1, 2, 3, 4, 5), {"bad": 1}),
    ((1,), {"number_format": 2, "name": 3, "series": 4, "label": 5, "value": 6}),
    ((), {"series": 1}),
    ((), {"name": 1, "number_format": 2}),
    ((1, 2, 3, 4, 5, 6, 7), {"zzz": 1}),
)
SKIP = {"xml_bytes", "_xml"}


def public_callables(obj):
    for name in dir(obj):
        if name in SKIP or (name.startswith("_") and name not in KEEP_PRIVATE):
            continue
        member = getattr(type(obj), name, None)
        if callable(member) and not isinstance(member, property):
            yield name


KEEP_PRIVATE = {"_column_reference", "_series_col_letter", "_excel_date_number"}


@scenario
def scn_chart_data_argument_errors(m, out):
    data, xlsx = mods(m)
    cd = build_category(data, series=[("S", (1, 2))])
    xy = data.XyChartData()
    xy.add_series("a").add_data_point(1, 2)
    bubble = data.BubbleChartData()
    bubble.add_series("b").add_data_point(1, 2, 3)
    cats = data.Categories()
    cat = cats.add_category("x")
    objects = {
        "category chart data": cd,
        "xy chart data": xy,
        "bubble chart data": bubble,
        "categories": cats,
        "category": cat,
        "category series": cd[0],
        "category point": cd[0][0],
        "xy series": xy[0],
        "xy point": xy[0][0],
        "bubble series": bubble[0],
        "bubble point": bubble[0][0],
        "category writer": xlsx.CategoryWorkbookWriter(cd),
        "xy writer": xlsx.XyWorkbookWriter(xy),
        "bubble writer": xlsx.BubbleWorkbookWriter(bubble),
        "base writer": xlsx._BaseWorkbookWriter(cd),
    }
    base_writer = objects["base writer"]
    for args, kwargs in SHAPES:
        m.attempt(
            f"base writer._populate_worksheet{args}{kwargs}",
            lambda a=args, k=kwargs: base_writer._populate_worksheet(*a, **k),
        )
    for label, obj in objects.items():
        for name in public_callables(obj):
            for args, kwargs in SHAPES:
                m.attempt(
                    f"{label}.{name}{args}{kwargs}",
                    lambda o=obj, n=name, a=args, k=kwargs: getattr(o, n)(*a, **k),
                )
    for name in (
        "_BaseChartData",
        "CategoryChartData",
        "XyChartData",
        "BubbleChartData",
        "Categories",
        "Category",
        "_BaseSeriesData",
        "CategorySeriesData",
        "XySeriesData",
        "BubbleSeriesData",
        "_BaseDataPoint",
        "CategoryDataPoint",
        "XyDataPoint",
        "BubbleDataPoint",
    ):
        for args, kwargs in SHAPES:
            m.attempt(
                f"{name}{args}{kwargs}",
                lambda n=name, a=args, k=kwargs: getattr(data, n)(*a, **k),
            )
    for name in (
        "_BaseWorkbookWriter",
        "CategoryWorkbookWriter",
        "XyWorkbookWriter",
        "BubbleWorkbookWriter",
    ):
        for args, kwargs in SHAPES:
            m.attempt(
                f"{name}{args}{kwargs}",
                lambda n=name, a=args, k=kwargs: getattr(xlsx, n)(*a, **k),
            )
    m.attempt(
        "_column_reference(1, 2)", xlsx.CategoryWorkbookWriter._column_reference, 1, 2
    )
    m.attempt("_column_reference()", xlsx.CategoryWorkbookWriter._column_reference)
    m.attempt(
        "_column_reference(column_number=3)",
        xlsx.CategoryWorkbookWriter._column_reference,
        column_number=3,
    )
    m.attempt(
        "_column_reference(x=3)", xlsx.CategoryWorkbookWriter._column_reference, x=3
    )
    return len(objects)


def failing(data, values, more=()):
    cd = data.CategoryChartData()
    cd.categories = ["a", "b"]
    cd.add_series("s", values)
    for extra in more:
        cd.append(extra)
    return cd


@scenario
def scn_workbook_failure_precedence(m, out):
    data, _xlsx = mods(m)
    nan = float("nan")
    m.attempt("nan then a None series", lambda: failing(data, [nan], [None]).xlsx_blob)
    m.attempt("bytes then nan", lambda: failing(data, [b"abc", nan]).xlsx_blob)
    m.attempt(
        "bytearray then nan", lambda: failing(data, [bytearray(b"abc"), nan]).xlsx_blob
    )
    m.attempt("bytes alone", lambda: failing(data, [b"abc"]).xlsx_blob)
    m.attempt("nan then bytes", lambda: failing(data, [nan, b"abc"]).xlsx_blob)
    m.attempt(
        "a series without values after nan",
        lambda: failing(data, [nan], [object()]).xlsx_blob,
    )
    m.attempt("a None series alone", lambda: failing(data, [1], [None]).xlsx_blob)
    m.attempt("surrogate then nan", lambda: failing(data, [chr(0xD800), nan]).xlsx_blob)
    m.attempt("nan then surrogate", lambda: failing(data, [nan, chr(0xD800)]).xlsx_blob)
    m.attempt(
        "surrogate then bytes",
        lambda: type(failing(data, [chr(0xD800), b"abc"]).xlsx_blob),
    )

    class NoValues(data.CategorySeriesData):
        @property
        def values(self):
            raise RuntimeError("values read")

    def later_series_raises():
        cd = failing(data, [nan])
        cd.append(NoValues(cd, "later", None))
        return cd.xlsx_blob

    m.attempt("nan then a series whose values raise", later_series_raises)

    def earlier_series_raises():
        cd = data.CategoryChartData()
        cd.categories = ["a"]
        cd.append(NoValues(cd, "first", None))
        cd.add_series("second", [nan])
        return cd.xlsx_blob

    m.attempt("values raise before nan", earlier_series_raises)

    class Opaque:
        def __float__(self):
            raise ValueError("no")

        def __len__(self):
            return 3

    m.attempt("opaque then nan", lambda: failing(data, [Opaque(), nan]).xlsx_blob)
    m.attempt("nan then opaque", lambda: failing(data, [nan, Opaque()]).xlsx_blob)
    m.attempt("opaque alone", lambda: failing(data, [Opaque()]).xlsx_blob)
    m.attempt(
        "float error then bytes", lambda: failing(data, [FloatError(), b"x"]).xlsx_blob
    )
    bad_format = failing(data, [b"abc"])
    bad_format.add_series("f", [1], number_format=None)
    m.attempt("bytes with an invalid number format", lambda: bad_format.xlsx_blob)
    xy = data.XyChartData()
    s = xy.add_series("s")
    s.add_data_point(b"abc", float("nan"))
    m.attempt("xy bytes then nan", lambda: xy.xlsx_blob)
    xy2 = data.XyChartData()
    xy2.add_series("first").add_data_point(float("nan"), 1)
    xy2.append(None)
    m.attempt("xy nan then a None series", lambda: xy2.xlsx_blob)
    bubble = data.BubbleChartData()
    b = bubble.add_series("s")
    b.add_data_point(1, b"abc", float("nan"))
    m.attempt("bubble bytes then nan", lambda: bubble.xlsx_blob)
    bubble2 = data.BubbleChartData()
    bubble2.add_series("first").add_data_point(1, 2, float("nan"))
    bubble2.append(None)
    m.attempt("bubble nan then a None series", lambda: bubble2.xlsx_blob)
    return 0


ROUNDINGS = (
    decimal.ROUND_UP,
    decimal.ROUND_DOWN,
    decimal.ROUND_CEILING,
    decimal.ROUND_FLOOR,
    decimal.ROUND_HALF_UP,
    decimal.ROUND_HALF_DOWN,
    decimal.ROUND_HALF_EVEN,
    decimal.ROUND_05UP,
)
DECIMALS = (
    "0.12345678901234567",
    "-0.12345678901234567",
    "9999999999999999.5",
    "1.00000000000000005",
    "123456789012345678",
    "0.0000000000000000125",
    "100.00",
    "1E+2",
    "2.50",
    "-0.0",
    "0E-10",
    "12345678901234.5678901",
)
MARKS = (
    0x345,
    0x24B6,
    0x2160,
    0xB2,
    0x660,
    0xAA,
    0x2B0,
    0x903,
    0x300,
    0x200D,
    0x2070,
    0xBD,
    0x3007,
    0x16EE,
    0x1F150,
    0x1D7CE,
    0x5D0,
    0x61,
    0x5F,
    0x30,
    0xFF21,
    0x2160,
    0x3021,
    0x0BF0,
)


@scenario
def scn_workbook_decimal_context_and_word_characters(m, out):
    data, _xlsx = mods(m)

    def with_value(value):
        cd = data.CategoryChartData()
        cd.categories = ["a"]
        cd.add_series("s", [value])
        return cd

    for rounding in ROUNDINGS:
        for text in DECIMALS:
            with decimal.localcontext() as ctx:
                ctx.rounding = rounding
                m.attempt_workbook(
                    f"{rounding} {text}",
                    lambda t=text: with_value(decimal.Decimal(t)).xlsx_blob,
                )
    for prec in (1, 5, 28, 60):
        with decimal.localcontext() as ctx:
            ctx.prec = prec
            ctx.rounding = decimal.ROUND_DOWN
            m.attempt_workbook(
                f"prec {prec}",
                lambda: with_value(decimal.Decimal("0.12345678901234567")).xlsx_blob,
            )
    with decimal.localcontext() as ctx:
        ctx.traps[decimal.InvalidOperation] = False
        m.attempt_workbook(
            "no traps", lambda: with_value(decimal.Decimal("1.5")).xlsx_blob
        )
    for code in MARKS:
        ch = chr(code)
        for label, formula in (
            ("before", "=" + ch + "FILTER(A1:A2)"),
            ("single", "=" + ch + "SINGLE(A1)"),
            ("after sum", "=SUM(" + ch + "FILTER(A1:A2))"),
            ("spaced", "= " + ch + " UNIQUE(A1:A2)"),
            ("name", "=" + ch + "XLOOKUP(1,A1:A2,B1:B2)"),
        ):
            m.attempt_workbook(
                f"{code:#x} {label}", lambda f=formula: with_value(f).xlsx_blob
            )
        for label, link in (
            ("drive", "external:" + ch + ":/dir/file.xlsx"),
            ("file", "file://" + ch + ":/dir/file.xlsx"),
            ("relative", "file://" + ch + "x/dir/file.xlsx"),
        ):
            m.attempt_workbook(
                f"{code:#x} {label}", lambda v=link: with_value(v).xlsx_blob
            )
    return 0


@scenario
def scn_category_index_on_the_instance(m, out):
    """`idx` calls whatever `index` the parent holds, an instance attribute included."""
    data = m.imp("chart.data")

    def tree():
        cats = data.Categories()
        top = cats.add_category("top")
        return cats, top, top.add_sub_category("a"), top.add_sub_category("b")

    cats, top, a, b = tree()
    top.index = lambda child: 40
    m.attempt("parent instance index", lambda: [a.idx, b.idx])
    cats, top, a, b = tree()
    cats.index = lambda category: 7
    m.attempt("categories instance index", lambda: [top.idx, a.idx, b.idx])
    cats, top, a, b = tree()
    m.record("untouched", [top.idx, a.idx, b.idx])
    return 1
