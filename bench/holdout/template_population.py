"""Populate every placeholder kind of two multi-layout templates, with notes and hyperlinks."""

from __future__ import annotations

import importlib
import io
import struct
import zlib
from datetime import datetime

TITLES = (
    "Quarterly review",
    "Regional outlook",
    "Supply chain notes",
    "Hiring plan",
    "Risk register",
    "Roadmap",
)
BODY = (
    "Revenue grew in every region",
    "Costs stayed flat",
    "Two launches slipped a month",
    "Headcount is on plan",
)
REGIONS = ("East", "West", "North", "South")


def _png(width, height, shade):
    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(
        b"\x00"
        + bytes((shade + x * 3 + y) % 256 for x in range(width) for _ in range(3))
        for y in range(height)
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


def main(pptx, out_dir, fixtures):
    def sub(name):
        return importlib.import_module(pptx.__name__ + "." + name)

    util = sub("util")
    shape_enums = sub("enum.shapes")
    chart_enums = sub("enum.chart")
    chart_data = sub("chart.data")
    kinds = shape_enums.PP_PLACEHOLDER

    textual = {
        kinds.TITLE,
        kinds.CENTER_TITLE,
        kinds.SUBTITLE,
        kinds.BODY,
        kinds.OBJECT,
        kinds.VERTICAL_TITLE,
        kinds.VERTICAL_BODY,
        kinds.VERTICAL_OBJECT,
    }

    def fill_text(shape, index):
        frame = shape.text_frame
        frame.text = TITLES[index % len(TITLES)]
        if shape.placeholder_format.type in (kinds.BODY, kinds.OBJECT):
            for step, line in enumerate(BODY):
                paragraph = frame.add_paragraph()
                paragraph.text = "%s (%d.%d)" % (line, index, step)
                paragraph.level = step % 3
            run = frame.paragraphs[1].add_run()
            run.text = " - details"
            run.hyperlink.address = "https://example.com/report/%d" % index

    def category_data(index):
        data = chart_data.CategoryChartData(number_format="0.0")
        data.categories = REGIONS
        data.add_series("Plan", [10 + index + n for n in range(4)])
        data.add_series("Actual", [9 + index * 2 + n for n in range(4)])
        return data

    def fill_table(table, index):
        for r in range(len(table.rows)):
            for c in range(len(table.columns)):
                table.cell(r, c).text = "r%dc%d s%d" % (r, c, index)

    def write_notes(slide, index):
        slide.notes_slide.notes_text_frame.text = "Speaker notes for slide %d" % index

    def stamp(prs, title):
        props = prs.core_properties
        props.title = title
        props.author = "Holdout"
        props.last_modified_by = "Holdout"
        props.revision = 1
        props.created = datetime(2026, 1, 2, 3, 4, 5)
        props.modified = datetime(2026, 1, 2, 3, 4, 6)

    inches = util.Inches
    outputs = []

    prs = pptx.Presentation(str(fixtures["test"]))
    layouts = list(prs.slide_layouts)
    wanted = [
        n
        for n, layout in enumerate(layouts)
        if layout.name != "Blank" and "Vertical" not in layout.name
    ]
    for index in range(30):
        layout = layouts[wanted[index % len(wanted)]]
        slide = prs.slides.add_slide(layout)
        for number, shape in enumerate(slide.placeholders):
            kind = shape.placeholder_format.type
            if kind in textual:
                fill_text(shape, index)
            elif kind == kinds.PICTURE:
                shape.insert_picture(io.BytesIO(_png(24 + index, 18, index * 7)))
            elif kind == kinds.TABLE:
                fill_table(shape.insert_table(3, 2).table, index)
            elif kind == kinds.CHART:
                shape.insert_chart(
                    chart_enums.XL_CHART_TYPE.COLUMN_CLUSTERED, category_data(index)
                )
        if layout.name == "Title Only":
            table = slide.shapes.add_table(
                3, 3, inches(1), inches(2), inches(6), inches(1.5)
            ).table
            fill_table(table, index)
            link = slide.shapes.add_textbox(
                inches(1), inches(5), inches(4), inches(0.5)
            )
            link.text_frame.text = "Source data"
            link.click_action.hyperlink.address = "https://example.com/data/%d" % index
        write_notes(slide, index)
    stamp(prs, "Template population")
    path = out_dir / "population_text.pptx"
    prs.save(str(path))
    outputs.append(path)

    prs = pptx.Presentation(str(fixtures["ph-unpopulated-placeholders"]))
    for index in range(2):
        for layout in prs.slide_layouts:
            slide = prs.slides.add_slide(layout)
            for shape in slide.placeholders:
                kind = shape.placeholder_format.type
                if kind == kinds.CHART:
                    shape.insert_chart(
                        chart_enums.XL_CHART_TYPE.LINE_MARKERS, category_data(index)
                    )
                elif kind == kinds.TABLE:
                    fill_table(shape.insert_table(4, 3).table, index)
                elif kind == kinds.PICTURE:
                    shape.insert_picture(io.BytesIO(_png(30, 20 + index, 90)))
                elif kind in textual:
                    fill_text(shape, index)
            write_notes(slide, index)
    stamp(prs, "Template population, object layouts")
    path = out_dir / "population_objects.pptx"
    prs.save(str(path))
    outputs.append(path)
    return outputs
