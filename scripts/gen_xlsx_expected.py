#!/usr/bin/env python3
"""Expected chart workbooks from python-pptx 1.0.2's own workbook writers.

    gen_xlsx_expected.py           write tests/fixtures/xlsx/{cases.json,<case>.xlsx}
    gen_xlsx_expected.py --check   exit 1 if the stored inputs, refs or outcomes are stale

Each case builds a CategoryChartData / XyChartData / BubbleChartData, takes
`chart_data.xlsx_blob` (or the exception it raises) and records the writer input as the
Rust core receives it: values typed the way XlsxWriter's `Worksheet._write` dispatches
them, category levels as `Categories.levels` yields them, number formats as given. The
worksheet references come from the same writer object (`categories_ref`,
`series_name_ref`, `values_ref`, `x_values_ref`, `y_values_ref`, `bubble_sizes_ref`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import math
import pathlib
import sys
import warnings
import zipfile
from decimal import Decimal
from fractions import Fraction

import pptx
import xlsxwriter
from pptx.chart.data import BubbleChartData, CategoryChartData, XyChartData

REPO = pathlib.Path(__file__).resolve().parent.parent
OUT = REPO / "tests" / "fixtures" / "xlsx"
TZ = dt.timezone(dt.timedelta(hours=2))
TZ_ERROR = (
    "Excel doesn't support timezones in datetimes. Set the tzinfo in the datetime/time "
    "object to None or use the 'remove_timezone' Workbook() option"
)


def value(v):
    """Typed JSON for one `write()` token, in XlsxWriter's dispatch order."""
    t = type(v)
    if v is None:
        return {"t": "blank"}
    if t is bool:
        return {"t": "bool", "v": v}
    if t is Decimal:
        if v.is_snan():
            return {
                "t": "fail",
                "kind": "Value",
                "msg": "cannot convert signaling NaN to float",
            }
        if v.is_finite():
            sign, digits, exponent = v.as_tuple()
            return {
                "t": "decimal",
                "neg": bool(sign),
                "digits": "".join(map(str, digits)),
                "exp": exponent,
            }
        return {"t": "num", "v": repr(float(v))}
    if t in (float, int, Fraction):
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return {"t": "num", "v": repr(f)}
        return {"t": "num", "v": f}
    if t is str:
        return {"t": "str", "v": v}
    if t is dt.datetime:
        if v.tzinfo is not None:
            return {"t": "dtfail", "kind": "Type", "msg": TZ_ERROR}
        return {
            "t": "datetime",
            "v": [v.year, v.month, v.day, v.hour, v.minute, v.second, v.microsecond],
        }
    if t is dt.date:
        return {"t": "date", "v": [v.year, v.month, v.day]}
    if t is dt.time:
        if v.tzinfo is not None:
            return {"t": "dtfail", "kind": "Type", "msg": TZ_ERROR}
        return {"t": "time", "v": [v.hour, v.minute, v.second, v.microsecond]}
    if t is dt.timedelta:
        return {"t": "timedelta", "v": [v.days, v.seconds, v.microseconds]}
    raise TypeError(f"case uses a value the generator does not classify: {v!r}")


def num_format(nf):
    if isinstance(nf, str):
        return {"t": "text", "v": nf}
    try:
        return {"t": "index", "key": str(nf), "v": int(nf)}
    except Exception as exc:  # noqa: BLE001
        return {
            "t": "invalid",
            "key": str(nf),
            "kind": type(exc).__name__,
            "msg": str(exc),
        }


def outcome(fn):
    try:
        return {"ok": fn()}
    except Exception as exc:  # noqa: BLE001
        return {"error": [type(exc).__name__, str(exc)]}


def category_input(cd):
    cats = cd.categories
    levels = [[[off, value(label)] for off, label in level] for level in cats.levels]
    writer = cd._workbook_writer
    series = []
    refs = []
    for s in cd:
        series.append(
            {
                "name": value(s.name),
                "number_format": num_format(s.number_format),
                "values": [value(v) for v in s.values],
            }
        )
        refs.append(
            {
                "index": s.index,
                "len": len(s),
                "name_ref": outcome(lambda s=s: writer.series_name_ref(s)),
                "values_ref": outcome(lambda s=s: writer.values_ref(s)),
            }
        )
    return {
        "layout": "category",
        "categories": {
            "number_format": num_format(cats.number_format),
            "levels": levels,
        },
        "series": series,
        "depth": cats.depth,
        "leaf_count": cats.leaf_count,
        "categories_ref": outcome(lambda: writer.categories_ref),
        "refs": refs,
    }


