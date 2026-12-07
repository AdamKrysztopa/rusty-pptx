"""A `Marker` and a `ChartFormat` holding what their lazy properties cache, and an instance holding
itself in its `__dict__`, are collected. Each case runs in a subprocess on the release wheel, on
python-pptx and on rusty_pptx."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

SCRIPT = """
import gc, importlib, json, weakref

lib = importlib.import_module({lib!r})
Marker = importlib.import_module({lib!r} + ".chart.marker").Marker
ChartFormat = importlib.import_module({lib!r} + ".dml.chtfmt").ChartFormat
oxml = importlib.import_module({lib!r} + ".oxml")
ns = importlib.import_module({lib!r} + ".oxml.ns")
gc.disable()


def element():
    return oxml.parse_xml(
        "<c:ser %s><c:idx val='0'/><c:order val='0'/></c:ser>" % ns.nsdecls("c", "a")
    )


def marker_cycle():
    marker = Marker(element())
    marker.format.back = marker
    return weakref.ref(marker)


def marker_self():
    marker = Marker(element())
    marker.me = marker
    return weakref.ref(marker)


def format_cycle():
    fmt = ChartFormat(element())
    fmt.fill.back = fmt
    fmt.line.back = fmt
    return weakref.ref(fmt)


def format_self():
    fmt = ChartFormat(element())
    fmt.me = fmt
    return weakref.ref(fmt)


refs = {{
    "marker through format": marker_cycle(),
    "marker self": marker_self(),
    "chartformat through fill and line": format_cycle(),
    "chartformat self": format_self(),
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
