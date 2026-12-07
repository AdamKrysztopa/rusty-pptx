"""Timedelta subclasses retain XlsxWriter's Python arithmetic."""

from datetime import timedelta
from io import BytesIO
from zipfile import ZipFile


def test_timedelta_days_addition_is_not_coerced_before_arithmetic():
    from rusty_pptx.chart.data import CategoryChartData

    class Days:
        def __add__(self, fraction):
            return 7.25

    class CustomDelta(timedelta):
        @property
        def days(self):
            return Days()

    chart = CategoryChartData()
    chart.categories = ["a"]
    chart.add_series("s", [CustomDelta(days=1)])
    with ZipFile(BytesIO(chart.xlsx_blob)) as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml")
    assert b"<v>7.25</v>" in sheet
