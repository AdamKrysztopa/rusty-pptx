"""Round-1 fixes on the kit merge: rewrapped chart getters, picture argument binding."""

from __future__ import annotations

import subprocess
import sys

import pytest

PROBE = r"""
import sys
from rusty_pptx.chart import data

attr, limit = sys.argv[1], int(sys.argv[2])
stock = getattr(data.Category, attr).fget
rewrapped = type("C", (data.Category,), {attr: property(stock)})

def build(cls, depth):
    cats = data.Categories()
    first = last = cls("x", cats)
    cats._categories.append(first)
    for _ in range(depth - 1):
        child = cls("x", last)
        last._sub_categories.append(child)
        last = child
    return cats, last

def survives(cls, depth):
    cats, last = build(cls, depth)
    try:
        last.idx if attr == "idx" else getattr(cats, attr)
    except RecursionError:
        return False
    return True

sys.setrecursionlimit(limit)
for cls in (data.Category, rewrapped):
    lo, hi = 1, limit + 500
    while lo < hi:
        mid = (lo + hi) // 2
        lo, hi = (mid + 1, hi) if survives(cls, mid) else (lo, mid)
    print(lo)
"""


@pytest.mark.parametrize("limit", [1000, 10000])
@pytest.mark.parametrize("attr", ["depth", "leaf_count", "idx"])
def test_rewrapping_a_stock_getter_does_not_move_the_first_failing_depth(attr, limit):
    done = subprocess.run(
        [sys.executable, "-I", "-c", PROBE, attr, str(limit)],
        env={"PYTHONPATH": ":".join(sys.path)},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    plain, rewrapped = done.stdout.split()
    assert rewrapped == plain


REWRAPPED = """
import sys
from rusty_pptx.chart import data

limit, depth, path, rewrap = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]
sys.setrecursionlimit(limit)
Node = data.Category
if rewrap == "rewrapped":
    attribute = {"levels": "idx"}.get(path, path)

    class Node(data.Category):
        locals()[attribute] = property(getattr(data.Category, attribute).fget)

cats = data.Categories()
leaf = Node("x", cats)
cats._categories.append(leaf)
for _ in range(depth - 1):
    child = Node("x", leaf)
    leaf._sub_categories.append(child)
    leaf = child
try:
    if path == "depth":
        cats.depth
    elif path == "leaf_count":
        cats.leaf_count
    elif path == "idx":
        leaf.idx
    else:
        len(list(cats.levels))
    print("ok")
except RecursionError as e:
    print("RecursionError", e)
"""

FIRST_FAILING = {"depth": 998, "leaf_count": 499, "idx": 998, "levels": 498}
REWRAP_CASES = [
    (1000, path, depth)
    for path, deepest in FIRST_FAILING.items()
    for depth in (deepest, deepest + 1)
] + [(100000, path, 25000) for path in FIRST_FAILING]


@pytest.mark.skipif(
    sys.version_info[:2] != (3, 13), reason="limits probed on CPython 3.13"
)
@pytest.mark.parametrize(("limit", "path", "depth"), REWRAP_CASES)
def test_a_stock_getter_in_a_new_property_keeps_the_iterative_walk(limit, path, depth):
    def run(rewrap):
        out = subprocess.run(
            [sys.executable, "-c", REWRAPPED, str(limit), str(depth), path, rewrap],
            capture_output=True,
            text=True,
            # Give each 25,000-level walk four times the passing CI watchdog.
            timeout=1200 if limit == 100000 and path == "levels" else 300,
            check=False,
        )
        assert out.returncode == 0, (limit, depth, path, rewrap, out.stderr[-300:])
        return out.stdout.strip()

    assert run("rewrapped") == run("plain")


PICTURE_ARGUMENTS = """
import importlib
lib = importlib.import_module(ROOT)
pic = importlib.import_module(ROOT + ".oxml.shapes.picture").CT_Picture
instance = pic.new_pic(1, "n", "d", "rId1", 0, 0, 5, 5)
CASES = {
    "new_pic": [(), (1,), (1, 2, 3, 4, 5, 6, 7), (1, 2, 3, 4, 5, 6, 7, 8, 9),
                dict(shape_id=1, name="n", desc="d", rId="r", x=0, y=0, cx=1, cy=1),
                dict(shape_id=1, name="n", desc="d", rId="r", x=0, y=0, cx=1),
                dict(shape_id=1, name="n", desc="d", rId="r", x=0, y=0, cx=1, cy=1, z=3),
                (1, 2, 3, 4, 5, 6, 7, 8)],
    "new_ph_pic": [(), (1, 2, 3), (1, 2, 3, 4, 5), dict(id_=1, name="n", desc="d"),
                   dict(id_=1, name="n", desc="d", rId="r", id=1), (1, "n", "d", "r")],
    "new_video_pic": [(), (1, 2, 3, 4, 5, 6, 7, 8), (1, 2, 3, 4, 5, 6, 7, 8, 9, 10),
                      dict(shape_id=1, shape_name="n", video_rId="a", media_rId="b",
                           poster_frame_rId="c", x=0, y=0, cx=1),
                      (1, "n", "a", "b", "c", 0, 0, 1, 1)],
    "_pic_tmpl": [(), (1,), dict(a=1)],
    "_pic_ph_tmpl": [(), (1,), dict(a=1)],
    "_pic_video_tmpl": [(), (1,), dict(a=1)],
}
for name, calls in CASES.items():
    for owner_name, owner in (("class", pic), ("element", instance)):
        for call in calls:
            args, kwargs = (call, {}) if isinstance(call, tuple) else ((), call)
            try:
                out = getattr(owner, name)(*args, **kwargs)
                print(name, owner_name, "ok", len(str(out)))
            except Exception as e:
                print(name, owner_name, type(e).__name__, e)
"""


def test_picture_constructors_and_templates_fail_to_bind_as_upstream_does():
    def run(root):
        done = subprocess.run(
            [sys.executable, "-I", "-c", f"ROOT = {root!r}\n" + PICTURE_ARGUMENTS],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return done.returncode, done.stdout, done.stderr[-400:]

    expected = run("pptx")
    assert expected[0] == 0, expected
    assert run("rusty_pptx") == expected
