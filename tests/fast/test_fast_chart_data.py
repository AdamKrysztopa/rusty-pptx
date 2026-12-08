"""`fast.chart_data` of every input equals the chart caches python-pptx 1.0.2 reports for it, and
its CSV equals the one an independent `csv.writer` projection of those records writes."""

from __future__ import annotations

import collections
import copy
import csv
import functools
import io
import json
import pathlib
import re
import zipfile

import pytest
from rusty_pptx import fast

from tests import child_watch
from tests.fast import noncanonical, support
from tests.fast.tree import to_tree

ORACLE_FP7 = support.REPO / "tests" / "fast" / "oracle_fp7.py"
NUMBER_CODES = {"chart-x-not-numeric", "chart-bad-number"}
HEADER = [
    "plot_index",
    "plot_kind",
    "series_position",
    "series_index",
    "series_name",
    "point_index",
]


def ids(paths):
    return [
        p.name
        if p.is_absolute() and "tmp" in str(p)
        else str(p.relative_to(support.REPO))
        for p in paths
    ]


@functools.cache
def oracle_charts(path: pathlib.Path) -> dict:
    return support.run_oracle(path, ORACLE_FP7, mode="charts")


def expected_side(path):
    out = copy.deepcopy(oracle_charts(path)["charts"])
    for chart in out:
        chart.pop("errors")
        chart.pop("string_x")
    return out


def candidate_side(source):
    out = json.loads(json.dumps([to_tree(c) for c in fast.chart_data(source)]))
    for chart in out:
        chart.pop("diagnostics")
    return out


def differential(path, plant_candidate=None, plant_expected=None):
    expected = expected_side(path)
    candidate = candidate_side(path)
    if plant_candidate is not None:
        plant_candidate(candidate)
    if plant_expected is not None:
        plant_expected(expected)
    found = support.first_difference(candidate, expected, "charts")
    assert found is None, found


def all_inputs(fp7_charts):
    return [*support.inputs(), fp7_charts]


@pytest.fixture(scope="module")
def inputs(fp7_charts):
    return all_inputs(fp7_charts)


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_chart_data_equals_the_oracle(path):
    differential(path)


def test_generated_charts_equal_the_oracle(fp7_charts):
    differential(fp7_charts)


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_the_oracle_walk_does_not_mutate_the_package(path):
    assert oracle_charts(path)["changed_parts"] == []


def test_the_oracle_walk_of_the_generated_charts_does_not_mutate_the_package(
    fp7_charts,
):
    assert oracle_charts(fp7_charts)["changed_parts"] == []


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_the_oracle_walk_renames_no_part(path):
    assert oracle_charts(path)["renamed_parts"] == []


def test_the_oracle_walk_of_a_slide_with_a_custom_part_name_renames_nothing(
    fp7_charts_renamed,
):
    result = oracle_charts(fp7_charts_renamed)
    assert result["changed_parts"] == []
    assert result["renamed_parts"] == []
    assert {c["slide_index"] for c in result["charts"]} >= {0}
    differential(fp7_charts_renamed)


def test_a_walk_that_reads_prs_slides_is_caught_as_a_rename(
    fp7_charts_renamed, tmp_path
):
    script = noncanonical.reading_slides(
        ORACLE_FP7,
        tmp_path / "oracle_fp7.py",
        "    before = snapshot(prs)\n    found = walk(prs, verify=True)\n",
    )
    (tmp_path / "oracle_tree.py").write_bytes(
        (support.REPO / "tests" / "fast" / "oracle_tree.py").read_bytes()
    )
    result = support.run_oracle(fp7_charts_renamed, script, mode="charts")
    assert result["changed_parts"] == [], "the rename moved to `changed_parts`"
    assert result["renamed_parts"] == [noncanonical.ORACLE_RENAMED]


def number_diagnostics_expected(result):
    found = set()
    for chart in result["charts"]:
        for error in chart["errors"]:
            code = "chart-x-not-numeric" if error["kind"] == "x" else "chart-bad-number"
            found.add((code, chart["slide_index"], tuple(error["where"]["path"])))
    return found


