"""Oracle side of the FAST export tests: slide text and Markdown from python-pptx 1.0.2 reads.

Runs as `.venv-oracle/bin/python -I tests/fast/oracle_exports.py PATH OUT [--plant-unguarded]`.
It imports python-pptx, the standard library and `oracle_tree` (for its package snapshot) only.

The walk never goes through `prs.slides` (it renames slide parts and adds a slide list): slides
come from `prs.part._element.sldIdLst` and the presentation part's relationships. A text frame
is read only where the element already has its `p:txBody`; `shape.text_frame` on a `p:sp` without
one adds an empty body. `--plant-unguarded` makes the walk do that read anyway, so a test can
show the before/after snapshot reports it.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import sys

from pptx import Presentation
from pptx.oxml.ns import qn
from pptx.table import Table

_spec = importlib.util.spec_from_file_location(
    "oracle_tree", pathlib.Path(__file__).resolve().with_name("oracle_tree.py")
)
oracle_tree = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oracle_tree)

WHITE_SPACE = "\t\n\v\f\r \x85\xa0  -     　"
SPACES = re.compile(f"[{WHITE_SPACE}]+")
PLANT = False


def blank(text: str) -> bool:
    return SPACES.sub("", text) == ""


def frame_text(shape) -> str | None:
    """The text of a `p:sp` that has its body, else `None`."""
    el = shape._element
    if el.tag == qn("p:sp") and (el.txBody is not None or PLANT):
        return shape.text_frame.text
    return None


def paragraphs_of(shape) -> list[str] | None:
    el = shape._element
    if el.tag == qn("p:sp") and el.txBody is not None:
        return [p.text for p in shape.text_frame.paragraphs]
    return None


def walk(shapes):
    for shape in shapes:
        yield shape
        if shape._element.tag == qn("p:grpSp"):
            yield from walk(shape.shapes)


def table_of(shape) -> Table | None:
    el = shape._element
    if el.tag != qn("p:graphicFrame"):
        return None
    found = el.xpath("./a:graphic/a:graphicData/a:tbl")
    return Table(found[0], shape) if found else None


def cells_of(table: Table) -> list[list[tuple[bool, list[str] | None]]]:
    """Per row, per cell: (spanned, paragraph texts or `None` without a body)."""
    rows = []
    for row in table.rows:
        cells = []
        for cell in row.cells:
            body = None
            if cell._tc.txBody is not None:
                body = [p.text for p in cell.text_frame.paragraphs]
            cells.append((bool(cell.is_spanned), body))
        rows.append(cells)
    return rows


def slides(prs):
    lst = prs.part._element.sldIdLst
    if lst is None:
        return
    for index, entry in enumerate(lst):
        yield index, entry.id, prs.part.related_part(entry.rId).slide


def notes_paragraphs(slide) -> list[str] | None:
    if not slide.has_notes_slide:
        return None
    ph = slide.notes_slide.notes_placeholder
    if ph is None:
        return None
    if ph._element.txBody is None:
        return None
    return [p.text for p in ph.text_frame.paragraphs]


# ---- plain text


def table_text(table: Table) -> str:
    rows = []
    for cells in cells_of(table):
        rows.append(
            "\t".join(
                "\n".join(body) if body is not None and not spanned else ""
                for spanned, body in cells
            )
        )
    return "\n".join(rows)


def record(index, slide_id, slide, notes, tables):
    title_shape = slide.shapes.title
    title = None if title_shape is None else frame_text(title_shape)
    blocks = []
    for shape in walk(slide.shapes):
        text = frame_text(shape)
        if text is not None:
            blocks.append(text)
        if tables:
            table = table_of(shape)
            if table is not None:
                blocks.append(table_text(table))
    paragraphs = notes_paragraphs(slide) if notes else None
    return {
        "index": index,
        "slide_id": slide_id,
        "title": title,
        "text": "\n".join(b for b in blocks if b),
        "notes": None if paragraphs is None else "\n".join(paragraphs),
    }


# ---- Markdown

ESCAPED = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    **{c: "\\" + c for c in "\\`*_[]|~"},
}


def esc(text: str) -> str:
    return "".join(ESCAPED.get(c, c) for c in text)


def inline(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "<br>".join(esc(piece) for piece in re.split("[\n\v]", text))


def heading_text(text: str) -> str:
    out = esc(text)
    kept = out.rstrip("#")
    return kept + "\\#" * (len(out) - len(kept))


def literal_start(out: str) -> str:
    digits = re.match("[0-9]+(?=[.)])", out)
    if out[:1] in ("#", "-", "+", "="):
        return "\\" + out
    if digits:
        return out[: digits.end()] + "\\" + out[digits.end() :]
    if out.startswith(" "):
        return "&#32;" + out[1:]
    if out.startswith("\t"):
        return "&#9;" + out[1:]
    return out


def block(text: str) -> str:
    return literal_start(inline(text))


def paragraph_blocks(paragraphs):
    return [block(p) for p in paragraphs if "\v" in p or not blank(p)]


def table_markdown(table: Table) -> str | None:
    rows = [
        [
            "<br>".join(inline(p) for p in body)
            if body is not None and not spanned
            else ""
            for spanned, body in cells
        ]
        for cells in cells_of(table)
    ]
    if not rows or all(not r for r in rows):
        return None
    width = len(rows[0])
    if width and all(len(r) == width for r in rows):
        lines = [f"| {' | '.join(r)} |" for r in rows]
        lines.insert(1, "|" + " --- |" * width)
        return "\n".join(lines)
    return "<br>\n".join(literal_start(" \\| ".join(r)) if r else "&#32;" for r in rows)


def slide_markdown(index, slide, notes, tables):
    title_shape = slide.shapes.title
    heading = f"## Slide {index + 1}"
    if title_shape is not None:
        text = frame_text(title_shape)
        if text is not None:
            words = " ".join(w for w in SPACES.split(text) if w)
            if words:
                heading += " — " + heading_text(words)
    blocks = [heading]
    for shape in walk(slide.shapes):
        is_title = title_shape is not None and shape._element is title_shape._element
        paragraphs = None if is_title else paragraphs_of(shape)
        if paragraphs is not None:
            blocks += paragraph_blocks(paragraphs)
        if tables:
            table = table_of(shape)
            if table is not None:
                text = table_markdown(table)
                if text is not None:
                    blocks.append(text)
    if notes:
        paragraphs = notes_paragraphs(slide)
        if paragraphs is not None:
            blocks.append("### Notes")
            blocks += paragraph_blocks(paragraphs)
    return "\n\n".join(blocks)


def markdown(prs, notes, tables):
    out = "\n\n".join(
        slide_markdown(i, slide, notes, tables) for i, _, slide in slides(prs)
    )
    return out + "\n" if out else ""


def reference(path):
    prs = Presentation(path)
    before = oracle_tree.snapshot(prs)
    flags = [(n, t) for n in (False, True) for t in (False, True)]
    records, documents = {}, {}
    for notes, tables in flags:
        key = f"notes={int(notes)},tables={int(tables)}"
        records[key] = [
            record(i, sid, slide, notes, tables) for i, sid, slide in slides(prs)
        ]
        documents[key] = markdown(prs, notes, tables)
    after = oracle_tree.snapshot(prs)
    return {
        "records": records,
        "markdown": documents,
        "changed_parts": oracle_tree.changes(before, after),
        "renamed_parts": oracle_tree.renames(before, after),
    }


def bench_text(path, notes=False, tables=True):
    """The records of `extract_text` as one tuple, with no snapshots."""
    prs = Presentation(path)
    return tuple(record(i, sid, slide, notes, tables) for i, sid, slide in slides(prs))


def bench_markdown(path, notes=True, tables=True):
    return markdown(Presentation(path), notes, tables)


if __name__ == "__main__":
    PLANT = "--plant-unguarded" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    result = reference(args[0])
    with open(args[1], "w", encoding="utf-8") as sink:
        json.dump(result, sink, allow_nan=False)
