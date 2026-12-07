"""Series, points and their lazy members holding each other, a suspended `iter_values()` generator
stored on its own series, and instances holding themselves in `__dict__` are collected. Each case
runs in a subprocess on the release wheel, on python-pptx and on rusty_pptx."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

SCRIPT = """
import gc, importlib, json, weakref

series = importlib.import_module({lib!r} + ".chart.series")
point = importlib.import_module({lib!r} + ".chart.point")
oxml = importlib.import_module({lib!r} + ".oxml")
ns = importlib.import_module({lib!r} + ".oxml.ns")
gc.disable()
NS = ns.nsdecls("c", "a")


def element(parent="c:barChart"):
    root = oxml.parse_xml(
        "<%s %s><c:ser><c:idx val='0'/><c:order val='0'/><c:cat/>"
        "<c:val><c:numRef><c:numCache><c:ptCount val='2'/>"
        "<c:pt idx='0'><c:v>1</c:v></c:pt></c:numCache></c:numRef></c:val>"
        "<c:xVal/><c:yVal><c:numRef><c:numCache><c:ptCount val='2'/>"
        "<c:pt idx='0'><c:v>1</c:v></c:pt></c:numCache></c:numRef></c:yVal></c:ser></%s>"
        % (parent, NS, parent)
    )
    return root[0]


def points_cycle():
    ser = series.BarSeries(element())
    ser.points.back = ser
    return weakref.ref(ser)


def point_format_cycle():
    pt = point.Point(element(), 1)
    pt.format.back = pt
    pt.marker.back = pt
    return weakref.ref(pt)


def point_label_cycle():
    pt = point.Point(element(), 1)
    pt.data_label.back = pt
    return weakref.ref(pt)


def series_format_cycle():
    ser = series.BarSeries(element())
    ser.format.back = ser
    ser.data_labels.back = ser
    return weakref.ref(ser)


def line_marker_cycle():
    ser = series.LineSeries(element("c:lineChart"))
    ser.marker.back = ser
    return weakref.ref(ser)


def suspended_generator():
    ser = series.XySeries(element("c:scatterChart"))
    gen = ser.iter_values()
    next(gen)
    ser.generator = gen
    return weakref.ref(ser)


def unstarted_generator():
    ser = series.XySeries(element("c:scatterChart"))
    ser.generator = ser.iter_values()
    return weakref.ref(ser)


def collection_self():
    coll = series.SeriesCollection(element().getparent())
    coll.me = coll
    return weakref.ref(coll)


def points_self():
    pts = point.CategoryPoints(element())
    pts.me = pts
    pts.first = point.Point(pts._ser, 0)
    pts.first.back = pts
    return weakref.ref(pts)


refs = {{
    "series through points": points_cycle(),
    "point through format and marker": point_format_cycle(),
    "point through data_label": point_label_cycle(),
    "series through format and data_labels": series_format_cycle(),
    "line series through marker": line_marker_cycle(),
    "series holding a suspended iter_values": suspended_generator(),
    "series holding an unstarted iter_values": unstarted_generator(),
    "collection self": collection_self(),
    "points self": points_self(),
}}
gc.collect()
print(json.dumps({{key: ref() is None for key, ref in refs.items()}}))
"""


def collected(lib):
    run = subprocess.run(
        [sys.executable, "-c", SCRIPT.format(lib=lib)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        cwd=str(ROOT),
    )
    assert run.returncode == 0, (lib, run.returncode, run.stderr[-500:])
    return json.loads(run.stdout.splitlines()[-1])


@pytest.fixture(scope="module")
def outcomes():
    return {lib: collected(lib) for lib in ("pptx", "rusty_pptx")}


def test_the_oracle_collects_every_object(outcomes):
    assert outcomes["pptx"]
    assert all(outcomes["pptx"].values()), outcomes["pptx"]


def test_every_object_is_collected_like_upstream(outcomes):
    assert set(outcomes["rusty_pptx"]) == set(outcomes["pptx"])
    survivors = {k for k, dead in outcomes["rusty_pptx"].items() if not dead}
    assert not survivors, survivors
