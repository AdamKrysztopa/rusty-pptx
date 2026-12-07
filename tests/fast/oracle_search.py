"""Oracle side of the FAST search tests: every paragraph python-pptx 1.0.2 reads, with its address.

Runs as `.venv-oracle/bin/python -I tests/fast/oracle_search.py PATH OUT [--plant-unguarded]
[--notes] [--match LITERAL]`. It imports python-pptx, the standard library and `oracle_tree` (for
its package snapshot) only.

Slides come from `prs.part._element.sldIdLst` and the presentation part's relationships, never
`prs.slides` (it renames slide parts and adds a list). The index and id are the list entry's.
A text frame is read only where the element already has its `p:txBody`; `--plant-unguarded`
reads `shape.text_frame` regardless, so a test can show the before/after snapshot reports it.
A notes paragraph path starts with -1, then the notes placeholder's place among the notes
slide's shapes.

`--match LITERAL` is the timed form a benchmark runs: the same walk, only the hit records kept.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys

from pptx import Presentation
from pptx.oxml.ns import qn
from pptx.table import Table

_spec = importlib.util.spec_from_file_location(
    "oracle_tree", pathlib.Path(__file__).resolve().with_name("oracle_tree.py")
)
oracle_tree = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oracle_tree)

PLANT = False


def text_frame_of(shape):
    el = shape._element
    if el.tag == qn("p:sp") and (el.txBody is not None or PLANT):
        return shape.text_frame
    return None


def table_of(shape):
    el = shape._element
    if el.tag != qn("p:graphicFrame"):
        return None
    found = el.xpath("./a:graphic/a:graphicData/a:tbl")
    return Table(found[0], shape) if found else None


def shape_paragraphs(shape, path):
    frame = text_frame_of(shape)
    if frame is not None:
        for p_idx, para in enumerate(frame.paragraphs):
            yield [*path, p_idx], para.text
    table = table_of(shape)
    if table is not None:
        for r_idx, row in enumerate(table.rows):
            for c_idx, cell in enumerate(row.cells):
                if cell.is_spanned or cell._tc.txBody is None:
                    continue
                for p_idx, para in enumerate(cell.text_frame.paragraphs):
                    yield [*path, r_idx, c_idx, p_idx], para.text
    if shape._element.tag == qn("p:grpSp"):
        for idx, child in enumerate(shape.shapes):
            yield from shape_paragraphs(child, [*path, idx])


def notes_paragraphs(slide):
    if not slide.has_notes_slide:
        return
    notes = slide.notes_slide
    holder = notes.notes_placeholder
    if holder is None or holder._element.txBody is None:
        return
    shapes = list(notes._element.cSld.spTree.iter_shape_elms())
    at = shapes.index(holder._element)
    for p_idx, para in enumerate(holder.text_frame.paragraphs):
        yield [-1, at, p_idx], para.text


def slides(prs):
    lst = prs.part._element.sldIdLst
    if lst is None:
        return
    for index, entry in enumerate(lst):
        yield index, entry.id, prs.part.related_part(entry.rId).slide


def paragraphs(prs, notes):
    for index, slide_id, slide in slides(prs):
        for path, text in (
            (p, t)
            for i, shape in enumerate(slide.shapes)
            for p, t in shape_paragraphs(shape, [i])
        ):
            yield index, slide_id, path, text
        if notes:
            for path, text in notes_paragraphs(slide):
                yield index, slide_id, path, text


def literal_hits(prs, literal, notes):
    """The hit records of a case-sensitive literal: leftmost, non-overlapping, code-point offsets."""
    hits = []
    width = len(literal)
    for index, slide_id, path, text in paragraphs(prs, notes):
        at = text.find(literal)
        while at != -1:
            hits.append((index, slide_id, path, at, at + width, text[at : at + width]))
            at = text.find(literal, at + width)
    return hits


def main(argv):
    global PLANT
    path, out = argv[0], argv[1]
    PLANT = "--plant-unguarded" in argv
    notes = "--notes" in argv
    prs = Presentation(path)
    before = oracle_tree.snapshot(prs)
    if "--match" in argv:
        literal = argv[argv.index("--match") + 1]
        result = {"hits": literal_hits(prs, literal, notes)}
    else:
        result = {
            "paragraphs": [
                {"slide_index": i, "slide_id": s, "path": p, "text": t}
                for i, s, p, t in paragraphs(prs, notes)
            ]
        }
    after = oracle_tree.snapshot(prs)
    result["changed_parts"] = oracle_tree.changes(before, after)
    result["renamed_parts"] = oracle_tree.renames(before, after)
    with open(out, "w", encoding="utf-8") as sink:
        json.dump(result, sink, allow_nan=False)


if __name__ == "__main__":
    main(sys.argv[1:])
