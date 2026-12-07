"""Builds the small deck the FAST search tests run on (run in `.venv-oracle`):

    python tests/fast/make_search_deck.py OUT.pptx
    python tests/fast/make_search_deck.py --reordered OUT.pptx

Slide 1 holds text boxes, a nested group, a table with a merge origin and a spanned cell, and two
shapes with the same shape id. Slide 2 has a title and body placeholder and notes, so a slide
paragraph and a notes paragraph share the path `[1, 0]` once the notes prefix is dropped. The
reordered deck swaps the first two slide-list entries and renames the slide parts.
"""

from __future__ import annotations

import io
import re
import sys
import zipfile

from lxml import etree
from pptx import Presentation
from pptx.oxml.ns import qn
from pptx.util import Inches


def paragraph(frame, *children):
    """A paragraph of `("r", text)`, `("br",)` and `("fld", text)` children, text verbatim."""
    p = etree.SubElement(frame._txBody, qn("a:p"))
    for child in children:
        if child[0] == "r":
            r = etree.SubElement(p, qn("a:r"))
            etree.SubElement(r, qn("a:t")).text = child[1]
        elif child[0] == "br":
            etree.SubElement(p, qn("a:br"))
        else:
            fld = etree.SubElement(p, qn("a:fld"))
            fld.set("id", "{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}")
            fld.set("type", "slidenum")
            etree.SubElement(fld, qn("a:t")).text = child[1]
    return p


def clear(frame):
    for p in frame._txBody.findall(qn("a:p")):
        frame._txBody.remove(p)


def textbox(shapes, left, top, *paragraphs):
    shape = shapes.add_textbox(Inches(left), Inches(top), Inches(2), Inches(1))
    clear(shape.text_frame)
    for children in paragraphs:
        paragraph(shape.text_frame, *children)
    return shape


def first_slide(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    textbox(
        slide.shapes,
        0.5,
        0.5,
        [("r", "café budget")],
        [("r", "caf"), ("r", "é bud"), ("r", "get")],
        [("r", "slide "), ("fld", "7"), ("r", " here")],
        [("r", "café"), ("br",), ("r", "budget")],
        [("r", "budgetbudget budget")],
        [],
        [("r", "😀 Zażółć café budget 😀 café budget")],
        [("r", "CAFÉ Budget"), ("br",), ("r", "ß SS")],
        [("r", "İ i İi")],
        [("r", "a.b a+b axb")],
    )
    outer = slide.shapes.add_group_shape()
    textbox(outer.shapes, 1, 1, [("r", "group café budget")])
    inner = outer.shapes.add_group_shape()
    textbox(inner.shapes, 2, 2, [("r", "nested café budget")], [("r", "two")])
    textbox(inner.shapes, 2, 3, [("r", "Budget café")])
    after = textbox(slide.shapes, 4, 0.5, [("r", "café budget after the group")])
    after._element.nvSpPr.cNvPr.set("id", "2")
    slide.shapes[0]._element.nvSpPr.cNvPr.set("id", "2")
    table = slide.shapes.add_table(
        3, 3, Inches(1), Inches(4), Inches(6), Inches(2)
    ).table
    table.cell(0, 0).text = "head"
    table.cell(0, 1).text = "café"
    table.cell(0, 2).text = "budget"
    table.cell(1, 0).text = "café budget origin"
    table.cell(1, 0).merge(table.cell(2, 1))
    table.cell(1, 1).text_frame.text = "café budget shadow"
    table.cell(1, 2).text_frame.text = "first café\nbudget café budget"
    table.cell(2, 2).text = "café budget last"
    bare = table.cell(0, 0)._tc
    bare.remove(bare.txBody)
    return slide


def second_slide(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text_frame.text = "café budget title"
    body = slide.placeholders[1].text_frame
    body.text = "café budget body"
    slide.notes_slide.notes_text_frame.text = "notes café budget\nsecond café budget"
    return slide


def build(path):
    prs = Presentation()
    first_slide(prs)
    second_slide(prs)
    third = prs.slides.add_slide(prs.slide_layouts[6])
    textbox(third.shapes, 1, 1, [("r", "no hit here")])
    prs.save(path)


def reorder(path):
    source = io.BytesIO()
    build(source)
    out = io.BytesIO()
    with (
        zipfile.ZipFile(source) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            data = src.read(info.filename)
            name = re.sub(
                r"slides/slide(\d+)\.xml", r"slides/part-\1-x.xml", info.filename
            )
            name = re.sub(
                r"_rels/slide(\d+)\.xml\.rels", r"_rels/part-\1-x.xml.rels", name
            )
            if info.filename.endswith((".xml", ".rels")):
                text = data.decode("utf-8")
                text = re.sub(r"slides/slide(\d+)\.xml", r"slides/part-\1-x.xml", text)
                if info.filename == "ppt/presentation.xml":
                    ids = re.findall(r"<p:sldId [^>]*/>", text)
                    text = text.replace(ids[0], "\0A").replace(ids[1], "\0B")
                    text = text.replace("\0A", ids[1]).replace("\0B", ids[0])
                data = text.encode("utf-8")
            dst.writestr(name, data)
    with open(path, "wb") as sink:
        sink.write(out.getvalue())


if __name__ == "__main__":
    if sys.argv[1] == "--reordered":
        reorder(sys.argv[2])
    else:
        build(sys.argv[1])