def number_diagnostics_candidate(source):
    return {
        (d.code, d.slide_index, d.path)
        for chart in fast.chart_data(source)
        for d in chart.diagnostics
        if d.code in NUMBER_CODES
    }


def test_unreadable_points_are_diagnostics_at_the_series_the_oracle_failed_on(inputs):
    seen = 0
    for path in inputs:
        expected = number_diagnostics_expected(oracle_charts(path))
        assert number_diagnostics_candidate(path) == expected, path.name
        seen += len(expected)
    assert seen >= 2


def projection(chart) -> str:
    """The CSV the contract describes, written from an oracle record by `csv.writer`."""
    width = max(
        (
            len(row)
            for plot in chart["plots"]
            for row in plot["categories"]["flattened_labels"]
        ),
        default=0,
    )
    sink = io.StringIO(newline="")
    out = csv.writer(sink)
    out.writerow(
        [
            *HEADER,
            *(f"category_{n}" for n in range(1, width + 1)),
            "x",
            "value",
            "bubble_size",
        ]
    )
    for plot_at, plot in enumerate(chart["plots"]):
        labels = plot["categories"]["flattened_labels"]
        for series_at, series in enumerate(plot["series"]):
            vectors = [
                series["x_values"] or [],
                series["values"],
                series["bubble_sizes"] or [],
            ]
            rows = max(len(labels), *map(len, vectors))
            for point in range(rows):
                cats = list(labels[point]) if point < len(labels) else []
                cats += [""] * (width - len(cats))
                numbers = [v[point] if point < len(v) else None for v in vectors]
                out.writerow(
                    [
                        plot_at,
                        plot["kind"],
                        series_at,
                        series["index"],
                        series["name"],
                        point,
                        *cats,
                        *numbers,
                    ]
                )
    return sink.getvalue()


def test_csv_equals_the_projection_of_the_oracle_records(inputs):
    rows = 0
    for path in inputs:
        records = oracle_charts(path)["charts"]
        found = fast.chart_data(path)
        assert len(found) == len(records)
        for data, record in zip(found, records):
            assert data.to_csv() == projection(record), (path.name, record["path"])
            rows += len(list(csv.reader(io.StringIO(data.to_csv(), newline="")))) - 1
    assert rows > 100


def numeric(vector) -> int:
    return sum(v is not None for v in vector or [])


def count_records(charts, total) -> None:
    """Add what `charts` (oracle records) really contain to `total`: numeric slots by plot kind,
    sparse gaps apart from points python-pptx rejected, and the series that have every number
    their plot kind needs."""
    parts = collections.Counter((c["slide_index"], c["partname"]) for c in charts)
    total["frames sharing a part"] += sum(1 for n in parts.values() if n > 1)
    for chart in charts:
        total["charts"] += 1
        total["nested chart frames"] += len(chart["path"]) > 1
        total["combo charts"] += len(chart["plots"]) > 1
        for fmt in chart["number_formats"]:
            total[f"format {fmt['source']}"] += 1
            total["explicit empty format"] += fmt["code"] == ""
        rejected = {
            (tuple(e["where"]["path"]), e["kind"], e["index"]) for e in chart["errors"]
        }
        for plot in chart["plots"]:
            kind = plot["kind"]
            depth = plot["categories"]["depth"]
            total["single-level categories"] += depth == 1 and bool(
                plot["categories"]["labels"]
            )
            total["multi-level categories"] += depth > 1
            order = [s["index"] for s in plot["series"]]
            total["series out of idx order"] += order != sorted(order)
            for s in plot["series"]:
                total["series"] += 1
                vectors = {
                    "y": s["values"],
                    "x": s["x_values"],
                    "size": s["bubble_sizes"],
                }
                gaps = {}
                for name, vector in vectors.items():
                    total[f"{kind} numeric {name} slots"] += numeric(vector)
                    gaps[name] = sum(
                        v is None and (tuple(s["path"]), name, at) not in rejected
                        for at, v in enumerate(vector or [])
                    )
                total["numeric values"] += numeric(s["values"])
                total["sparse gaps"] += gaps["y"]
                total["sparse X"] += gaps["x"] > 0
                total["empty value caches"] += s["values"] == []
                has = {name: numeric(vector) > 0 for name, vector in vectors.items()}
                total["scatter X/Y"] += kind == "XyPlot" and has["x"] and has["y"]
                total["bubble X/Y/size"] += (
                    kind == "BubblePlot" and has["x"] and has["y"] and has["size"]
                )
                total["present X without points"] += s["x_values"] == []
                total["absent X"] += s["x_values"] is None
        for where in chart["string_x"]:
            (series,) = [
                s
                for plot in chart["plots"]
                for s in plot["series"]
                if s["path"] == where
            ]
            total["string X accepted"] += numeric(series["x_values"]) > 0
        total["string X rejected"] += sum(e["kind"] == "x" for e in chart["errors"])
        total["Y rejected"] += sum(e["kind"] == "y" for e in chart["errors"])
        total["size rejected"] += sum(e["kind"] == "size" for e in chart["errors"])


