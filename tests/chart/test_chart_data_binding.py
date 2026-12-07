"""The chart data classes keep their state in the instance and run no Python under a lock."""

from __future__ import annotations

import decimal
import gc
import inspect
import io
import json
import pathlib
import re
import subprocess
import sys
import weakref
import zipfile

import pytest
from rusty_pptx.chart import data


def test_chart_data_cycles_are_collected():
    cd = data.CategoryChartData()
    cd.categories = ["a", "b"]
    series = cd.add_series("S", (1, 2))
    series.add_data_point(3, "0.0")
    writer = cd._workbook_writer
    refs = [
        weakref.ref(x)
        for x in (cd, series, series[0], cd.categories, cd.categories[0], writer)
    ]
    del cd, series, writer
    gc.collect()
    assert [r() for r in refs] == [None] * len(refs)


def test_hierarchy_cycles_are_collected():
    cd = data.CategoryChartData()
    top = cd.add_category("t")
    sub = top.add_sub_category("s")
    refs = [weakref.ref(x) for x in (cd, cd.categories, top, sub)]
    del cd, top, sub
    gc.collect()
    assert [r() for r in refs] == [None] * len(refs)


def test_state_lives_in_the_instance_dict():
    cd = data.CategoryChartData("0.0")
    series = cd.add_series("S", (1,))
    assert sorted(vars(cd)) == ["_number_format", "_series"]
    assert sorted(vars(series)) == [
        "_chart_data",
        "_data_points",
        "_name",
        "_number_format",
    ]
    assert vars(series[0])["_value"] == 1
    assert cd._workbook_writer is cd._workbook_writer
    assert "_workbook_writer" in vars(cd)


def test_a_chart_data_without_init_raises_the_attribute_error_of_a_python_class():
    cd = data.CategoryChartData.__new__(data.CategoryChartData)
    try:
        len(cd)
    except AttributeError as e:
        assert str(e) == "'CategoryChartData' object has no attribute '_series'"
    else:
        raise AssertionError("no AttributeError")


@pytest.mark.parametrize(
    ("number_format", "xf"),
    [
        (
            2**70,
            '<xf numFmtId="1180591620717411303424" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>',
        ),
        (-5, '<xf numFmtId="-5" fontId="0" fillId="0" borderId="0" xfId="0"/>'),
        (
            0,
            '<xf numFmtId="1" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>',
        ),
        (
            True,
            '<xf numFmtId="1" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>',
        ),
    ],
)
def test_integer_number_formats_are_written_as_python_prints_the_int(number_format, xf):
    # Expected xf elements printed by a probe of python-pptx 1.0.2 (XlsxWriter 3.3.1) for
    # CategoryChartData(number_format=<each value>) with one category and one series.
    cd = data.CategoryChartData(number_format=number_format)
    cd.categories = ["a"]
    cd.add_series("S", (1,))
    styles = zipfile.ZipFile(io.BytesIO(cd.xlsx_blob)).read("xl/styles.xml").decode()
    assert re.findall(r'<xf numFmtId="[^"]*"[^>]*>', styles)[-1] == xf


DEEP = """
from rusty_pptx.chart import data

cats = data.Categories()
leaf = cats.add_category("x")
for _ in range(20000):
    leaf = leaf.add_sub_category("x")
reads = {
    "depth": lambda: cats.depth,
    "leaf_count": lambda: cats.leaf_count,
    "idx": lambda: leaf.idx,
    "levels": lambda: len(list(cats.levels)),
}
for name, read in reads.items():
    try:
        read()
    except RecursionError as e:
        print(name, "RecursionError", e)
    else:
        print(name, "returned")
"""