def xy_input(cd, bubble):
    writer = cd._workbook_writer
    series = []
    refs = []
    for s in cd:
        entry = {
            "name": value(s.name),
            "number_format": num_format(s.number_format),
            "x_values": [value(v) for v in s.x_values],
            "y_values": [value(v) for v in s.y_values],
        }
        ref = {
            "index": s.index,
            "len": len(s),
            "data_point_offset": s.data_point_offset,
            "name_ref": outcome(lambda s=s: writer.series_name_ref(s)),
            "x_values_ref": outcome(lambda s=s: writer.x_values_ref(s)),
            "y_values_ref": outcome(lambda s=s: writer.y_values_ref(s)),
        }
        if bubble:
            entry["bubble_sizes"] = [value(v) for v in s.bubble_sizes]
            ref["bubble_sizes_ref"] = outcome(lambda s=s: writer.bubble_sizes_ref(s))
        series.append(entry)
        refs.append(ref)
    return {
        "layout": "bubble" if bubble else "xy",
        "number_format": num_format(cd.number_format),
        "series": series,
        "refs": refs,
    }


def cat(categories=(), series=(), number_format="General", cat_format=None):
    cd = CategoryChartData(number_format=number_format)
    if categories:
        cd.categories = categories
    if cat_format is not None:
        cd.categories.number_format = cat_format
    for s in series:
        cd.add_series(*s)
    return cd


MONTHS = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]


def w4():
    return cat(
        MONTHS,
        [
            (f"Series {i + 1}", [(i + 1) * 10 + j * 1.5 for j in range(12)])
            for i in range(4)
        ],
    )


def multilevel(depth3=False):
    cd = CategoryChartData()
    for region, cities in (("East", ["NY", "Boston", "Philly"]), ("West", ["LA"])):
        top = cd.add_category(region)
        for city in cities:
            sub = top.add_sub_category(city)
            if depth3:
                sub.add_sub_category(city + "-1")
                if city == "NY":
                    sub.add_sub_category(city + "-2")
    n = 5 if depth3 else 4
    cd.add_series("S1", list(range(n)))
    cd.add_series("S2", [None] * n)
    return cd


def non_uniform_depth():
    cd = CategoryChartData()
    cd.add_category("A").add_sub_category("a1")
    cd.add_category("B")
    cd.add_series("S1", (1, 2))
    return cd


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
]


def strings_case():
    cd = CategoryChartData()
    cd.categories = [f"c{i}" for i in range(len(TRICKY))]
    cd.add_series("tricky", TRICKY)
    cd.add_series("=NAME()", list(range(len(TRICKY))))
    cd.add_series("http://series.example/name", [1.0] * 3)
    cd.add_series("internal:Sheet1!B1", [2.0])
    cd.add_series("mailto:n@x.com", [3.0])
    return cd


def dates_case():
    cd = CategoryChartData()
    cd.categories = [dt.date(2020, 1, 2), dt.date(1900, 2, 28), dt.date(1900, 3, 1)]
    cd.add_series(dt.datetime(2020, 1, 1, 12, 30), (1, 2, 3))
    cd.add_series(
        "times",
        (
            dt.time(6, 0, 0, 500000),
            dt.timedelta(days=70, seconds=3600),
            dt.timedelta(-1, 43200),
        ),
    )
    return cd


def datetimes_case():
    cd = CategoryChartData()
    cd.categories = [
        dt.datetime(1900, 1, 1, 12),
        dt.datetime(1899, 12, 30, 6),
        dt.datetime(2024, 2, 29, 23, 59, 59, 999999),
    ]
    cd.add_series("S", (dt.date(2001, 1, 1), dt.datetime(1900, 1, 1), 3))
    return cd


def number_formats_case():
    cd = CategoryChartData(number_format="0.0%")
    cd.categories = ["a", "b"]
    cd.add_series("inherit", (0.1, 0.25))
    cd.add_series("inherit2", (0.5, 0.75))
    cd.add_series("zero", (1, 2), number_format="0")
    cd.add_series("general", (1, 2), number_format="General")
    cd.add_series("int14", (40000, 40001), number_format=14)
    cd.add_series("str14", (1, 2), number_format="14")
    cd.add_series("int0", (1, 2), number_format=0)
    cd.add_series("quoted", (1, 2), number_format='"$"#,##0.00;[Red]-"$"#,##0.00')
    cd.add_series("amp", (1, 2), number_format='0 "<&>"')
    cd.add_series("dup", (3, 4), number_format="0.0%")
    return cd