def counts(inputs) -> dict[str, int]:
    total: collections.Counter = collections.Counter()
    for path in inputs:
        count_records(oracle_charts(path)["charts"], total)
        for data in fast.chart_data(path):
            total["unsupported plots skipped"] += sum(
                d.code == "chart-unknown-plot" for d in data.diagnostics
            )
    return dict(total)


REQUIRED = [
    "charts",
    "nested chart frames",
    "frames sharing a part",
    "combo charts",
    "unsupported plots skipped",
    "series out of idx order",
    "single-level categories",
    "multi-level categories",
    "format cat",
    "format val",
    "format yVal",
    "format xVal",
    "format bubbleSize",
    "explicit empty format",
    "numeric values",
    "sparse gaps",
    "scatter X/Y",
    "bubble X/Y/size",
    "XyPlot numeric x slots",
    "XyPlot numeric y slots",
    "BubblePlot numeric x slots",
    "BubblePlot numeric y slots",
    "BubblePlot numeric size slots",
    "string X accepted",
    "string X rejected",
    "Y rejected",
    "empty value caches",
    "present X without points",
    "absent X",
    "sparse X",
]


def record(kind, x, y, size, errors=()):
    series = {
        "path": [0, 0, 0],
        "index": 0,
        "values": y,
        "x_values": x,
        "bubble_sizes": size,
    }
    plot = {
        "kind": kind,
        "categories": {"depth": 1, "labels": ["a"]},
        "series": [series],
    }
    return {
        "slide_index": 0,
        "partname": "/ppt/charts/chart1.xml",
        "path": [0],
        "plots": [plot],
        "number_formats": [],
        "errors": list(errors),
        "string_x": [],
    }


def counted(*charts) -> dict:
    total: collections.Counter = collections.Counter()
    count_records(list(charts), total)
    return total


def test_a_bubble_series_with_an_empty_x_cache_is_not_credited_as_a_bubble_series():
    empty_x = counted(record("BubblePlot", [], [1.0], [2.0]))
    assert empty_x["bubble X/Y/size"] == 0
    assert empty_x["BubblePlot numeric x slots"] == 0
    assert empty_x["BubblePlot numeric y slots"] == 1
    whole = counted(record("BubblePlot", [3.0], [1.0], [2.0]))
    assert whole["bubble X/Y/size"] == 1
    assert whole["BubblePlot numeric x slots"] == 1
    assert whole["BubblePlot numeric size slots"] == 1


def test_a_scatter_series_needs_numeric_x_and_y_slots():
    assert counted(record("XyPlot", [None, None], [1.0], None))["scatter X/Y"] == 0
    assert counted(record("XyPlot", [1.0], [None], None))["scatter X/Y"] == 0
    assert counted(record("XyPlot", [1.0], [2.0], None))["scatter X/Y"] == 1


def test_a_rejected_point_is_not_a_sparse_gap():
    rejected = {"where": {"path": [0, 0, 0]}, "kind": "y", "index": 1}
    total = counted(record("XyPlot", [1.0, 2.0], [1.0, None, None], None, [rejected]))
    assert total["Y rejected"] == 1
    assert total["sparse gaps"] == 1


