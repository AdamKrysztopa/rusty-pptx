"""Run by the pinned python-pptx in an isolated child: what a filled deck says, read through the
API and the raw workbook, as JSON, with the parts the reading changed or renamed. Usage:
oracle_template.py <repo> <deck.pptx> <out.json>."""

from __future__ import annotations

import io
import json
import sys
import zipfile

from lxml import etree
from pptx import Presentation

S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def workbook_cells(blob: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = etree.fromstring(z.read("xl/sharedStrings.xml"))
            shared = ["".join(si.itertext()) for si in root.iter(f"{S}si")]
        sheet = etree.fromstring(z.read("xl/worksheets/sheet1.xml"))
    cells = {}
    for c in sheet.iter(f"{S}c"):
        v = c.find(f"{S}v")
        if v is None:
            continue
        cells[c.get("r")] = shared[int(v.text)] if c.get("t") == "s" else v.text
    return cells


def frame_facts(shape) -> dict:
    out: dict = {}
    if shape.has_table:
        table = shape.table
        out["table"] = [[c.text_frame.text for c in row.cells] for row in table.rows]
        out["row_heights"] = [row.height for row in table.rows]
        out["frame_height"] = shape.height
    if shape.has_chart:
        chart = shape.chart
        plot = chart.plots[0]
        out["chart"] = {
            "categories": list(plot.categories),
            "series": [{"name": s.name, "values": list(s.values)} for s in plot.series],
            "workbook": workbook_cells(chart.part.chart_workbook.xlsx_part.blob),
        }
    return out


def walk(shapes) -> list:
    out = []
    for shape in shapes:
        entry = {"name": shape.name}
        if shape.has_text_frame:
            entry["paragraphs"] = [
                [r.text for r in p.runs] for p in shape.text_frame.paragraphs
            ]
        if getattr(shape, "has_table", False) or getattr(shape, "has_chart", False):
            entry.update(frame_facts(shape))
        if shape.shape_type == 6:
            entry["children"] = walk(shape.shapes)
        out.append(entry)
    return out


def main(repo: str, path: str, out: str) -> None:
    sys.path.insert(0, repo)
    from tests.fast.edit_reference import listed_slides
    from tests.fast.oracle_tree import changes, renames, snapshot

    prs = Presentation(path)
    before = snapshot(prs)
    slides, partnames = [], []
    for slide in listed_slides(prs):
        partnames.append(str(slide.part.partname))
        entry = {"shapes": walk(slide.shapes), "notes": None}
        if slide.has_notes_slide:
            entry["notes"] = slide.notes_slide.notes_text_frame.text
        slides.append(entry)
    after = snapshot(prs)
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "slides": slides,
                "slide_parts": partnames,
                "changed": changes(before, after),
                "renamed": renames(before, after),
            },
            handle,
        )


if __name__ == "__main__":
    main(*sys.argv[1:4])