def wide(n):
    return cat(["a", "b"], [(f"S{i}", (i, i + 0.5)) for i in range(n)])


def spans_case():
    cd = CategoryChartData()
    cd.categories = [f"r{i}" for i in range(40)]
    cd.add_series("long", list(range(40)))
    cd.add_series("short", [1, 2, 3])
    cd.add_series("mid", list(range(20)))
    return cd


def numbers_case():
    cd = CategoryChartData()
    cd.categories = [1, 2.5, -3]
    cd.add_series(
        None,
        (
            1e16,
            1e-5,
            -0.0,
            2**60,
            Decimal("0.1"),
            Fraction(1, 3),
            123456789.123456789,
            5e-324,
        ),
    )
    cd.add_series(None, (True, False, None))
    return cd


DECIMALS = [
    "100.00",
    "1E+2",
    "-0.0",
    "1.23456789012345678901",
    "0E-10",
    "2.50",
    "0.1000000000000000055511151231257827",
    "9999999999999999.5",
    "12345678901234565",
    "-12.5E-3",
    "1E-400",
]


def decimals_case():
    cd = CategoryChartData()
    cd.categories = [Decimal("1.10"), Decimal("2E+1")]
    cd.add_series("decimals", [Decimal(d) for d in DECIMALS])
    return cd


def dynamic_no_strings():
    cd = CategoryChartData()
    cd.categories = [1, 2, 3]
    cd.add_series(None, ("=SEQUENCE(3)", 2, 3))
    return cd


def internal_links_only():
    cd = CategoryChartData()
    cd.categories = [1, 2]
    cd.add_series("internal:Sheet1!A1", ("internal:Sheet1!B2", 2))
    return cd


def xy(series, number_format="General", cls=XyChartData):
    cd = cls(number_format=number_format)
    for spec in series:
        name, points = spec[0], spec[1]
        kw = spec[2] if len(spec) > 2 else {}
        s = cd.add_series(name, **kw)
        for p in points:
            s.add_data_point(*p)
    return cd


CASES = {
    "cat_w4_4x12": w4,
    "cat_empty": lambda: CategoryChartData(),
    "cat_series_without_categories": lambda: cat((), [("S1", (1, 2)), ("S2", ())]),
    "cat_categories_without_series": lambda: cat(["a", "b", "c"]),
    "cat_missing_values": lambda: cat(
        ["a", "b", "c"], [("S1", (1, None, 3)), ("S2", (None,))]
    ),
    "cat_duplicate_labels": lambda: cat(
        ["a", "a", "b"], [("S", (1, 2, 3)), ("S", (4, 5, 6))]
    ),
    "cat_multilevel": multilevel,
    "cat_uneven_hierarchy": lambda: multilevel(depth3=True),
    "cat_non_uniform_depth": non_uniform_depth,
    "cat_dates": dates_case,
    "cat_datetimes": datetimes_case,
    "cat_number_formats": number_formats_case,
    "cat_explicit_category_format": lambda: cat(
        [dt.date(2021, 5, 6), dt.date(2021, 5, 7)], [("S", (1, 2))], cat_format="d-mmm"
    ),
    "cat_past_z": lambda: wide(30),
    "cat_past_zz": lambda: wide(705),
    "cat_strings_formula_url": strings_case,
    "cat_spans": spans_case,
    "cat_numbers": numbers_case,
    "cat_decimals": decimals_case,
    "cat_decimal_nan_raises": lambda: cat(["a", "b"], [("S", (1, Decimal("NaN")))]),
    "cat_decimal_snan_raises": lambda: cat(["a"], [("S", (Decimal("sNaN"),))]),
    "cat_decimal_overflow_raises": lambda: cat(["a"], [("S", (Decimal("1E+400"),))]),
    "cat_dynamic_no_strings": dynamic_no_strings,
    "cat_internal_links_only": internal_links_only,
    "cat_long_url_stops_column": lambda: cat(
        ["a", "b", "c"], [("S", (1, "http://x.example/" + "a" * 2070, 3))]
    ),
    "cat_long_string_truncated": lambda: cat(["a", "b"], [("S", ("é" * 32768, 2))]),
    "cat_nan_raises": lambda: cat(["a", "b"], [("S", (1, float("nan")))]),
    "cat_inf_raises": lambda: cat(["a"], [("S", (float("inf"),))]),
    "cat_timezone_raises": lambda: cat(
        [dt.datetime(2020, 1, 1, tzinfo=TZ)], [("S", (1,))]
    ),
    "cat_none_number_format_raises": lambda: cat(
        ["a"], [("S", (1,))], number_format=None
    ),
    "cat_file_url_index_error": lambda: cat(["a"], [("S", ("file://a",))]),
    "xy_basic": lambda: xy(
        [("S1", [(1, 2), (3, 4)]), ("S2", [(5, 6), (7, 8), (9, 10)])]
    ),
    "xy_number_formats": lambda: xy(
        [("S1", [(1, 2)], {"number_format": "0.00"}), ("S2", [(3, 4)])],
        number_format="0.0",
    ),
    "xy_missing_and_empty": lambda: xy([("S1", [(None, 2), (3, None)]), ("S2", [])]),
    "xy_empty": lambda: XyChartData(),
    "xy_name_url_and_formula": lambda: xy(
        [("http://n.example", [(1, "=B2*2")]), (dt.date(2020, 1, 1), [(2, 3)])]
    ),
    "bubble_basic": lambda: xy(
        [("B1", [(1, 2, 3), (4, 5, 6)]), ("B2", [(7, 8, 9)])], cls=BubbleChartData
    ),
    "bubble_formats_missing": lambda: xy(
        [("B1", [(1, None, 3)], {"number_format": "0%"}), ("B2", [])],
        number_format="#,##0",
        cls=BubbleChartData,
    ),
}


