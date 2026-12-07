"""Divergences DIV-084 to DIV-086: the chart workbook writers against python-pptx 1.0.2 and XlsxWriter 3.3.1.

Every expected value named as upstream's was printed by a probe of python-pptx 1.0.2 in .venv-oracle
on the input the test builds (the probes ran 2026-11-21; see the T25b report).
"""

from __future__ import annotations

import inspect
import io
import sys
import zipfile
from pathlib import Path

import pytest
from rusty_pptx import slide
from rusty_pptx.chart import data, xlsx


def blob_of(chart_data):
    return chart_data.xlsx_blob


def category(*values, categories=("a",)):
    cd = data.CategoryChartData()
    cd.categories = list(categories)
    cd.add_series("S", values)
    return cd


def members(blob):
    return zipfile.ZipFile(io.BytesIO(blob))


def test_div_084_workbook_timestamp_is_fixed():
    first, second = blob_of(category(1)), blob_of(category(1))
    core = members(first).read("docProps/core.xml").decode()
    assert (
        '<dcterms:created xsi:type="dcterms:W3CDTF">1980-01-01T00:00:00Z</dcterms:created>'
        in core
    )
    assert first == second


def test_div_085_workbook_members_are_deflated_and_repeatable():
    blob = blob_of(category(*range(50), categories=[f"c{i}" for i in range(50)]))
    z = members(blob)
    assert z.testzip() is None
    assert {i.compress_type for i in z.infolist()} == {zipfile.ZIP_DEFLATED}
    assert blob == blob_of(
        category(*range(50), categories=[f"c{i}" for i in range(50)])
    )


def test_div_085_records_the_levels_for_workbook_and_styles():
    register = Path(__file__).resolve().parents[1] / "docs" / "divergences.md"
    section = register.read_text("utf-8").split("## DIV-085:", 1)[1].split("## ", 1)[0]
    assert "Static members such as `xl/workbook.xml` use level 6" in section
    assert "Generated members such as `xl/styles.xml` use level 1" in section


def test_div_086_str_subclass_methods_are_not_called():
    # Probe of python-pptx 1.0.2: a str subclass whose startswith raises RuntimeError makes
    # xlsx_blob raise it, because XlsxWriter calls token.startswith("="); here the text is read
    # as plain str data and the cell is written.
    class Evil(str):
        def startswith(self, *args):
            raise RuntimeError("startswith ran")

    sheet = (
        members(blob_of(category(Evil("x")))).read("xl/worksheets/sheet1.xml").decode()
    )
    assert 'r="B2" s="1" t="s"' in sheet


def test_workbook_writer_exposes_worksheet_hooks():
    for name in (
        "_open_worksheet",
        "_write_categories",
        "_write_cat_column",
        "_write_series",
    ):
        assert hasattr(xlsx.CategoryWorkbookWriter, name)
    assert hasattr(xlsx._BaseWorkbookWriter, "_open_worksheet")


def test_div_086_lone_surrogate_text_fails_when_the_workbook_closes():
    # Probe of python-pptx 1.0.2 on a series value chr(0xD800): UnicodeEncodeError "'utf-8' codec
    # can't encode character <repr of U+D800> in position 195: surrogates not allowed", raised when
    # the workbook is closed. Here the position is the character's index in the string; the type
    # and the phase are python-pptx's.
    with pytest.raises(UnicodeEncodeError) as raised:
        blob_of(category("a" + chr(0xD800)))
    assert str(raised.value) == (
        "'utf-8' codec can't encode character "
        + repr(chr(0xD800))
        + " in position 1: surrogates not allowed"
    )


def test_div_088_len_reports_the_slot_wrapper_signature():
    # python-pptx 1.0.2 defines __len__(self); the chart data classes are Python classes here too
    # and report it, and a native collection keeps the interpreter's slot wrapper.
    for cls in (data.Categories, data._BaseChartData, data._BaseSeriesData):
        assert str(inspect.signature(cls.__len__)) == "(self)"
    assert str(inspect.signature(slide.Slides.__len__)) == "(self, /)"
    assert str(inspect.signature(data.Categories.__getitem__)) == "(self, idx)"
    assert str(inspect.signature(data._BaseChartData.__getitem__)) == "(self, index)"
    assert str(inspect.signature(data._BaseSeriesData.__getitem__)) == "(self, index)"
    cats = data.Categories()
    cats.add_category("a")
    assert cats[0].label == "a" and len(cats) == 1
    assert cats.__getitem__(idx=0).label == "a"


def test_div_086_constructors_are_native_and_the_class_signature_is_inherited():
    # Probe of python-pptx 1.0.2: CategoryChartData.__init__.__name__ == "__init__" and, for
    # class U(CategoryChartData) with def __init__(self, a, b=2), inspect.signature(U) == "(a, b=2)".
    assert data.CategoryChartData.__init__.__name__ == "__init__"
    assert str(inspect.signature(data.CategoryChartData)) == "(number_format='General')"

    class User(data.CategoryChartData):
        def __init__(self, a, b=2):
            super().__init__()

    assert str(inspect.signature(User)) == "(a, b=2)"


@pytest.mark.skipif(
    sys.version_info[:2] != (3, 13), reason="thresholds probed on CPython 3.13"
)
def test_div_086_super_getter_chain_hits_the_recursion_limit():
    # Probe of python-pptx 1.0.2 on CPython 3.13.11, recursion limit 10000, a Category subclass
    # whose depth property returns super().depth, 4000 levels: ["ok", 4000]. Here the subclass
    # getter is called through Python at each level and the limit is reached first.
    class Sub(data.Category):
        @property
        def depth(self):
            return super().depth

    cats = data.Categories()
    last = Sub("x", cats)
    cats._categories.append(last)
    for _ in range(3999):
        child = Sub("x", last)
        last._sub_categories.append(child)
        last = child
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(10000)
    try:
        with pytest.raises(
            RecursionError,
            match="maximum recursion depth exceeded",
        ):
            _ = cats.depth
    finally:
        sys.setrecursionlimit(limit)
