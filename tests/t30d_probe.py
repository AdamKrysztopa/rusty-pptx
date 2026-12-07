"""What one library shows of the classes T30d changed, as JSON in the file OUT; the child of
tests/test_t30d_classes.py, run as `t30d_probe.py LIBRARY MODE OUT`.

`protocols`: object construction, instance dictionaries, copies, pickles and subclasses.
`memory`: bytes retained per instance and per item of a growing chart.
`recursion`: the first depth at which `len`, `bool` and iteration raise RecursionError.
`docs`: `__doc__` of every row of contracts/docstrings.json.
"""

from __future__ import annotations

import copy
import functools
import gc
import importlib
import inspect
import json
import pathlib
import pickle
import re
import sys
import tracemalloc
import weakref

TESTS = pathlib.Path(__file__).resolve().parent
DECK = str(TESTS / "corpus" / "upstream" / "cht-charts.pptx")
DOCSTRINGS = TESTS.parent / "contracts" / "docstrings.json"
LIMIT = 90
INSTANCES = 2000
ITEMS = 20000


class Library:
    def __init__(self, root: str):
        self.root = root
        self.data = self.module("chart.data")
        self.xlsx = self.module("chart.xlsx")
        self.ser = self.module("opc.serialized")
        self.pkg = self.module("opc.package")

    def module(self, name):
        return importlib.import_module(f"{self.root}.{name}")

    def element(self):
        ns = self.module("oxml.ns")
        return self.module("oxml").parse_xml(f"<c:ser {ns.nsdecls('c')}/>")

    def used_rels(self):
        rels = self.pkg._Relationships("/ppt")
        rels.get_or_add_ext_rel("t", "u")
        return rels

    def cases(self) -> dict:
        data, xlsx, ser = self.data, self.xlsx, self.ser
        series = self.module("chart.series")
        element = self.element()
        cases = {
            "Category": (data.Category, ("x", None)),
            "_BaseDataPoint": (data._BaseDataPoint, (None, None)),
            "CategoryDataPoint": (data.CategoryDataPoint, (None, 1, None)),
            "XyDataPoint": (data.XyDataPoint, (None, 1, 2, None)),
            "BubbleDataPoint": (data.BubbleDataPoint, (None, 1, 2, 3, None)),
            "Categories": (data.Categories, ()),
            "CategorySeriesData": (data.CategorySeriesData, (None, "n", None)),
            "XySeriesData": (data.XySeriesData, (None, "n", None)),
            "BubbleSeriesData": (data.BubbleSeriesData, (None, "n", None)),
            "CategoryChartData": (data.CategoryChartData, ()),
            "XyChartData": (data.XyChartData, ()),
            "BubbleChartData": (data.BubbleChartData, ()),
            "ChartData": (data.ChartData, ()),
            "_Relationships": (self.pkg._Relationships, ("/ppt",)),
            "PackageReader": (ser.PackageReader, (DECK,)),
            "_ZipPkgReader": (ser._ZipPkgReader, (DECK,)),
            "_DirPkgReader": (ser._DirPkgReader, (".",)),
            "AutoShapeType": (self.module("shapes.autoshape").AutoShapeType, (1,)),
        }
        for name in ("_Base", "Category", "Xy", "Bubble"):
            writer = f"{name}WorkbookWriter"
            cases[writer] = (getattr(xlsx, writer), (None,))
        for name in (
            "_BaseSeries",
            "_BaseCategorySeries",
            "AreaSeries",
            "BarSeries",
            "PieSeries",
            "LineSeries",
            "RadarSeries",
            "XySeries",
            "BubbleSeries",
        ):
            cases[name] = (getattr(series, name), (element,))
        return cases

    def said(self, call) -> str:
        try:
            text = repr(call())
        except BaseException as error:  # noqa: BLE001 - the error is the observation
            text = f"{type(error).__name__}: {error}"
        text = text.replace(f"{self.root}.", "pptx.").replace("rusty_pptx", "pptx")
        return re.sub(r"0x[0-9a-f]+", "0x?", text)