def test_deep_categories_raise_recursion_error_in_subprocess():
    # Probe of python-pptx 1.0.2 (CPython 3.13) on a 20000-level hierarchy: depth, leaf_count, idx
    # and levels each raise RecursionError("maximum recursion depth exceeded").
    run = subprocess.run(
        [sys.executable, "-c", DEEP],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert run.returncode == 0, run.stderr[-500:]
    lines = run.stdout.splitlines()
    if sys.version_info < (3, 12):
        # Which call overflows, a frame or a C call (worded "while calling a Python object"), is
        # where the limit falls in the lap, and python-pptx's own message varies with it.
        lines = [line.removesuffix(" while calling a Python object") for line in lines]
    assert lines == [
        f"{name} RecursionError maximum recursion depth exceeded"
        for name in ("depth", "leaf_count", "idx", "levels")
    ]


def test_moderately_deep_categories_still_work():
    cats = data.Categories()
    leaf = cats.add_category("x")
    for _ in range(200):
        leaf = leaf.add_sub_category("x")
    assert cats.depth == 201
    assert cats.leaf_count == 1
    assert leaf.idx == 0
    assert len(list(cats.levels)) == 201


def expected_default(value):
    if isinstance(value, dict) and set(value) == {"tuple"}:
        return tuple(value["tuple"])
    return value


def test_public_signatures_match_upstream():
    # The ledger rows of contracts/public.json are python-pptx 1.0.2's own signatures.
    rows = json.loads(
        (
            pathlib.Path(__file__).resolve().parents[2] / "contracts" / "public.json"
        ).read_text()
    )["rows"]
    problems = []
    for row in rows:
        if row["owner"] != "T25" or row["kind"] not in {"class", "method"}:
            continue
        module, _, rest = row["id"].removeprefix("pptx.").partition(".")
        target = __import__("rusty_pptx." + module, fromlist=["x"])
        try:
            for part in rest.split("."):
                target = getattr(target, part)
        except AttributeError:
            continue
        try:
            got = inspect.signature(target)
        except (TypeError, ValueError) as e:
            problems.append(f"{row['id']}: {e}")
            continue
        want = [p for p in row["signature"]["params"] if p["name"] != "self"]
        have = [p for p in got.parameters.values() if p.name != "self"]
        names_ok = [p.name for p in have] == [p["name"] for p in want]
        defaults_ok = all(
            ("default" in w) == (h.default is not inspect.Parameter.empty)
            and (("default" not in w) or h.default == expected_default(w["default"]))
            for h, w in zip(have, want)
        )
        if not (names_ok and defaults_ok):
            problems.append(f"{row['id']}: {got} != {[p['name'] for p in want]}")
    assert not problems, "\n".join(problems)


def sheet_of(chart_data):
    blob = chart_data.xlsx_blob
    return zipfile.ZipFile(io.BytesIO(blob)).read("xl/worksheets/sheet1.xml").decode()


def test_decimal_text_follows_the_active_context():
    # Probe of python-pptx 1.0.2, Decimal("0.12345678901234567") written under ROUND_DOWN:
    # <v>0.1234567890123456</v>; under the default context: <v>0.1234567890123457</v>.
    cd = data.CategoryChartData()
    cd.categories = ["a"]
    with decimal.localcontext() as context:
        context.rounding = decimal.ROUND_DOWN
        cd.add_series("s", [decimal.Decimal("0.12345678901234567")])
        assert "<v>0.1234567890123456</v>" in sheet_of(cd)
    assert "<v>0.1234567890123457</v>" in sheet_of(cd)


def test_combining_mark_before_a_dynamic_function_is_not_a_word_character():
    # Probe of python-pptx 1.0.2 on "=" + chr(0x345) + "FILTER(A1:A2)" as a series value:
    # <f t="array" ref="B2"> holding _xlfn._xlws.FILTER, and an xl/metadata.xml member.
    cd = data.CategoryChartData()
    cd.categories = ["a"]
    cd.add_series("s", ["=" + chr(0x345) + "FILTER(A1:A2)"])
    assert chr(0x345) + "_xlfn._xlws.FILTER(A1:A2)" in sheet_of(cd)
    assert "xl/metadata.xml" in zipfile.ZipFile(io.BytesIO(cd.xlsx_blob)).namelist()


WALK = """
import sys
from rusty_pptx.chart import data

limit, depth, path = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
sys.setrecursionlimit(limit)
cats = data.Categories()
leaf = cats.add_category("x")
for _ in range(depth - 1):
    leaf = leaf.add_sub_category("x")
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

# Probe of python-pptx 1.0.2 on CPython 3.13 (fresh interpreter per case; the deepest hierarchy
# that answers, found by bisection over the depth at each recursion limit, run 2026-11-22):
# limit 300: depth 298, leaf_count 149, idx 298, levels 148; limit 1000: 998, 499, 998, 498;
# limit 10000: depth 9998, leaf_count 4961 (the interpreter's C limit binds), idx 9998, levels 4998;
# limit 100000: depth, idx and levels answer at 25000 levels, leaf_count raises there.
WALK_LIMITS = [
    (300, "depth", 298),
    (300, "leaf_count", 149),
    (300, "idx", 298),
    (300, "levels", 148),
    (1000, "depth", 998),
    (1000, "leaf_count", 499),
    (1000, "idx", 998),
    (1000, "levels", 498),
    (10000, "depth", 9998),
    (10000, "leaf_count", 4961),
    (10000, "idx", 9998),
    (10000, "levels", 4998),
]


@pytest.mark.skipif(
    sys.version_info[:2] != (3, 13), reason="limits probed on CPython 3.13"
)
@pytest.mark.parametrize(("limit", "path", "deepest"), WALK_LIMITS)
def test_hierarchy_walks_stop_where_upstream_recursion_stops(limit, path, deepest):
    def run(depth):
        out = subprocess.run(
            [sys.executable, "-c", WALK, str(limit), str(depth), path],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert out.returncode == 0, (limit, depth, path, out.stderr[-300:])
        return out.stdout.strip()

    assert run(deepest) == "ok"
    assert run(deepest + 1) == "RecursionError maximum recursion depth exceeded"


@pytest.mark.skipif(
    sys.version_info[:2] != (3, 13), reason="limits probed on CPython 3.13"
)
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("depth", "ok"),
        ("idx", "ok"),
        ("levels", "ok"),
        ("leaf_count", "RecursionError maximum recursion depth exceeded"),
    ],
)
def test_hierarchy_walks_need_no_native_stack_at_a_huge_limit(path, expected):
    out = subprocess.run(
        [sys.executable, "-c", WALK, "100000", "25000", path],
        capture_output=True,
        text=True,
        # A watchdog for the deepest levels walk. The passing CI run bounded it at 300 s.
        timeout=1200 if path == "levels" else 300,
        check=False,
    )
    assert out.returncode == 0, out.stderr[-300:]
    assert out.stdout.strip() == expected


SHAPE = """
import json, sys
from rusty_pptx.chart import data

shape, n, k, path, limit = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], int(sys.argv[5])
sys.setrecursionlimit(limit)
cd = data.CategoryChartData()
cats = cd.categories
last = None
if shape == "chain":
    last = cats.add_category("x")
    for _ in range(n - 1):
        last = last.add_sub_category("x")
