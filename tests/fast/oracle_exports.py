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
MARKERS = True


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
        "hidden": oracle_tree.is_hidden_slide(slide),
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


class Item(str):
    """A block that is a list item, `opens` when it is the first of its list."""

    opens = False


def paragraph_blocks(body, styles=()):
    """One block per `a:p` of the text frame that has text; a list item when it has a bullet."""
    out = []
    above = []  # (level, text column) of the list items open
    own = body._txBody.find(qn("a:lstStyle"))
    for paragraph in body.paragraphs:
        text = paragraph.text
        p = paragraph._p
        bullet = oracle_tree.bullet_of(p, (own, *styles)) if MARKERS else None
        empty = "\v" not in text and blank(text)
        if bullet is None:
            above.clear()
            if not empty:
                out.append(block(text))
            continue
        if empty:
            continue
        level = level_of(p)
        marker = "1. " if bullet["kind"] == "autonum" else "- "
        opens = not above
        while above and above[-1][0] >= level:
            above.pop()
        indent = above[-1][1] if above else 0
        above.append((level, indent + len(marker)))
        item = Item(" " * indent + marker + block(text))
        item.opens = opens
        out.append(item)
    return out


def level_of(p) -> int:
    level = 0 if p.pPr is None else oracle_tree.integer(p.pPr.get("lvl"), 0)
    # A number past `Paragraph.level`'s range is read as none.
    return min(max(level, 0), 8) if level < 2**63 else 0


def cell_markdown(body) -> str:
    """A cell's paragraphs, each with the marker its own properties or list style declare."""
    own = body._txBody.find(qn("a:lstStyle"))
    counts = [0] * 9
    lines = []
    for paragraph in body.paragraphs:
        text, line = paragraph.text, ""
        bullet = oracle_tree.bullet_of(paragraph._p, (own,)) if MARKERS else None
        if bullet is None:
            counts = [0] * 9
        elif "\v" in text or not blank(text):
            level = level_of(paragraph._p)
            counts[level + 1 :] = [0] * (8 - level)
            numbered = bullet["kind"] == "autonum"
            counts[level] = counts[level] + 1 if numbered else 0
            line = f"{counts[level]}. " if numbered else "- "
        lines.append(line + inline(text))
    return "<br>".join(lines)


def joined(blocks) -> str:
    """Markdown would join a list to the one just above it, so an empty comment ends that."""
    out = []
    for before, item in zip([None, *blocks], blocks):
        if getattr(item, "opens", False) and isinstance(before, Item):
            out.append("<!-- -->")
        out.append(item)
    return "\n\n".join(out)


def table_markdown(table: Table) -> str | None:
    rows = [
        [
            cell_markdown(cell.text_frame)
            if cell._tc.txBody is not None and not cell.is_spanned
            else ""
            for cell in row.cells
        ]
        for row in table.rows
    ]
    if not rows or all(not r for r in rows):
        return None
    width = len(rows[0])
    if width and all(len(r) == width for r in rows):
        lines = [f"| {' | '.join(r)} |" for r in rows]
        lines.insert(1, "|" + " --- |" * width)
        return "\n".join(lines)
    return "<br>\n".join(literal_start(" \\| ".join(r)) if r else "&#32;" for r in rows)


def slide_markdown(walker, index, slide, notes, tables):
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
        if not is_title and paragraphs_of(shape) is not None:
            styles = walker.inherited_styles(shape._element, slide.part)
            blocks += paragraph_blocks(shape.text_frame, styles)
        if tables:
            table = table_of(shape)
            if table is not None:
                text = table_markdown(table)
                if text is not None:
                    blocks.append(text)
    if notes and notes_paragraphs(slide) is not None:
        blocks.append("### Notes")
        blocks += paragraph_blocks(slide.notes_slide.notes_placeholder.text_frame)
    return joined(blocks)


def markdown(prs, notes, tables):
    walker = oracle_tree.Walker(prs, {})
    out = "\n\n".join(
        slide_markdown(walker, i, slide, notes, tables) for i, _, slide in slides(prs)
    )
    return out + "\n" if out else ""


def reference(path):
    global MARKERS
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
    MARKERS = False
    unmarked = markdown(prs, True, False)
    MARKERS = True
    after = oracle_tree.snapshot(prs)
    return {
        "records": records,
        "markdown": documents,
        "unmarked": unmarked,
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
