"""Every chart class the skeleton makes is collected with the cycle upstream creates: a part and
the `Chart` and `ChartWorkbook` its lazy properties cache, and an instance holding itself in its
`__dict__`. Each case runs in a subprocess on the release wheel, on python-pptx and on rusty_pptx."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

SCRIPT = """
import gc, importlib, json, sys, weakref
sys.path.insert(0, {root!r})
from tests.chart_shells import CLASSES, SKIPPED, build, chart_context, elements

lib = importlib.import_module({lib!r})
gc.disable()
result = {{}}


def part_cycle():
    prs, part = chart_context(lib)
    chart, workbook = part.chart, part.chart_workbook
    return {{
        "ChartPart": weakref.ref(part),
        "Chart": weakref.ref(chart),
        "ChartWorkbook": weakref.ref(workbook),
        "Presentation": weakref.ref(prs),
    }}


def shell(module, name):
    prs, part = chart_context(lib)
    obj = build(lib, module, name, elements(lib), part)
    obj.me = obj
    return {{f"{{module}}.{{name}}": weakref.ref(obj)}}


refs = part_cycle()
for module, name in CLASSES:
    if (module, name) not in SKIPPED:
        refs.update(shell(module, name))
gc.collect()
print(json.dumps({{key: ref() is None for key, ref in refs.items()}}))
"""


def alive(lib):
    run = subprocess.run(
        [sys.executable, "-c", SCRIPT.format(root=str(ROOT), lib=lib)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 0, (lib, run.returncode, run.stderr[-500:])
    return json.loads(run.stdout.splitlines()[-1])


@pytest.fixture(scope="module")
def outcomes():
    return {lib: alive(lib) for lib in ("pptx", "rusty_pptx")}


def test_the_oracle_collects_every_object(outcomes):
    assert outcomes["pptx"]
    assert all(outcomes["pptx"].values()), {
        k for k, v in outcomes["pptx"].items() if not v
    }


def test_every_chart_object_is_collected_like_upstream(outcomes):
    assert set(outcomes["rusty_pptx"]) == set(outcomes["pptx"])
    survivors = {k for k, dead in outcomes["rusty_pptx"].items() if not dead}
    assert not survivors, survivors