def test_every_quantity_is_present_in_the_compared_inputs(inputs):
    total = counts(inputs)
    assert [key for key in REQUIRED if not total.get(key)] == [], total


def each_series(charts):
    for at, chart in enumerate(charts):
        for p_at, plot in enumerate(chart["plots"]):
            for s_at, series in enumerate(plot["series"]):
                yield f"charts[{at}].plots[{p_at}].series[{s_at}]", series


def plant_address(charts):
    charts[0]["path"][-1] += 1
    return f"charts[0].path[{len(charts[0]['path']) - 1}]"


def plant_slide(charts):
    charts[0]["slide_index"] += 1
    return "charts[0].slide_index"


def first_format(charts):
    at = next(n for n, c in enumerate(charts) if c["number_formats"])
    return at, charts[at]["number_formats"][0]


def plant_format(charts):
    at, fmt = first_format(charts)
    fmt["code"] += "x"
    return f"charts[{at}].number_formats[0].code"


def plant_format_source(charts):
    at, fmt = first_format(charts)
    fmt["source"] = "other"
    return f"charts[{at}].number_formats[0].source"


def plant_x_point(charts):
    for where, series in each_series(charts):
        if series["x_values"]:
            series["x_values"][0] = (series["x_values"][0] or 0.0) + 1.0
            return f"{where}.x_values[0]"
    raise AssertionError("no X values")


def plant_dropped_chart(charts):
    charts.pop()
    return "charts"


def plant_retyped_value(charts):
    """A whole-number float becomes the equal `int`: only the type changes."""
    for where, series in each_series(charts):
        for at, value in enumerate(series["values"]):
            if isinstance(value, float) and value == int(value):
                series["values"][at] = int(value)
                assert series["values"][at] == value
                return f"{where}.values[{at}]"
    raise AssertionError("no whole-number value")


PLANTS = [
    plant_address,
    plant_slide,
    plant_format,
    plant_format_source,
    plant_x_point,
    plant_dropped_chart,
    plant_retyped_value,
]


def difference_after(path, plant, side):
    """`(where the plant changed one side, the first difference the comparison finds)`."""
    expected = expected_side(path)
    candidate = candidate_side(path)
    where = plant(candidate if side == "candidate" else expected)
    return where, support.first_difference(candidate, expected, "charts")


@pytest.mark.parametrize("side", ["candidate", "expected"])
@pytest.mark.parametrize("plant", PLANTS, ids=[p.__name__ for p in PLANTS])
def test_a_planted_change_fails_the_comparison_at_the_planted_path(
    fp7_charts, plant, side
):
    differential(fp7_charts)
    where, found = difference_after(fp7_charts, plant, side)
    assert found is not None, f"{where} was not caught"
    assert found.startswith(f"{where}:") or where == "charts", (where, found)
    if plant is plant_retyped_value:
        assert "int" in found and "float" in found, found
    if plant is plant_dropped_chart:
        assert "items !=" in found, found


def test_the_comparison_tells_an_integer_from_the_float_it_equals():
    assert support.first_difference([4], [4.0], "x") is not None
    assert support.first_difference([4.0], [4.0], "x") is None


def test_a_planted_csv_difference_is_caught(fp7_charts):
    record = oracle_charts(fp7_charts)["charts"][0]
    csv_text = fast.chart_data(fp7_charts)[0].to_csv()
    assert csv_text == projection(record)
    changed = copy.deepcopy(record)
    changed["plots"][0]["series"][0]["values"][0] = 123.0
    assert csv_text != projection(changed)
    assert csv_text != projection(record).replace("\r\n", "\n")


# ---- inputs and failure modes


def sources(path):
    data = path.read_bytes()
    handle = open(path, "rb")  # noqa: SIM115
    return {
        "str": str(path),
        "path": path,
        "bytes": data,
        "bytearray": bytearray(data),
        "memoryview": memoryview(data),
        "BytesIO": io.BytesIO(data),
        "file": handle,
    }, handle