def build_case(name, make):
    cd = make()
    if isinstance(cd, BubbleChartData):
        inp = outcome(lambda: xy_input(cd, True))
    elif isinstance(cd, XyChartData):
        inp = outcome(lambda: xy_input(cd, False))
    else:
        inp = outcome(lambda: category_input(cd))
    result = outcome(lambda: cd.xlsx_blob)
    blob = result.pop("ok", None)
    return {"name": name, "input": inp, **result}, blob


def generate():
    cases, blobs = [], {}
    for name, make in CASES.items():
        case, blob = build_case(name, make)
        cases.append(case)
        if blob is not None:
            blobs[name] = blob
    doc = {
        "python_pptx": pptx.__version__,
        "xlsxwriter": xlsxwriter.__version__,
        "python": sys.version.split()[0],
        "cases": cases,
    }
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n", blobs


def canonical(fresh_cases, translate):
    """Fresh cases with CPython 3.9's "a number" worded as the stored 3.10+ "a real number".

    Only the fresh side is translated, and only on 3.9, so the stored text stays pinned exactly on
    every other interpreter.
    """
    if not translate:
        return fresh_cases
    text = json.dumps(fresh_cases).replace("or a number, not", "or a real number, not")
    return json.loads(text)


def same_cases(stored_cases, fresh_cases, translate=sys.version_info < (3, 10)):
    return stored_cases == canonical(fresh_cases, translate)


def members(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        return {n: z.read(n) for n in z.namelist() if n != "docProps/core.xml"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if pptx.__version__ != "1.0.2" or xlsxwriter.__version__ != "3.3.1":
        print("oracle must be python-pptx 1.0.2 with XlsxWriter 3.3.1", file=sys.stderr)
        return 2
    warnings.simplefilter("ignore")
    text, blobs = generate()
    if args.check:
        stale = []
        stored = json.loads((OUT / "cases.json").read_text("utf-8"))
        fresh = json.loads(text)
        for key in ("python_pptx", "xlsxwriter"):
            if stored[key] != fresh[key]:
                stale.append(key)
        if not same_cases(stored["cases"], fresh["cases"]):
            stale.append("cases.json")
        for name, blob in blobs.items():
            path = OUT / f"{name}.xlsx"
            if not path.is_file() or members(path.read_bytes()) != members(blob):
                stale.append(path.name)
        for name in stale:
            print(f"stale: {name}", file=sys.stderr)
        return 1 if stale else 0
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.xlsx"):
        old.unlink()
    (OUT / "cases.json").write_text(text, "utf-8")
    for name, blob in blobs.items():
        (OUT / f"{name}.xlsx").write_bytes(blob)
    print(
        f"wrote {len(CASES)} cases ({len(blobs)} workbooks) to {OUT.relative_to(REPO)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
