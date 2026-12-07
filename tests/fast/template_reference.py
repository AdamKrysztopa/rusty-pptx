"""The API-based reference of `fast.fill_template`: the fill written against the python-pptx API,
so the same code runs on python-pptx, on the compatible `rusty_pptx.Presentation` and in the
benchmark. It scans the placeholder grammar itself, reuses the run editor of the `replace_text`
reference and touches nothing that is absent."""

from __future__ import annotations

import copy
import importlib
import re

from tests.fast.edit_reference import (
    A_TX_BODY,
    TX_BODY,
    P,
    edit_segment,
    listed_slides,
    notes_paragraphs,
)

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
RUN = f"{{{A}}}r"
A_P = f"{{{A}}}p"
A_T = f"{{{A}}}t"
A_PPR = f"{{{A}}}pPr"
A_END = f"{{{A}}}endParaRPr"
A_EXT_LST = f"{{{A}}}extLst"
A_TC = f"{{{A}}}tc"
KEY = r"[A-Za-z_][A-Za-z0-9_]*"
TOKEN = re.compile(rf"\\\{{\{{|\\\\|\{{\{{({KEY})\}}\}}")
MARKER = re.compile(rf"\{{\{{([#@])({KEY})\}}\}}")


class Absent(KeyError):
    pass


def scan(text: str):
    """(start, end, key or None, literal) per token, left to right, once."""
    out = []
    for m in TOKEN.finditer(text):
        if m.group(1) is not None:
            out.append((m.start(), m.end(), m.group(1), None))
        else:
            out.append(
                (m.start(), m.end(), None, "{{" if m.group(0) == "\\{{" else "\\")
            )
    return out


class Filler:
    def __init__(self, data, missing):
        self.data = data
        self.missing = missing
        self.record = None
        self.replacements = 0
        self.missing_keys: list[str] = []
        self.last_scalars = 0
        self.values: list[str] = []

    def lookup(self, key):
        if self.record is not None and key in self.record:
            value = self.record[key]
        elif key in self.data:
            value = self.data[key]
        else:
            if key not in self.missing_keys:
                self.missing_keys.append(key)
            if self.missing == "error":
                raise Absent(key)
            return None if self.missing == "keep" else ""
        if not isinstance(value, str):
            raise TypeError(key)
        return value

    def matches(self, text):
        """The `Finder` interface of the segment editor: matches, and `values` for their keys."""
        self.values = []
        out = []
        scalars = 0
        for start, end, key, literal in scan(text):
            if key is None:
                value = literal
            else:
                value = self.lookup(key)
                if value is None or text[start:end] == value:
                    continue
                scalars += 1
            self.values.append(value)
            out.append((start, end, len(self.values) - 1))
        self.last_scalars = scalars
        return out

    def paragraph(self, paragraph) -> int:
        runs = list(paragraph.runs)
        total, segment, index = 0, [], 0
        for child in paragraph._p:
            if child.tag == RUN:
                segment.append(runs[index])
                index += 1
            elif isinstance(child.tag, str):
                total += self.segment(segment)
                segment = []
        return total + self.segment(segment)

    def segment(self, runs) -> int:
        if not runs:
            return 0
        count = edit_segment(runs, self)
        if count:
            self.replacements += self.last_scalars
        return count


def items(shapes, path):
    """Paragraphs, tables and chart frames below `shapes`, in document order."""
    for index, shape in enumerate(shapes):
        here = [*path, index]
        element = shape._element
        tag = element.tag
        if tag == f"{{{P}}}sp":
            if element.find(TX_BODY) is not None:
                for paragraph in shape.text_frame.paragraphs:
                    yield "para", here, paragraph
        elif tag == f"{{{P}}}grpSp":
            yield from items(shape.shapes, here)
        elif tag == f"{{{P}}}graphicFrame":
            if shape.has_table:
                yield "table", here, shape
            elif shape.has_chart:
                yield "chart", here, shape


