"""Objects of the chart generation path are collected with the cycles upstream lets users make: a
writer and the chart data that holds it, a writer holding itself, an embedded part holding itself,
a workbook and a chart part referencing each other, and a chart data subclass whose values hold the
chart data. Each case runs in a subprocess, on python-pptx and on rusty_pptx."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

SCRIPT = """
import gc, importlib, json, sys, weakref

lib = importlib.import_module({lib!r})
xmlwriter = importlib.import_module({lib!r} + ".chart.xmlwriter")
data = importlib.import_module({lib!r} + ".chart.data")
enum = importlib.import_module({lib!r} + ".enum.chart")
embedded = importlib.import_module({lib!r} + ".parts.embeddedpackage")
shapes_enum = importlib.import_module({lib!r} + ".enum.shapes")
gc.disable()
refs = {{}}


def chart_data():
    cd = data.CategoryChartData()
    cd.categories = ["a"]
    cd.add_series("S", (1,))
    return cd


def writers():
    for name in ("COLUMN_CLUSTERED", "AREA", "LINE", "PIE", "DOUGHNUT", "RADAR", "XY_SCATTER", "BUBBLE"):
        cd = chart_data()
        w = xmlwriter.ChartXmlWriter(getattr(enum.XL_CHART_TYPE, name), cd)
        cd.writer = w
        w.me = w
        w._chart_data = cd
        refs["writer " + name] = weakref.ref(w)
        refs["data " + name] = weakref.ref(cd)


def failed_writer():
    cd = chart_data()
    w = xmlwriter.ChartXmlWriter(enum.XL_CHART_TYPE.XY_SCATTER, cd)
    try:
        w.xml
    except AttributeError as error:
        w.error = error
    cd.w = w
    refs["failed writer"] = weakref.ref(w)
    refs["failed data"] = weakref.ref(cd)


def values_hold_data():
    cd = data.CategoryChartData()
    cd.categories = ["a"]

    class Value:
        def __init__(self, owner):
            self.owner = owner

        def __format__(self, spec):
            return "1"

    cd.add_series("S", (Value(cd),))
    cd.xml_bytes(enum.XL_CHART_TYPE.PIE)
    refs["value data"] = weakref.ref(cd)


def embedded_part():
    prs = lib.Presentation()
    pk = prs.part.package
    part = embedded.EmbeddedXlsxPart.new(b"x", pk)
    part.me = part
    refs["embedded part"] = weakref.ref(part)
    other = embedded.EmbeddedPackagePart.factory(shapes_enum.PROG_ID.DOCX, b"d", pk)
    other.me = other
    refs["factory part"] = weakref.ref(other)
    refs["package"] = weakref.ref(prs)


def added_chart():
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    frame = slide.shapes.add_chart(enum.XL_CHART_TYPE.PIE, 0, 0, 10, 10, chart_data())
    part = frame.chart_part
    workbook = part.chart_workbook
    part.me, workbook.me = part, workbook
    workbook.part_again = part
    refs["chart part"] = weakref.ref(part)
    refs["workbook"] = weakref.ref(workbook)
    refs["xlsx part"] = weakref.ref(workbook.xlsx_part)
    refs["deck"] = weakref.ref(prs)


for build in (writers, failed_writer, values_hold_data, embedded_part, added_chart):
    build()
gc.collect()
print(json.dumps({{key: ref() is None for key, ref in refs.items()}}))
"""


def alive(lib):
    run = subprocess.run(
        [sys.executable, "-c", SCRIPT.format(lib=lib)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        cwd=ROOT,
    )
    assert run.returncode == 0, (lib, run.returncode, run.stderr[-800:])
    return json.loads(run.stdout.splitlines()[-1])


@pytest.fixture(scope="module")
def outcomes():
    return {lib: alive(lib) for lib in ("pptx", "rusty_pptx")}


def test_the_oracle_collects_every_object(outcomes):
    assert outcomes["pptx"]
    assert all(outcomes["pptx"].values()), {
        k for k, v in outcomes["pptx"].items() if not v
    }


def test_every_object_of_the_generation_path_is_collected_like_upstream(outcomes):
    assert set(outcomes["rusty_pptx"]) == set(outcomes["pptx"])
    survivors = {k for k, dead in outcomes["rusty_pptx"].items() if not dead}
    assert not survivors, survivors
