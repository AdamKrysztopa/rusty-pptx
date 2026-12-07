"""Builds the deck the FP6 tests run on (run in `.venv-oracle`):

    python tests/fast/make_fp6_deck.py OUT.pptx

One deck with everything inventory, metadata, thumbnail and media extraction decide: a movie that
python-pptx relates twice (video and media) and its poster, explicit fonts in a group and in a
table cell, notes present, empty and absent, an external link, a media part outside
`ppt/media/`, an orphan member, a relocated core properties part; the template's thumbnail stays.
"""

from __future__ import annotations

import io
import random
import sys
import zipfile

from lxml import etree
from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import Part
from pptx.opc.packuri import PackURI
from pptx.util import Inches

CORE_MOVED = "docProps/relocated-core.xml"
OUTSIDE = "ppt/extra/clip.png"
ORPHAN = "ppt/orphans/unused.png"


def png(color):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(buffer, "PNG")
    return buffer.getvalue()


def font(run, name):
    run.font.name = name


def build(path):
    prs = Presentation()
    prs.core_properties.title = "FP6"
    prs.core_properties.revision = 7
    blank = prs.slide_layouts[6]

    first = prs.slides.add_slide(blank)
    box = first.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1))
    runs = box.text_frame.paragraphs[0]
    for text, face in (("a", "Calibri"), ("b", "Calibri"), ("c", "")):
        run = runs.add_run()
        run.text = text
        font(run, face or "x")
        if not face:
            run._r.rPr.latin.set("typeface", "")
    group = first.shapes.add_group_shape()
    inner = group.shapes.add_group_shape()
    leaf = inner.shapes.add_textbox(Inches(1), Inches(2), Inches(2), Inches(1))
    leaf.text_frame.text = "grouped"
    font(leaf.text_frame.paragraphs[0].runs[0], "Courier New")
    table = first.shapes.add_table(
        2, 2, Inches(1), Inches(4), Inches(4), Inches(1)
    ).table
    table.cell(0, 0).text = "cell"
    font(table.cell(0, 0).text_frame.paragraphs[0].runs[0], "Wingdings")
    table.cell(0, 0).merge(table.cell(0, 1))
    table.cell(0, 1).text_frame.text = "spanned"
    font(table.cell(0, 1).text_frame.paragraphs[0].runs[0], "Spanned Face")
    link = first.shapes.add_textbox(Inches(5), Inches(1), Inches(2), Inches(1))
    link.text_frame.text = "link"
    link.text_frame.paragraphs[0].runs[0].hyperlink.address = "https://example.test/fp6"
    first.notes_slide.notes_text_frame.text = "speaker notes"

    second = prs.slides.add_slide(blank)
    movie = io.BytesIO(random.Random(6).randbytes(300_000))
    second.shapes.add_movie(
        movie, 0, 0, Inches(2), Inches(2), poster_frame_image=io.BytesIO(png((9, 9, 9)))
    )
    second.notes_slide.notes_text_frame.text = ""

    third = prs.slides.add_slide(blank)
    package = prs.part.package
    clip = Part(PackURI("/" + OUTSIDE), "image/png", package, png((200, 20, 20)))
    third.part.relate_to(clip, RT.IMAGE)
    third.shapes.add_picture(io.BytesIO(png((1, 2, 3))), 0, 0)

    buffer = io.BytesIO()
    prs.save(buffer)
    write(path, buffer.getvalue())


def write(path, data):
    """The saved deck with a relocated core properties part and an orphan."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED)
    for info in src.infolist():
        body = src.read(info.filename)
        name = info.filename
        if name == "docProps/core.xml":
            name = CORE_MOVED
        elif name == "_rels/.rels":
            root = etree.fromstring(body)
            for rel in root:
                if rel.get("Target") == "docProps/core.xml":
                    rel.set("Target", CORE_MOVED)
            body = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
        elif name == "[Content_Types].xml":
            root = etree.fromstring(body)
            for item in root:
                if item.get("PartName") == "/docProps/core.xml":
                    item.set("PartName", "/" + CORE_MOVED)
            body = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
        out.writestr(name, body)
    out.writestr(ORPHAN, png((5, 5, 5)))
    out.close()


if __name__ == "__main__":
    build(sys.argv[1])