def cell_paragraphs(row):
    for cell in row.cells:
        if cell.is_spanned or cell._tc.find(A_TX_BODY) is None:
            continue
        yield from cell.text_frame.paragraphs


def marker_of(tr):
    """(key, the `a:t` of the marker's runs) of a prototype row, else None."""
    tcs = [c for c in tr if c.tag == A_TC]
    if not tcs:
        return None
    body = tcs[0].find(A_TX_BODY)
    if body is None:
        return None
    first = body.find(A_P)
    if first is None:
        return None
    text, ts = "", []
    for child in first:
        if not isinstance(child.tag, str):
            continue
        if child.tag == RUN:
            t = child.find(A_T)
            text += (t.text or "") if t is not None else ""
            if t is not None:
                ts.append(t)
        elif child.tag not in (A_PPR, A_END):
            return None
    m = MARKER.fullmatch(text)
    return (m.group(2), ts) if m and m.group(1) == "#" else None


def chart_key(shape):
    m = MARKER.fullmatch(shape.name)
    return m.group(2) if m and m.group(1) == "@" else None


def fill_table(filler: Filler, frame, report) -> None:
    table = frame.table
    _Row = type(table.rows[0])
    tbl = table._tbl
    expanded = False
    for tr in list(tbl.tr_lst):
        marker = marker_of(tr)
        if marker is None:
            for paragraph in cell_paragraphs(_Row(tr, table)):
                filler.paragraph(paragraph)
            continue
        key, _ = marker
        if key in filler.data:
            records = filler.data[key]
            if not isinstance(records, list):
                raise TypeError(key)
        else:
            if key not in filler.missing_keys:
                filler.missing_keys.append(key)
            if filler.missing == "error":
                raise Absent(key)
            if filler.missing == "keep":
                continue
            records = []
        prev = tr
        for record in records:
            clone = copy.deepcopy(tr)
            for t in marker_of(clone)[1]:
                t.text = ""
            filler.record = record
            for paragraph in cell_paragraphs(_Row(clone, table)):
                filler.paragraph(paragraph)
            filler.record = None
            prev.addnext(clone)
            prev = clone
        tbl.remove(tr)
        report["row_templates_expanded"] += 1
        report["rows_inserted"] += len(records)
        expanded = True
    if expanded:
        table.notify_height_changed()


def fill_chart(filler: Filler, frame, report) -> None:
    key = chart_key(frame)
    if key is None:
        return
    if key not in filler.data:
        if key not in filler.missing_keys:
            filler.missing_keys.append(key)
        if filler.missing == "error":
            raise Absent(key)
        return
    package = type(frame).__module__.partition(".")[0]
    CategoryChartData = importlib.import_module(
        f"{package}.chart.data"
    ).CategoryChartData

    spec = filler.data[key]
    chart_data = CategoryChartData()
    chart_data.categories = list(spec["categories"])
    for series in spec["series"]:
        chart_data.add_series(series["name"], list(series["values"]))
    frame.chart.replace_data(chart_data)
    report["charts_updated"] += 1


def fill_template(prs, data, *, missing="error") -> dict:
    """The fill and its report (all but `changed_parts`, which a test reads off the packages)."""
    filler = Filler(data, missing)
    report = {
        "row_templates_expanded": 0,
        "rows_inserted": 0,
        "charts_updated": 0,
    }
    for slide in listed_slides(prs):
        for kind, _, thing in items(slide.shapes, []):
            if kind == "para":
                filler.paragraph(thing)
            elif kind == "table":
                fill_table(filler, thing, report)
            else:
                fill_chart(filler, thing, report)
        if slide.has_notes_slide:
            for _, paragraph in notes_paragraphs(slide):
                filler.paragraph(paragraph)
    report["replacements"] = filler.replacements
    report["missing_keys"] = tuple(filler.missing_keys)
    return report