def test_every_source_form_gives_the_same_charts(fp7_charts):
    forms, handle = sources(fp7_charts)
    try:
        trees = {
            name: [to_tree(c) for c in fast.chart_data(src)]
            for name, src in forms.items()
        }
    finally:
        handle.close()
    reference = trees.pop("str")
    assert len(reference) == 10
    for name, tree in trees.items():
        assert tree == reference, name


def test_csv_can_be_built_again_after_the_input_closed(fp7_charts):
    handle = open(fp7_charts, "rb")  # noqa: SIM115
    charts = fast.chart_data(handle)
    handle.close()
    first = [c.to_csv() for c in charts]
    assert first == [c.to_csv() for c in charts]
    assert all(
        isinstance(text, str) and text.startswith("plot_index,") for text in first
    )


def test_a_deck_with_no_slides_or_no_charts_gives_an_empty_tuple(fp7_charts, generated):
    def drop_slide_ids(data):
        return re.sub(rb"<p:sldId [^>]*/>", b"", data)

    empty = support.rewrite(fp7_charts, {"ppt/presentation.xml": drop_slide_ids})
    assert fast.chart_data(empty) == ()
    assert fast.chart_data(support.DECK300) == ()
    with zipfile.ZipFile(generated) as z:
        assert z.namelist()
    assert isinstance(fast.chart_data(support.CHARTS), tuple)


def test_path_and_input_errors_keep_their_types(fp7_charts, tmp_path):
    with pytest.raises(FileNotFoundError):
        fast.chart_data(tmp_path / "missing.pptx")
    with pytest.raises(IsADirectoryError):
        fast.chart_data(tmp_path)
    with pytest.raises(fast.ParseError):
        fast.chart_data(b"not a zip")
    with pytest.raises(TypeError):
        fast.chart_data(12)
    with pytest.raises(TypeError):
        fast.chart_data(fp7_charts, strict=True)


def test_an_opaque_workbook_changes_nothing(fp7_charts):
    with zipfile.ZipFile(fp7_charts) as z:
        books = [n for n in z.namelist() if n.startswith("ppt/embeddings/")]
    assert len(books) >= 5
    junk = support.rewrite(
        fp7_charts, {name: (lambda _: b"\x00junk") for name in books}
    )
    assert junk != fp7_charts.read_bytes()
    plain = fast.chart_data(fp7_charts)
    other = fast.chart_data(junk)
    assert [to_tree(c) for c in plain] == [to_tree(c) for c in other]
    assert [c.to_csv() for c in plain] == [c.to_csv() for c in other]


def test_a_cache_over_the_point_limit_is_a_parse_error_on_a_numeric_and_a_string_x_cache(
    fp7_charts,
):
    over = b'<c:ptCount val="1000001"/>'
    for member, old in (
        ("ppt/charts/chart1.xml", b'<c:ptCount val="3"/>'),
        ("ppt/charts/chart5.xml", b'<c:ptCount val="6"/>'),
    ):
        data = support.rewrite(fp7_charts, {member: support.replace_once(old, over)})
        with pytest.raises(fast.ParseError, match="limit"):
            fast.chart_data(data)


def test_a_chart_reference_that_cannot_be_resolved_is_a_parse_error(fp7_charts):
    def drop_chart_rels(data):
        return re.sub(rb'<Relationship [^>]*relationships/chart"[^>]*/>', b"", data)

    data = support.rewrite(
        fp7_charts, {"ppt/slides/_rels/slide1.xml.rels": drop_chart_rels}
    )
    with pytest.raises(fast.ParseError, match="not in the part"):
        fast.chart_data(data)
    assert fast.parse(data).slides[0].shapes


def test_a_slide_list_entry_without_a_part_is_a_parse_error(fp7_charts):
    def dangle(data):
        return data.replace(
            b"</p:sldIdLst>", b'<p:sldId id="900" r:id="rIdGone"/></p:sldIdLst>'
        )

    data = support.rewrite(fp7_charts, {"ppt/presentation.xml": dangle})
    with pytest.raises(fast.ParseError, match="no slide part"):
        fast.chart_data(data)
    assert any(d.code == "dangling-rel" for d in fast.parse(data).diagnostics)


# ---- the schema