else:
    for i in range(n):
        last = cats.add_category("t%d" % i)
        for _ in range(k - 1):
            last = last.add_sub_category("s")
try:
    if path == "leaf_count":
        value = cats.leaf_count
    elif path == "depth":
        value = cats.depth
    elif path == "cat_leaf_count":
        value = cats[0].leaf_count
    elif path == "idx":
        value = last.idx
    elif path == "index":
        value = cats.index(cats[len(cats) - 1])
    elif path == "levels":
        sizes = [len(level) for level in cats.levels]
        value = [len(sizes), sum(sizes)]
    else:
        cd.add_series("s", [1] * cats.leaf_count)
        value = len(cd.xlsx_blob) > 0
    print(json.dumps(["ok", value]))
except RecursionError:
    print(json.dumps(["RecursionError"]))
"""


def shape_run(shape, n, k, path, limit=1000):
    out = subprocess.run(
        [sys.executable, "-c", SHAPE, shape, str(n), str(k), path, str(limit)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert out.returncode == 0, (shape, n, k, path, out.returncode, out.stderr[-300:])
    return json.loads(out.stdout)


# Probe of python-pptx 1.0.2 on CPython 3.12.12 and 3.13.11 at the default recursion limit: each of
# these answers (a chart of n top-level categories, each a chain of k levels, has n leaves, the
# last leaf's idx is n - 1, and every level holds n categories).
WIDE = [
    ("wide", 101, 2, "xlsx"),
    ("wide", 101, 2, "levels"),
    ("wide", 34, 3, "xlsx"),
    ("wide", 34, 3, "levels"),
    ("wide", 80, 3, "xlsx"),
    ("wide", 80, 3, "levels"),
    ("wide", 65, 4, "xlsx"),
    ("wide", 101, 2, "leaf_count"),
    ("wide", 34, 3, "leaf_count"),
    ("wide", 80, 3, "leaf_count"),
    ("wide", 6000, 2, "leaf_count"),
    ("wide", 101, 2, "idx"),
    ("wide", 34, 3, "idx"),
    ("wide", 6000, 2, "idx"),
    ("wide", 101, 2, "index"),
    ("wide", 34, 3, "index"),
    ("wide", 6000, 2, "index"),
]


@pytest.mark.parametrize(("shape", "n", "k", "path"), WIDE)
def test_wide_hierarchy_walks_answer(shape, n, k, path):
    expected = {
        "leaf_count": n,
        "idx": n - 1,
        "index": n - 1,
        "levels": [k, n * k],
        "xlsx": True,
    }[path]
    assert shape_run(shape, n, k, path) == ["ok", expected]


# Every interpreter the wheel supports must answer or raise RecursionError on a chain one level
# past the limit; a signal (the C stack running out) is the only wrong outcome. python-pptx itself
# dies with a signal on CPython 3.9 at limits 10000 and above, so the answer is not compared.
@pytest.mark.parametrize("limit", [1000, 10000])
@pytest.mark.parametrize(
    "path", ["depth", "leaf_count", "cat_leaf_count", "idx", "index", "levels", "xlsx"]
)
def test_deep_chain_never_signals(path, limit):
    result = shape_run("chain", limit + 1, 0, path, limit)
    assert result[0] in {"ok", "RecursionError"}
