"""Two threads edit one element between two trees while a third saves the presentation: no call
fails. Run in a subprocess, with a bounded number of edits. python-pptx completes the same
script, but lxml is not safe here: a run with the target moving has ended in SIGSEGV (lxml 6.1.3,
CPython 3.13, macOS arm64), so only rusty_pptx is run."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

SCRIPT = """
import importlib, io, json, sys, threading

root, moved = sys.argv[1], sys.argv[2]
Presentation = importlib.import_module(root).Presentation
data_module = importlib.import_module(root + ".chart.data")
XL = importlib.import_module(root + ".enum.chart").XL_CHART_TYPE
parse_xml = importlib.import_module(root + ".oxml").parse_xml
ns = importlib.import_module(root + ".oxml.ns").nsdecls("c")

prs = Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])
data = data_module.CategoryChartData()
data.categories = ["A"]
data.add_series("A", [1])
chart = slide.shapes.add_chart(XL.COLUMN_CLUSTERED, 0, 0, 9, 9, data).chart
target = chart._chartSpace.plotArea.sers[0]
plot = target.getparent()
source = parse_xml("<c:chart %s><c:tx/></c:chart>" % ns)
third = parse_xml("<c:plotArea %s/>" % ns)
child = source[0]
insert = target._insert_tx
sys.setswitchinterval(0.000001)
errors, stop = [], threading.Event()
barrier = threading.Barrier(3)
first_save = threading.Event()
counts = {"save": 0, "first": 0, "second": 0}


def save():
    try:
        barrier.wait()
        while not stop.is_set():
            prs.save(io.BytesIO())
            counts["save"] += 1
            first_save.set()
    except BaseException as exc:
        errors.append(("save", type(exc).__name__, str(exc)))
    finally:
        first_save.set()


def edit(name, fn):
    try:
        barrier.wait()
        if not first_save.wait(30):
            raise RuntimeError("saver did not start")
        for _ in range(3000):
            fn()
            counts[name] += 1
    except BaseException as exc:
        errors.append((name, type(exc).__name__, str(exc)))


def move_child():
    third.append(child)


def move_target():
    third.append(target)
    plot.append(target)


saver = threading.Thread(target=save)
editors = [
    threading.Thread(target=edit, args=("first", lambda: insert(child),)),
    threading.Thread(
        target=edit, args=("second", move_child if moved == "child" else move_target)
    ),
]
for thread in [saver, *editors]:
    thread.start()
for thread in editors:
    thread.join(60)
stop.set()
saver.join(30)
print(json.dumps([errors[:5], any(t.is_alive() for t in [saver, *editors]), counts]))
"""


@pytest.mark.parametrize("moved", ["child", "target"])
def test_concurrent_moves_of_one_element_never_fail(moved):
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT, "rusty_pptx", moved],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
        cwd=str(ROOT),
    )
    assert done.returncode == 0, (done.returncode, done.stderr[-900:])
    errors, alive, counts = json.loads(done.stdout.splitlines()[-1])
    assert (errors, alive) == ([], False)
    assert counts["first"] == counts["second"] == 3000
    assert counts["save"] > 0


def test_saver_failure_cannot_pass_the_thread_stress(monkeypatch):
    broken = SCRIPT.replace(
        "prs.save(io.BytesIO())", 'raise ValueError("planted saver failure")'
    )
    assert broken != SCRIPT
    monkeypatch.setitem(globals(), "SCRIPT", broken)
    with pytest.raises(AssertionError):
        test_concurrent_moves_of_one_element_never_fail("child")
