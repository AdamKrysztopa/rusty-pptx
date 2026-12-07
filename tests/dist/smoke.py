"""Smoke cases for an installed wheel. install_smoke.py copies this file into a temporary
directory and runs it with `python -I`, so it uses the standard library and the wheel alone.

    python -I smoke.py FONT_FILE [HOOK_NAME ...]
    python -I smoke.py --chart-workbook SOURCE_HASH WHEEL [HOOK_NAME ...]
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import pathlib
import struct
import sys
import sysconfig
import xml.etree.ElementTree as ET
import zipfile
import zlib

import rusty_pptx
import rusty_pptx._native as native
from rusty_pptx import Presentation
from rusty_pptx.chart.data import CategoryChartData
from rusty_pptx.chart.xlsx import CategoryWorkbookWriter
from rusty_pptx.enum.chart import XL_CHART_TYPE
from rusty_pptx.enum.shapes import PROG_ID
from rusty_pptx.util import Inches, Pt

# python-pptx 1.0.2 picks this size for the same box, text and Carlito Regular.
FITTED = Pt(21)
TEXT = "The quick brown fox jumps over the lazy dog, twice before lunch."


def check(condition: object, what: str) -> None:
    if not condition:
        raise SystemExit(f"smoke: {what}")


def png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    rows = (b"\0" + b"\x40\x80\xc0" * width) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def installed_here(hook_names: list[str]) -> None:
    package = pathlib.Path(rusty_pptx.__file__).resolve()
    sites = {
        pathlib.Path(sysconfig.get_paths()[k]).resolve() for k in ("purelib", "platlib")
    }
    check(
        any(site in package.parents for site in sites),
        f"rusty_pptx is {package}, not in this environment's site-packages",
    )
    check(native.__test_hooks__ is False, "the extension is a test-hooks build")
    hooks = [name for name in hook_names if hasattr(native, name)]
    check(not hooks, f"the extension exports test hooks: {hooks}")


def add_chart(shapes) -> CategoryChartData:
    data = CategoryChartData()
    data.categories = ["east", "west"]
    data.add_series("S1", (1.5, 2))
    shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2), Inches(4), Inches(3), data
    )
    return data


def chart_workbook_blob(frame) -> bytes:
    chart = frame.chart
    plot = chart.plots[0]
    check(list(plot.categories) == ["east", "west"], "chart categories")
    check(plot.series[0].name == "S1", "chart series name")
    check(list(plot.series[0].values) == [1.5, 2.0], "chart values")
    return chart.part.chart_workbook.xlsx_part.blob


def build(font: str) -> bytes:
    prs = Presentation()
    check(len(prs.slide_layouts) == 11, "the default template has 11 layouts")
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shapes = slide.shapes

    picture = shapes.add_picture(io.BytesIO(png(4, 3)), Inches(0), Inches(0))
    check(picture.image.content_type == "image/png", "picture content type")
    check(picture.image.size == (4, 3), f"picture size {picture.image.size}")

    add_chart(shapes)

    shapes.add_movie(io.BytesIO(b"not a real movie"), 0, 0, Inches(1), Inches(1))
    shapes.add_ole_object(io.BytesIO(b"workbook"), PROG_ID.XLSX, Inches(5), Inches(5))
    slide.notes_slide.notes_text_frame.text = "speaker notes"

    box = shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1))
    box.element.xpath("./p:nvSpPr/p:cNvPr")[0].set("descr", "edited element")
    frame = box.text_frame
    frame.text = TEXT
    frame.fit_text(font_family="Carlito", max_size=48, font_file=font)

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def reopen(saved: bytes) -> None:
    prs = Presentation(io.BytesIO(saved))
    slide = prs.slides[0]
    shapes = list(slide.shapes)
    check(len(shapes) == 5, f"{len(shapes)} shapes after reopening")
    picture, frame, _, ole, box = shapes
    check(picture.image.blob == png(4, 3), "the picture's bytes")
    workbook = chart_workbook_blob(frame)
    with zipfile.ZipFile(io.BytesIO(workbook)) as book:
        sheet = book.read("xl/worksheets/sheet1.xml")
    check(b"<v>1.5</v>" in sheet, "the chart's workbook values")
    check(ole.ole_format.prog_id == "Excel.Sheet.12", "the OLE object")
    check(slide.notes_slide.notes_text_frame.text == "speaker notes", "the notes")
    (properties,) = box.element.xpath("./p:nvSpPr/p:cNvPr")
    check(properties.get("descr") == "edited element", "the element edit")
    check(box.text_frame.text == TEXT, "the text")
    size = box.text_frame.paragraphs[0].runs[0].font.size
    check(size == FITTED, f"fit_text chose {size}, expected {FITTED}")


def chart_workbook(source_hash: str, wheel: str) -> None:
    native_path = pathlib.Path(native.__file__).resolve()
    package = pathlib.Path(rusty_pptx.__file__).resolve().parent
    check(native_path.parent == package, f"native extension outside {package}")
    check(
        native.__source_hash__ == source_hash,
        f"native source hash {native.__source_hash__}",
    )
    check(
        native.__build_profile__ == "release"
        and native.__build_opt_level__ not in (None, "0")
        and native.__debug_assertions__ is False,
        "native extension is not an optimized release build",
    )
    with zipfile.ZipFile(wheel) as archive:
        native_bytes = archive.read(native_path.relative_to(package.parent).as_posix())
    check(
        native_path.read_bytes() == native_bytes, "native extension differs from wheel"
    )
    check(importlib.util.find_spec("xlsxwriter") is None, "XlsxWriter is importable")
    check("xlsxwriter" not in sys.modules, "XlsxWriter is already in sys.modules")

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    data = add_chart(slide.shapes)
    saved = io.BytesIO()
    prs.save(saved)
    saved.seek(0)
    workbook = chart_workbook_blob(Presentation(saved).slides[0].shapes[0])
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(workbook)) as book:
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
        strings = ET.fromstring(book.read("xl/sharedStrings.xml"))
    shared = [entry.findtext("s:t", namespaces=ns) for entry in strings]
    for cell, value in (
        ("A2", "east"),
        ("A3", "west"),
        ("B1", "S1"),
        ("B2", "1.5"),
        ("B3", "2"),
    ):
        node = sheet.find(f".//s:c[@r='{cell}']", ns)
        if node is None:
            raise SystemExit(f"smoke: missing embedded workbook cell {cell}")
        stored = node.findtext("s:v", default="", namespaces=ns)
        actual = shared[int(stored)] if node.get("t") == "s" else stored
        check(actual == value, f"embedded workbook cell {cell} reads {actual!r}")

    stream = io.BytesIO()
    manager = CategoryWorkbookWriter(data)._open_worksheet(stream)
    entered = False
    try:
        with manager:
            entered = True
    except ModuleNotFoundError as error:
        check(not entered, "direct _open_worksheet unexpectedly entered")
        check(error.name == "xlsxwriter", f"direct _open_worksheet raised {error!r}")
    else:
        raise SystemExit(
            "smoke: direct _open_worksheet did not raise ModuleNotFoundError"
        )
    check(stream.getvalue() == b"", "direct _open_worksheet wrote to its stream")

    calls = []

    class CustomizedWriter(CategoryWorkbookWriter):
        def _open_worksheet(self, stream):
            calls.append(("open", stream))
            return super()._open_worksheet(stream)

        def _write_series(self, workbook, worksheet):
            calls.append(("series", worksheet))
            super()._write_series(workbook, worksheet)

    try:
        _ = CustomizedWriter(data).xlsx_blob
    except ModuleNotFoundError as error:
        check(error.name == "xlsxwriter", f"subclass xlsx_blob raised {error!r}")
    else:
        raise SystemExit("smoke: subclass xlsx_blob unexpectedly succeeded")
    check([name for name, _ in calls] == ["open"], f"subclass hooks called {calls!r}")
    check(calls[0][1].getvalue() == b"", "subclass _open_worksheet wrote to its stream")
    print(
        "smoke: ok chart workbook without XlsxWriter\n"
        f"native {native_path} source {source_hash} "
        f"sha256 {hashlib.sha256(native_bytes).hexdigest()}"
    )


def main() -> None:
    if sys.argv[1] == "--chart-workbook":
        installed_here(sys.argv[4:])
        chart_workbook(sys.argv[2], sys.argv[3])
        return
    installed_here(sys.argv[2:])
    reopen(build(sys.argv[1]))
    print(f"smoke: ok rusty-pptx {rusty_pptx.__version__} {rusty_pptx.__file__}")


if __name__ == "__main__":
    main()