def observations(lib: Library, cls, args) -> dict:
    out = {}

    def make():
        return cls(*args)

    def set_dict():
        obj = make()
        obj.__dict__ = {"x": 1}
        return vars(obj)

    def slots_subclass():
        class Sub(cls):
            __slots__ = ("extra",)

        obj = Sub(*args)
        obj.extra = 1
        return obj.extra

    def class_assign():
        class Sub(cls):
            __slots__ = ()

        obj = make()
        obj.__class__ = Sub
        return type(obj).__name__

    def foreign_init():
        class Other:
            pass

        obj = Other()
        cls.__init__(obj, *args)
        return sorted(vars(obj))

    def init_subclass():
        class Mixin:
            def __init_subclass__(cls, tag=1, **kwargs):
                cls.tag = tag
                super().__init_subclass__(**kwargs)

        class Sub(cls, Mixin, tag=2):
            pass

        return Sub.tag

    def copied():
        obj = make()
        obj.tag = 1
        other = copy.copy(obj)
        other.tag = 2
        names = sorted(set(vars(obj)) - {"_kit_state"})
        return (type(other).__name__, obj.tag, other.tag, names)

    def deep():
        obj = make()
        obj.tag = [1]
        other = copy.deepcopy(obj)
        return (type(other).__name__, other.tag is obj.tag)

    out["new"] = lib.said(lambda: type(object.__new__(cls)).__name__)
    for name, call in (
        ("set_dict", set_dict),
        ("slots_subclass", slots_subclass),
        ("class_assign", class_assign),
        ("foreign_init", foreign_init),
        ("init_subclass", init_subclass),
        ("copy", copied),
        ("deepcopy", deep),
    ):
        out[name] = lib.said(call)
    for protocol in range(pickle.HIGHEST_PROTOCOL + 1):
        out[f"pickle{protocol}"] = lib.said(
            lambda p=protocol: type(pickle.loads(pickle.dumps(make(), p))).__name__
        )
    out["weakref"] = lib.said(lambda: weakref.ref(make()) is not None)
    out["vars"] = lib.said(lambda: sorted(set(vars(make())) - {"_kit_state"}))
    return out


def relationships(lib: Library) -> dict:
    def reinit():
        first = lib.used_rels()
        second = copy.copy(first)
        second.__init__("/other")
        return (first._base_uri, list(first), second._base_uri, list(second))

    def shared_after_use():
        first = lib.used_rels()
        second = copy.copy(first)
        second.get_or_add_ext_rel("t2", "u2")
        first.get_or_add_ext_rel("t3", "u3")
        return (sorted(first), sorted(second), first is second)

    def fresh():
        first = lib.pkg._Relationships("/ppt")
        second = copy.copy(first)
        second.get_or_add_ext_rel("t", "u")
        return (list(first), list(second))

    def fresh_deepcopy():
        other = copy.deepcopy(lib.pkg._Relationships("/ppt"))
        return (type(other).__name__, list(other), other._base_uri)

    def fresh_pickle():
        other = pickle.loads(pickle.dumps(lib.pkg._Relationships("/ppt")))
        return (type(other).__name__, list(other), other._base_uri)

    def own_base_after_copy():
        first = lib.used_rels()
        second = copy.copy(first)
        second.__init__("/other")
        name = lib.module("opc.packuri").PackURI("/other/a.bin")
        part = lib.pkg.Part(name, "x/y", None, b"")
        rid = second.get_or_add("t2", part)
        return (second[rid].target_ref, rid in first)

    def bound():
        first = lib.module("api").Presentation().part.rels
        second = copy.copy(first)
        rid = second.get_or_add_ext_rel("t", "u")
        return (rid in first, len(first) == len(second), second._base_uri)

    def blank():
        return lib.pkg._Relationships.__new__(lib.pkg._Relationships)

    calls = {
        "reinit": reinit,
        "shared_after_use": shared_after_use,
        "fresh": fresh,
        "fresh_deepcopy": fresh_deepcopy,
        "fresh_pickle": fresh_pickle,
        "own_base_after_copy": own_base_after_copy,
        "bound": bound,
        "blank_reads": lambda: (len(blank()), list(blank()), "x" in blank()),
        "blank_base": lambda: blank()._base_uri,
        "blank_add": lambda: blank().get_or_add_ext_rel("t", "u"),
    }
    return {name: lib.said(call) for name, call in calls.items()}


def protocols(lib: Library) -> dict:
    out = {}
    for name, (cls, args) in lib.cases().items():
        for key, value in observations(lib, cls, args).items():
            out[f"{name}.{key}"] = value
    for key, value in relationships(lib).items():
        out[f"rels.{key}"] = value
    return out


def retained(build, count: int) -> int:
    """Bytes `build(count)` keeps."""
    gc.collect()
    tracemalloc.start()
    before = tracemalloc.get_traced_memory()[0]
    held = build(count)
    after = tracemalloc.get_traced_memory()[0]
    tracemalloc.stop()
    del held
    return after - before


def per_item(build) -> float:
    """Bytes each further item of `build` keeps, between two sizes, so that what a library fills
    once (a cache, a free list) does not count."""
    build(2)
    small = retained(build, INSTANCES)
    return (retained(build, ITEMS) - small) / (ITEMS - INSTANCES)


