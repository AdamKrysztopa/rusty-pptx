"""Workbook writer hooks remain callable and participate in subclass generation."""

from io import BytesIO
from zipfile import ZipFile

import pytest


def test_open_worksheet_context_is_callable():
    pytest.importorskip("xlsxwriter")
    from rusty_pptx.chart.data import CategoryChartData
    from rusty_pptx.chart.xlsx import CategoryWorkbookWriter

    writer = CategoryWorkbookWriter(CategoryChartData())
    stream = BytesIO()
    with writer._open_worksheet(stream) as (workbook, worksheet):
        worksheet.write(0, 0, "hook")
        assert workbook is not None
    with ZipFile(BytesIO(stream.getvalue())) as package:
        assert b"hook" in package.read("xl/sharedStrings.xml")


def test_write_series_hook_can_be_called_directly_and_overridden():
    xlsxwriter = pytest.importorskip("xlsxwriter")
    from rusty_pptx.chart.data import CategoryChartData
    from rusty_pptx.chart.xlsx import CategoryWorkbookWriter

    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("series", [1])
    stream = BytesIO()
    workbook = xlsxwriter.Workbook(stream, {"in_memory": True})
    CategoryWorkbookWriter(data)._write_series(workbook, workbook.add_worksheet())
    workbook.close()
    with ZipFile(BytesIO(stream.getvalue())) as package:
        assert b"series" in package.read("xl/sharedStrings.xml")

    calls = []

    class CustomizedWriter(CategoryWorkbookWriter):
        def _open_worksheet(self, stream):
            calls.append("open")
            return super()._open_worksheet(stream)

        def _write_series(self, workbook, worksheet):
            calls.append("series")
            super()._write_series(workbook, worksheet)
            worksheet.write(4, 3, "subclass hook")

    with ZipFile(BytesIO(CustomizedWriter(data).xlsx_blob)) as package:
        assert b"subclass hook" in package.read("xl/sharedStrings.xml")
    assert calls == ["open", "series"]


def test_div_087_hook_requires_xlsxwriter_when_absent(monkeypatch):
    import builtins

    from rusty_pptx.chart.data import CategoryChartData
    from rusty_pptx.chart.xlsx import CategoryWorkbookWriter

    real_import = builtins.__import__

    def without_xlsxwriter(name, *args, **kwargs):
        if name == "xlsxwriter":
            raise ModuleNotFoundError("No module named 'xlsxwriter'", name="xlsxwriter")
        return real_import(name, *args, **kwargs)

    monkeypatch.delattr("rusty_pptx.chart.xlsx.Workbook", raising=False)
    monkeypatch.setattr(builtins, "__import__", without_xlsxwriter)
    with (
        pytest.raises(ModuleNotFoundError, match="xlsxwriter"),
        CategoryWorkbookWriter(CategoryChartData())._open_worksheet(BytesIO()),
    ):
        pass
