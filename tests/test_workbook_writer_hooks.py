"""The chart workbook writers' XlsxWriter-facing members against python-pptx 1.0.2.

A subclass that overrides one writes through XlsxWriter, so these run both libraries in one
process (XlsxWriter is no dependency of rusty_pptx, and the differential workers have none).
`docProps/core.xml` is left out: XlsxWriter stamps it with the time of the write.
"""

from __future__ import annotations

import contextlib
import inspect
import io
import subprocess
import sys
import textwrap
import zipfile

import pptx.chart.data
import pptx.chart.xlsx
import pytest
import rusty_pptx.chart.data
import rusty_pptx.chart.xlsx
import xlsxwriter

SIDES = (
    (pptx.chart.data, pptx.chart.xlsx),
    (rusty_pptx.chart.data, rusty_pptx.chart.xlsx),
)


def parts(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        return {
            name: archive.read(name)
            for name in archive.namelist()
            if name != "docProps/core.xml"
        }


def category_data(data):
    chart = data.CategoryChartData(number_format="0.0")
    region = chart.add_category("North")
    region.add_sub_category("a")
    region.add_sub_category("b")
    chart.add_category("South").add_sub_category("c")
    chart.add_series("One", (1, 2.5, None))
    chart.add_series("Two", (4, 5, 6), number_format="0%")
    return chart


def xy_data(data):
    chart = data.XyChartData()
    for name in ("S", "T"):
        series = chart.add_series(name, number_format="0.00")
        series.add_data_point(1, 2)
        series.add_data_point(3, 4)
    return chart


def bubble_data(data):
    chart = data.BubbleChartData()
    series = chart.add_series("B")
    series.add_data_point(1, 2, 3)
    return chart


KINDS = {
    "category": ("CategoryWorkbookWriter", category_data),
    "xy": ("XyWorkbookWriter", xy_data),
    "bubble": ("BubbleWorkbookWriter", bubble_data),
}


def populate_and_add(base, seen):
    class Own(base):
        def _populate_worksheet(self, workbook, worksheet):
            seen.append((type(workbook).__name__, type(worksheet).__name__))
            super()._populate_worksheet(workbook, worksheet)
            worksheet.write("J1", "extra", workbook.add_format({"bold": True}))
            worksheet.freeze_panes(1, 0)

    return Own


def populate_only(base, seen):
    class Own(base):
        def _populate_worksheet(self, workbook, worksheet):
            seen.append("own")
            worksheet.write(0, 0, self._chart_data.number_format)

    return Own


def open_another_sheet(base, seen):
    class Own(base):
        @contextlib.contextmanager
        def _open_worksheet(self, xlsx_file):
            with super()._open_worksheet(xlsx_file) as (workbook, worksheet):
                yield workbook, worksheet
                workbook.add_worksheet("Later").write(0, 0, "later")
                seen.append("closed after")

    return Own


def category_columns(base, seen):
    class Own(base):
        def _write_categories(self, workbook, worksheet):
            seen.append("categories")
            super()._write_categories(workbook, worksheet)

        def _write_cat_column(self, worksheet, col, level, num_format):
            seen.append(("column", col, list(level)))
            super()._write_cat_column(worksheet, col + 3, level, num_format)

        def _write_series(self, workbook, worksheet):
            seen.append("series")
            super()._write_series(workbook, worksheet)

    return Own


def row_offsets(base, seen):
    class Own(base):
        def series_table_row_offset(self, series):
            seen.append(series.index)
            return super().series_table_row_offset(series) + 4

        def _populate_worksheet(self, workbook, worksheet):
            super()._populate_worksheet(workbook, worksheet)

    return Own


CASES = [
    (kind, shape)
    for kind in KINDS
    for shape in (populate_and_add, populate_only, open_another_sheet)
]
CASES += [
    ("category", category_columns),
    ("xy", row_offsets),
    ("bubble", row_offsets),
]


@pytest.mark.parametrize(("kind", "shape"), CASES)
def test_a_subclass_hook_writes_the_workbook_python_pptx_writes(kind, shape):
    results = []
    for data, xlsx in SIDES:
        name, build = KINDS[kind]
        seen = []
        writer = shape(getattr(xlsx, name), seen)(build(data))
        results.append((parts(writer.xlsx_blob), seen))
    assert results[1] == results[0]
    assert results[0][1], "the hook did not run"


def outcome(call):
    try:
        return call()
    except Exception as error:  # noqa: BLE001
        return type(error).__name__, str(error)


@pytest.mark.parametrize("kind", KINDS)
def test_the_members_work_when_called_directly(kind):
    results = []
    for data, xlsx in SIDES:
        name, build = KINDS[kind]
        writer = getattr(xlsx, name)(build(data))
        stream = io.BytesIO()
        with writer._open_worksheet(stream) as (workbook, worksheet):
            writer._populate_worksheet(workbook, worksheet)
        results.append(parts(stream.getvalue()))
    assert results[1] == results[0]


def test_hooks_assigned_to_an_instance_and_a_base_subclass_are_called():
    results = []
    for data, xlsx in SIDES:
        writer = xlsx.CategoryWorkbookWriter(category_data(data))
        writer._write_series = lambda workbook, worksheet: worksheet.write(0, 9, "mine")

        class FromBase(xlsx._BaseWorkbookWriter):
            def _populate_worksheet(self, workbook, worksheet):
                worksheet.write(1, 1, 5)

        results.append((parts(writer.xlsx_blob), parts(FromBase(None).xlsx_blob)))
    assert results[1] == results[0]


def failing_and_swallowing(data, xlsx):
    log = []

    class Own(xlsx.CategoryWorkbookWriter):
        def _populate_worksheet(self, workbook, worksheet):
            log.append(workbook)
            raise KeyError("stop")

    class Swallows(Own):
        @contextlib.contextmanager
        def _open_worksheet(self, xlsx_file):
            xlsx_file.write(b"partial")
            try:
                with super()._open_worksheet(xlsx_file) as pair:
                    yield pair
            except KeyError:
                pass

    result = (
        outcome(lambda: Own(category_data(data)).xlsx_blob),
        outcome(lambda: Swallows(category_data(data)).xlsx_blob),
        [workbook.fileclosed for workbook in log],
    )
    for workbook in log:
        workbook.close()
    return result


def test_a_failing_hook_leaves_the_workbook_unclosed_and_propagates():
    upstream, ours = (failing_and_swallowing(*side) for side in SIDES)
    assert ours == upstream
    assert upstream == (("KeyError", "'stop'"), b"partial", [False, False])


def test_the_base_hooks_without_a_subclass():
    results = []
    for data, xlsx in SIDES:
        writer = xlsx._BaseWorkbookWriter(category_data(data))
        results.append(
            (
                outcome(lambda w=writer: w.xlsx_blob),
                outcome(lambda w=writer: w._populate_worksheet(None, None)),
            )
        )
    assert results[1] == results[0]


@pytest.mark.parametrize("side", SIDES, ids=["pptx", "rusty_pptx"])
def test_a_replaced_workbook_class_is_used(monkeypatch, side):
    data, xlsx = side
    made = []

    class Own(xlsxwriter.Workbook):
        def __init__(self, *args):
            made.append(args[1])
            super().__init__(*args)

    monkeypatch.setattr(xlsx, "Workbook", Own, raising=False)
    xlsx.CategoryWorkbookWriter(category_data(data)).xlsx_blob  # noqa: B018
    assert made == [{"in_memory": True}]


MEMBERS = {
    "_BaseWorkbookWriter": ("_open_worksheet", "_populate_worksheet"),
    "CategoryWorkbookWriter": (
        "_populate_worksheet",
        "_series_col_letter",
        "_write_categories",
        "_write_cat_column",
        "_write_series",
    ),
    "XyWorkbookWriter": ("_populate_worksheet",),
    "BubbleWorkbookWriter": ("_populate_worksheet",),
}


@pytest.mark.parametrize("name", MEMBERS)
def test_the_members_have_python_pptx_s_signatures(name):
    for member in MEMBERS[name]:
        upstream, ours = (
            str(inspect.signature(getattr(getattr(xlsx, name), member)))
            for _, xlsx in SIDES
        )
        assert ours == upstream, member


def test_a_writer_without_hooks_works_without_xlsxwriter():
    script = """
        import sys
        sys.modules["xlsxwriter"] = None
        from rusty_pptx.chart import data, xlsx

        chart = data.CategoryChartData()
        chart.categories = ["a"]
        chart.add_series("S", (1,))

        class Own(xlsx.CategoryWorkbookWriter):
            def values_ref(self, series):
                return "x"

        assert Own(chart).xlsx_blob == xlsx.CategoryWorkbookWriter(chart).xlsx_blob
        print(sys.modules.get("xlsxwriter") is None)
    """
    done = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["True"]


def test_unmodified_workbook_export_keeps_native_writer(monkeypatch):
    def fail_if_constructed(*args, **kwargs):
        raise AssertionError("ordinary workbook should use the native writer")

    monkeypatch.setattr(xlsxwriter.Workbook, "__init__", fail_if_constructed)
    _ = rusty_pptx.chart.xlsx.CategoryWorkbookWriter(
        category_data(rusty_pptx.chart.data)
    ).xlsx_blob
