"""Builds the deck of the hidden-flag and alternative-text tests (run in `.venv-oracle`):

    python tests/fast/make_hidden_deck.py OUT.pptx

Every text that `include_hidden=False` must drop holds `SECRET`; every other holds `OPEN`.
"""

from __future__ import annotations

import io
import sys

from pptx import Presentation
from pptx.enum.shapes import MSO_CONNECTOR
from pptx.util import Inches

SHOWS = (None, "0", "false", "1", "true", "garbage", None)


def png():
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), (10, 90, 200)).save(buffer, "PNG")
    buffer.seek(0)
    return buffer


def mark(shape, **attributes):
    c_nv_pr = shape._element.xpath("./*[1]/p:cNvPr")[0]
    for name, value in attributes.items():
        c_nv_pr.set(name, value)
    return shape


def box(shapes, name, text, **attributes):
    shape = shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
    shape.name = name
    shape.text_frame.text = text
    return mark(shape, **attributes)


def table(shapes, name, text, **attributes):
    frame = shapes.add_table(1, 1, Inches(1), Inches(1), Inches(2), Inches(1))
    frame.name = name
    frame.table.cell(0, 0).text = text
    return mark(frame, **attributes)


def first_slide(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "OPEN title"
    shapes = slide.shapes
    box(shapes, "plain", "OPEN plain")
    box(shapes, "one", "SECRET one", hidden="1")
    box(shapes, "true", "SECRET true", hidden="true")
    box(shapes, "zero", "OPEN zero", hidden="0")
    box(shapes, "false", "OPEN false", hidden="false")
    box(shapes, "garbage", "OPEN garbage", hidden="yes")

    picture = shapes.add_picture(png(), Inches(1), Inches(1))
    picture.name = "picture"
    mark(picture, hidden="1", descr="a picture", title="its title")
    table(shapes, "table", "SECRET table", hidden="1")
    line = shapes.add_connector(MSO_CONNECTOR.STRAIGHT, 0, 0, Inches(1), Inches(1))
    line.name = "connector"
    mark(line, hidden="1", descr="a line")

    hidden = shapes.add_group_shape()
    hidden.name = "hidden group"
    box(hidden.shapes, "unflagged child", "SECRET unflagged child")
    inner = hidden.shapes.add_group_shape()
    inner.name = "inner group"
    box(inner.shapes, "grandchild", "SECRET grandchild")
    mark(hidden, hidden="1", descr="a group", title="grouped")

    shown = shapes.add_group_shape()
    shown.name = "shown group"
    box(shown.shapes, "hidden child", "SECRET child", hidden="1")
    box(shown.shapes, "shown child", "OPEN child")

    box(shapes, "empty alt", "OPEN empty alt", descr="", title="")
    box(shapes, "blank alt", "OPEN blank alt", descr="   ", title="\t")
    box(shapes, "lines alt", "OPEN lines alt", descr="one\ntwo", title="a\r\nb")
    table(shapes, "shown table", "OPEN table", descr="table alt")
    slide.notes_slide.notes_text_frame.text = "OPEN notes"


def build(out: str) -> None:
    prs = Presentation()
    first_slide(prs)
    for show in SHOWS[1:-1]:
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        word = "SECRET" if show in ("0", "false") else "OPEN"
        slide.shapes.title.text = f"{word} title show={show}"
        box(slide.shapes, "body", f"{word} body show={show}")
        slide.notes_slide.notes_text_frame.text = f"{word} notes show={show}"
        slide._element.set("show", show)
    last = prs.slides.add_slide(prs.slide_layouts[5])
    mark(last.shapes.title, hidden="1")
    last.shapes.title.text = "SECRET hidden title"
    box(last.shapes, "body", "OPEN body under a hidden title")
    notes = last.notes_slide
    notes.notes_text_frame.text = "SECRET hidden notes"
    mark(notes.notes_placeholder, hidden="1")
    prs.save(out)


if __name__ == "__main__":
    build(sys.argv[1])