def test_the_result_classes_are_final_constructorless_and_frozen(fp7_charts):
    for name in ("ChartData", "ChartNumberFormat"):
        cls = getattr(fast, name)
        assert (cls.__name__, cls.__qualname__, cls.__module__) == (
            name,
            name,
            "rusty_pptx.fast",
        )
        with pytest.raises(TypeError):
            cls()
        with pytest.raises(TypeError):
            type("Sub", (cls,), {})
    first = fast.chart_data(fp7_charts)[0]
    with pytest.raises(AttributeError):
        first.path = ()
    with pytest.raises(AttributeError):
        first.number_formats[0].code = ""
    fresh = fast.chart_data(fp7_charts)[0]
    assert first is not fresh
    assert first == fresh
    assert hash(first) == hash(fresh)
    assert isinstance(first.plots, tuple)
    assert isinstance(first.number_formats, tuple)
    assert isinstance(first.diagnostics, tuple)


def test_the_repr_of_a_result_with_hostile_text_stays_on_one_line(fp7_charts):
    def hostile(data):
        return data.replace(b"0.000", b"A&#10;B&#13;C")

    data = support.rewrite(fp7_charts, {"ppt/charts/chart3.xml": hostile})
    codes = [f for c in fast.chart_data(data) for f in c.number_formats]
    shown = [repr(f) for f in codes if "\n" in f.code or "\r" in f.code]
    assert shown
    for text in [*shown, *(repr(c) for c in fast.chart_data(data))]:
        assert "\n" not in text and "\r" not in text


def test_the_module_surface_names_the_new_pieces():
    assert fast.chart_data.__module__ == "rusty_pptx.fast"
    assert fast.chart_data.__name__ == "chart_data"
    assert {"chart_data", "ChartData", "ChartNumberFormat"} <= set(fast.__all__)


def test_the_export_schema_agrees_with_what_the_oracle_found(fp7_charts):
    first = fast.chart_data(fp7_charts)[0]
    tree = to_tree(first)
    assert list(tree) == [
        "_",
        "slide_index",
        "slide_id",
        "path",
        "partname",
        "chart_type",
        "plots",
        "number_formats",
        "diagnostics",
        "title",
    ]
    assert tree["chart_type"] == "LINE_MARKERS"
    assert [d["code"] for d in tree["diagnostics"]] == ["chart-unknown-plot"]
    assert tree["diagnostics"][0]["path"] == list(first.path)


# ---- the oracle's own cross-check stays out of the timed walk

DRIVER = (
    "import sys; sys.path.insert(0, sys.argv[1]); import oracle_fp7; "
    "from pptx import Presentation; "
    "print(len(oracle_fp7.walk(Presentation(sys.argv[2]))))"
)
REVERSED_VALUES = (
    "        values = list(ser.values)\n",
    "        values = list(ser.values)[::-1]\n",
)


def disagreeing_oracle(tmp_path):
    source = ORACLE_FP7.read_text("utf-8")
    old, new = REVERSED_VALUES
    assert source.count(old) == 1
    (tmp_path / "oracle_fp7.py").write_text(source.replace(old, new), "utf-8")
    (tmp_path / "oracle_tree.py").write_bytes(
        (support.REPO / "tests" / "fast" / "oracle_tree.py").read_bytes()
    )
    return tmp_path / "oracle_fp7.py"


def test_the_correctness_walk_cross_checks_values_against_the_cache_points(
    fp7_charts, tmp_path
):
    script = disagreeing_oracle(tmp_path)
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), "charts", str(fp7_charts)]
        + [str(tmp_path / "out.json")],
        support.ORACLE_TIMEOUT,
    )
    assert verdict.kind != "ok"
    assert "AssertionError" in verdict.stderr


def test_the_timed_walk_reads_each_cache_once(fp7_charts, tmp_path):
    script = disagreeing_oracle(tmp_path)
    verdict = child_watch.run(
        [support.oracle_python(), "-I", "-c", DRIVER, str(script.parent)]
        + [str(fp7_charts)],
        support.ORACLE_TIMEOUT,
    )
    assert verdict.kind == "ok", verdict.stderr[-1500:]
    assert int(verdict.stdout) == 10
