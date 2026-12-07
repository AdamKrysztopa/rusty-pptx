"""Rust chart workbooks against python-pptx 1.0.2's own writers (tests/fixtures/xlsx).

The public writer is compared against the recorded ZIP entries and upstream exceptions.
The core example also runs the T05 workbook-fact comparison through openpyxl.
"""

from __future__ import annotations

import io
import json
import pathlib
import subprocess
import warnings
import zipfile
from types import SimpleNamespace

import pytest
from oracle.canon.compare import _compare_workbooks

REPO = pathlib.Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "fixtures" / "xlsx"
CASES = json.loads((FIXTURES / "cases.json").read_text("utf-8"))["cases"]


@pytest.fixture(scope="module")
def rust_out(tmp_path_factory):
    out = tmp_path_factory.mktemp("xlsx")
    subprocess.run(
        [
            "cargo",
            "run",
            "--quiet",
            "--locked",
            "-p",
            "rusty-pptx-core",
            "--example",
            "xlsx_cases",
            "--",
            str(out),
        ],
        cwd=REPO,
        check=True,
    )
    return out


def members(blob: bytes) -> list[tuple[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        assert z.testzip() is None
        return [(entry.filename, z.read(entry)) for entry in z.infolist()]


WRITTEN = [c for c in CASES if "ok" in c["input"] and "error" not in c]


@pytest.mark.parametrize("case", WRITTEN, ids=[c["name"] for c in WRITTEN])
def test_workbook_facts_equal_upstream(case, rust_out):
    name = case["name"]
    got = (rust_out / f"{name}.xlsx").read_bytes()
    want = (FIXTURES / f"{name}.xlsx").read_bytes()
    members(got)
    diffs = []
    _compare_workbooks(name, got, want, diffs)
    assert diffs == []


def test_upstream_errors_outside_the_writer_are_recorded():
    blocked = {c["name"]: c["input"]["error"] for c in CASES if "error" in c["input"]}
    assert blocked == {
        "cat_non_uniform_depth": ["ValueError", "category depth not uniform"]
    }


def test_core_timestamp_is_fixed(rust_out):
    core = dict(members((rust_out / "cat_w4_4x12.xlsx").read_bytes()))[
        "docProps/core.xml"
    ]
    assert core.count(b">1980-01-01T00:00:00Z<") == 2


def _py_value(node: dict):
    import datetime
    from decimal import Decimal

    tag = node["t"]
    if tag == "blank":
        return None
    if tag == "bool":
        return node["v"]
    if tag == "num":
        v = node["v"]
        return float(v) if isinstance(v, str) else v
    if tag == "decimal":
        sign = "-" if node["neg"] else ""
        digits = node["digits"]
        exp = node["exp"]
        return Decimal(f"{sign}{digits}e{exp}")
    if tag == "str":
        return node["v"]
    if tag == "date":
        return datetime.date(*node["v"])
    if tag == "datetime":
        return datetime.datetime(*node["v"])
    if tag == "time":
        return datetime.time(*node["v"])
    if tag == "timedelta":
        days, seconds, microseconds = node["v"]
        return datetime.timedelta(days=days, seconds=seconds, microseconds=microseconds)
    if tag == "fail" and "signaling NaN" in node.get("msg", ""):
        return Decimal("sNaN")
    if tag == "dtfail":
        return datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
    raise AssertionError(f"unsupported case token: {node!r}")


def _py_num_format(node: dict):
    tag = node["t"]
    if tag == "text":
        return node["v"]
    if tag == "index":
        return node["v"]
    if tag == "invalid":
        return None
    raise AssertionError(f"unsupported number format: {node!r}")


def _mask_core(data: bytes) -> bytes:
    import re

    return re.sub(
        rb"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z",
        b"0000-00-00T00:00:00Z",
        data,
    )


def _build_chart_data(inp: dict):
    from rusty_pptx.chart.data import BubbleChartData, CategoryChartData, XyChartData

    layout = inp["layout"]
    if layout == "category":
        has_none_fmt = any(s["number_format"]["t"] == "invalid" for s in inp["series"])
        cd = CategoryChartData(number_format=None if has_none_fmt else "General")
        cats = inp["categories"]
        levels = cats["levels"]
        if len(levels) == 1:
            for _, label in levels[0]:
                cd.add_category(_py_value(label))
        else:
            # Reconstruct multi-level tree from (leaf_idx, label) spans: levels are deepest-first.
            top_to_bottom = list(reversed(levels))

            def add_children(parent, lvl_idx: int, start: int, end: int) -> None:
                level = top_to_bottom[lvl_idx]
                entries = [(idx, label) for idx, label in level if start <= idx < end]
                for i, (idx, label) in enumerate(entries):
                    next_end = entries[i + 1][0] if i + 1 < len(entries) else end
                    if parent is None:
                        node = cd.add_category(_py_value(label))
                    else:
                        node = parent.add_sub_category(_py_value(label))
                    if lvl_idx + 1 < len(top_to_bottom):
                        add_children(node, lvl_idx + 1, idx, next_end)

            add_children(None, 0, 0, inp["leaf_count"])
        cd.categories.number_format = _py_num_format(cats["number_format"])
        for ser in inp["series"]:
            cd.add_series(
                _py_value(ser["name"]),
                [_py_value(v) for v in ser["values"]],
                _py_num_format(ser["number_format"]),
            )
        return cd
    if layout == "xy":
        cd = XyChartData(number_format=_py_num_format(inp["number_format"]))
        for ser in inp["series"]:
            s = cd.add_series(
                _py_value(ser["name"]),
                number_format=_py_num_format(ser["number_format"]),
            )
            for x, y in zip(ser["x_values"], ser["y_values"]):
                s.add_data_point(_py_value(x), _py_value(y))
        return cd
    if layout == "bubble":
        cd = BubbleChartData(number_format=_py_num_format(inp["number_format"]))
        for ser in inp["series"]:
            s = cd.add_series(
                _py_value(ser["name"]),
                number_format=_py_num_format(ser["number_format"]),
            )
            for x, y, sz in zip(ser["x_values"], ser["y_values"], ser["bubble_sizes"]):
                s.add_data_point(_py_value(x), _py_value(y), _py_value(sz))
        return cd
    raise AssertionError(f"unknown layout {layout!r}")


OK_INPUTS = [c for c in CASES if "ok" in c["input"]]


@pytest.mark.parametrize("case", OK_INPUTS, ids=[c["name"] for c in OK_INPUTS])
def test_production_writers_match_upstream_byte_for_byte(case):
    """T30b-196 (p34-R4, S181): feed cases.json through rusty_pptx's public writers."""
    name = case["name"]
    cd = _build_chart_data(case["input"]["ok"])
    if "error" in case:
        exc_name, exc_msg = case["error"]
        if exc_msg.startswith("int() argument must be") and "not 'NoneType'" in exc_msg:
            try:
                int(None)
            except TypeError as expected:
                exc_msg = str(expected)
        with pytest.raises(Exception) as exc_info:
            _ = cd.xlsx_blob
        assert type(exc_info.value).__name__ == exc_name
        assert str(exc_info.value) == exc_msg
        return

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        got_blob = cd.xlsx_blob
    if name == "cat_long_url_stops_column":
        assert any(
            issubclass(w.category, UserWarning)
            and "exceeds Excel's limit for URLs" in str(w.message)
            for w in caught
        ), caught
    got = members(got_blob)
    want = members((FIXTURES / f"{name}.xlsx").read_bytes())
    got_names = [member_name for member_name, _ in got]
    want_names = [member_name for member_name, _ in want]
    assert got_names == want_names, (name, got_names, want_names)
    for (member_name, got_bytes), (_, want_bytes) in zip(got, want):
        if member_name == "docProps/core.xml":
            assert _mask_core(got_bytes) == _mask_core(want_bytes), (name, member_name)
        else:
            assert got_bytes == want_bytes, (name, member_name)


def test_production_comparison_rejects_an_identical_duplicate_member(monkeypatch):
    case = next(case for case in WRITTEN if case["name"] == "cat_w4_4x12")
    workbook = io.BytesIO((FIXTURES / f"{case['name']}.xlsx").read_bytes())
    with zipfile.ZipFile(workbook, "a") as archive:
        sheet = "xl/worksheets/sheet1.xml"
        with pytest.warns(UserWarning, match="Duplicate name"):
            archive.writestr(sheet, archive.read(sheet))
    monkeypatch.setitem(
        globals(),
        "_build_chart_data",
        lambda _: SimpleNamespace(xlsx_blob=workbook.getvalue()),
    )
    with pytest.raises(AssertionError):
        test_production_writers_match_upstream_byte_for_byte(case)