def memory(lib: Library) -> dict:
    out = {}
    for name, (cls, args) in lib.cases().items():
        if (
            name == "AutoShapeType"
        ):  # one instance per autoshape type, kept by the class
            continue

        def instances(count, cls=cls, args=args):
            held = [None] * count
            for at in range(count):
                held[at] = cls(*args)
            return held

        out[name] = per_item(instances)

    data = lib.data

    def points(count):
        chart = data.CategoryChartData()
        chart.categories = ["c"]
        series = chart.add_series("s")
        for _ in range(count):
            series.add_data_point(1.5)
        return chart

    def categories(count):
        chart = data.CategoryChartData()
        for _ in range(count):
            chart.add_category("c")
        return chart

    def writers(count):
        chart = data.CategoryChartData()
        writer = type(chart._workbook_writer)
        return [writer(chart) for _ in range(count)]

    def used_rels(count):
        return [lib.used_rels() for _ in range(count)]

    for name, build in (
        ("item:point", points),
        ("item:category", categories),
        ("item:writer", writers),
        ("item:used_rels", used_rels),
    ):
        out[name] = per_item(build)
    return out


def collections(lib: Library) -> dict:
    """The objects `len`, `bool` or iteration reaches, one of each class."""
    prs = lib.module("api").Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    table = slide.shapes.add_table(2, 2, 0, 0, 100, 100).table
    chart_data = lib.data.CategoryChartData()
    chart_data.categories = ["a", "b"]
    series = chart_data.add_series("s", (1, 2))
    inch = lib.module("util").Inches(1)
    kind = lib.module("enum.chart").XL_CHART_TYPE.LINE_MARKERS
    chart = slide.shapes.add_chart(kind, 0, 0, inch, inch, chart_data).chart
    rounded = lib.module("enum.shapes").MSO_SHAPE.ROUNDED_RECTANGLE
    auto_shape = slide.shapes.add_shape(rounded, 0, 0, 10, 10)
    fill = slide.shapes.add_textbox(0, 0, 10, 10).fill
    fill.gradient()
    builder = slide.shapes.build_freeform(0, 0)
    builder.add_line_segments([(1, 1), (2, 0)])
    return {
        "slides": prs.slides,
        "masters": prs.slide_masters,
        "layouts": prs.slide_layouts,
        "shapes": slide.shapes,
        "placeholders": prs.slide_layouts[0].placeholders,
        "slide_placeholders": slide.placeholders,
        "rows": table.rows,
        "columns": table.columns,
        "cells": table.rows[0].cells,
        "chart_data": chart_data,
        "categories": chart_data.categories,
        "series_data": series,
        "plots": chart.plots,
        "series_collection": chart.plots[0].series,
        "points": chart.plots[0].series[0].points,
        "adjustments": auto_shape.adjustments,
        "gradient_stops": fill.gradient_stops,
        "freeform": builder,
        "rels": lib.used_rels(),
        "part_rels": prs.part.rels,
    }


def recursion(lib: Library) -> dict:
    objects = collections(lib)
    sys.setrecursionlimit(LIMIT)

    def at_depth(depth, call):
        if depth:
            return at_depth(depth - 1, call)
        return call()

    actions = {
        "len": len,
        "bool": bool,
        "iter": iter,
        "list": list,
        "__len__": lambda obj: obj.__len__(),
    }
    out = {}
    for name, obj in objects.items():
        for action, run in actions.items():
            for depth in range(LIMIT - 1):
                try:
                    at_depth(depth, functools.partial(run, obj))
                except RecursionError:
                    out[f"{name}.{action}"] = depth
                    break
                except Exception:  # noqa: BLE001 - the object does not take the action
                    break
    return out


def docs(lib: Library) -> dict:
    out = {}
    for row_id in json.loads(DOCSTRINGS.read_text("utf-8"))["docs"]:
        if row_id == "pptx.fast" or row_id.startswith("pptx.fast."):
            continue
        parts = row_id.split(".")
        for stop in range(len(parts), 0, -1):
            try:
                obj = importlib.import_module(".".join([lib.root, *parts[1:stop]]))
            except ImportError:
                continue
            break
        for part in parts[stop:]:
            obj = inspect.getattr_static(obj, part)
        if isinstance(obj, (staticmethod, classmethod)):
            obj = obj.__func__
        out[row_id] = obj.__doc__
    return out


MODES = {
    "protocols": protocols,
    "memory": memory,
    "recursion": recursion,
    "docs": docs,
}

if __name__ == "__main__":
    root, mode, out = sys.argv[1:]
    pathlib.Path(out).write_text(json.dumps(MODES[mode](Library(root))), "utf-8")
