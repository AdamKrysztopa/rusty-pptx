"""Builds the deck the FAST export tests run on (run in `.venv-oracle`):

    python tests/fast/make_export_deck.py OUT.pptx
    python tests/fast/make_export_deck.py --reordered OUT.pptx
    python tests/fast/make_export_deck.py --edge NAME OUT.pptx

The first deck has one slide per case the text and Markdown exports must decide. The second is
the same deck with its slide list reordered and its slide parts under names that are not
`slideN.xml`. `--edge NAME` writes one of the small decks in `EDGES`, each built around a
single case an export got wrong once.
"""

from __future__ import annotations

import io
import re
import sys
import zipfile

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.oxml.ns import qn
from pptx.util import Inches

BOX = (Inches(1), Inches(1), Inches(5), Inches(3))


def blank(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def png():
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), (10, 90, 200)).save(buffer, "PNG")
    buffer.seek(0)
    return buffer


def raw_paragraph(frame, *children):
    """A paragraph made of `("r", text)`, `("br",)` and `("fld", text)` children, text verbatim."""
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


def textbox(slide, left, top, *paragraphs):
    shape = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(2), Inches(1))
    frame = shape.text_frame
    clear(frame)
    for children in paragraphs:
        raw_paragraph(frame, *children)
    return shape


def table_slide(prs):
    slide = blank(prs)
    table = slide.shapes.add_table(
        3, 3, Inches(1), Inches(1), Inches(6), Inches(2)
    ).table
    table.cell(0, 0).text = "head | one"
    table.cell(0, 1).text = "two"
    table.cell(0, 2).text = "three"
    table.cell(1, 0).text = "merged"
    table.cell(1, 0).merge(table.cell(2, 1))
    table.cell(1, 2).text_frame.text = "first\nsecond"
    table.cell(2, 2).text = "tab\there"
    table.cell(1, 1).text_frame.text = "shadowed text"
    bare = table.cell(0, 2)._tc
    bare.remove(bare.txBody)
    return slide


def ragged_table_slide(prs):
    slide = blank(prs)
    table = slide.shapes.add_table(
        2, 3, Inches(1), Inches(1), Inches(6), Inches(2)
    ).table
    for r in range(2):
        for c in range(3):
            table.cell(r, c).text = f"r{r}c{c}"
    last = table._tbl.tr_lst[1]
    last.remove(last.tc_lst[2])
    return slide


def build(path):
    prs = Presentation()

    one = prs.slides.add_slide(prs.slide_layouts[1])
    one.shapes.title.text_frame.text = "  Spaced \t title\x0bwith break  "
    body = one.placeholders[1].text_frame
    clear(body)
    raw_paragraph(
        body,
        ("r", "a*b_c[d]e`f|g\\h ~ & < > ok"),
        ("br",),
        ("r", "after break"),
        ("fld", "7"),
    )
    raw_paragraph(body)
    raw_paragraph(body, ("r", "# not a heading"))
    raw_paragraph(body, ("r", "- not a list"))
    raw_paragraph(body, ("r", "12. not numbered"))
    raw_paragraph(body, ("r", " leading space"))
    raw_paragraph(body, ("r", "soft\nbreak\r\nand\rcarriage"))
    raw_paragraph(body, ("r", "Zażółć gęślą jaźń 😀   end"))
    one.notes_slide.notes_text_frame.text = "speaker *notes*\nsecond line"

    two = prs.slides.add_slide(prs.slide_layouts[0])
    two.shapes.title.text_frame.text = "Centered title"
    two.placeholders[1].text_frame.text = "sub"

    three = prs.slides.add_slide(prs.slide_layouts[5])
    three.shapes.title.text_frame.text = ""
    textbox(three, 1, 3, [("r", "below an empty title")])
    three.notes_slide.notes_text_frame.text = ""

    four = prs.slides.add_slide(prs.slide_layouts[1])
    four.shapes.title.text_frame.text = "Same"
    four.placeholders[1].text_frame.text = "Same"

    five = prs.slides.add_slide(prs.slide_layouts[1])
    five._element.cSld.spTree.remove(five.shapes.title._element)
    five.placeholders[1].text_frame.text = "no title shape"

    six = blank(prs)
    outer = six.shapes.add_group_shape()
    inner = outer.shapes.add_group_shape()
    inner.shapes.add_textbox(
        Inches(1), Inches(1), Inches(1), Inches(1)
    ).text_frame.text = "deep"
    outer.shapes.add_textbox(
        Inches(2), Inches(2), Inches(1), Inches(1)
    ).text_frame.text = "shallow"
    textbox(six, 1, 5, [("r", "after groups")])

    table_slide(prs)
    ragged_table_slide(prs)

    seven = prs.slides.add_slide(prs.slide_layouts[1])
    group = seven.shapes.add_group_shape()
    group._element.append(seven.shapes.title._element)

    eight = blank(prs)
    eight.shapes.add_picture(png(), Inches(1), Inches(1))
    data = CategoryChartData()
    data.categories = ["a", "b"]
    data.add_series("S", (1.0, 2.0))
    eight.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *BOX, data)
    bare = textbox(eight, 1, 6, [("r", "never read")])
    bare._element.remove(bare._element.txBody)

    blank(prs)

    no_body = blank(prs)
    no_body.notes_slide.notes_text_frame.text = "to be removed"
    placeholder = no_body.notes_slide.notes_placeholder._element
    placeholder.remove(placeholder.txBody)

    no_placeholder = blank(prs)
    no_placeholder.notes_slide.notes_text_frame.text = "also removed"
    gone = no_placeholder.notes_slide.notes_placeholder._element
    gone.getparent().remove(gone)

    prs.save(path)


def table_title_deck(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    title = slide.shapes.title._element
    title.getparent().remove(title)
    frame = slide.shapes.add_table(2, 2, Inches(1), Inches(1), Inches(4), Inches(1))
    frame.table.cell(0, 0).text = "head"
    frame.table.cell(0, 1).text = "other"
    frame.table.cell(1, 0).text = "a"
    frame.table.cell(1, 1).text = "b"
    ph = etree.SubElement(frame._element.nvGraphicFramePr.nvPr, qn("p:ph"))
    ph.set("type", "tbl")
    ph.set("idx", "0")
    textbox(slide, 1, 5, [("r", "after the table")])


def closing_hash_deck(prs):
    for title in ("Topic #", "Hashes ###", "Slash \\#", "#", "Mid # word"):
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text_frame.text = title


def drop_cells(table, row, keep):
    tr = table._tbl.tr_lst[row]
    for tc in tr.tc_lst[keep:]:
        tr.remove(tc)


def ragged_marker_deck(prs):
    """Ragged tables whose rows start like blocks. The first has a row without cells in the
    middle, the second at the start and the last at the end of the deck."""
    slide = blank(prs)
    table = slide.shapes.add_table(
        5, 3, Inches(1), Inches(1), Inches(6), Inches(2)
    ).table
    for r, first in enumerate(("# Heading", "1. Item", "- bullet", "", "=")):
        for c in range(3):
            table.cell(r, c).text = first if c == 0 else f"r{r}c{c}"
    drop_cells(table, 1, 1)
    drop_cells(table, 3, 0)
    drop_cells(table, 4, 1)
    slide = blank(prs)
    table = slide.shapes.add_table(
        2, 2, Inches(1), Inches(1), Inches(6), Inches(2)
    ).table
    table.cell(1, 0).text = "second"
    table.cell(1, 1).text = "row"
    drop_cells(table, 0, 0)
    slide = blank(prs)
    table = slide.shapes.add_table(
        2, 2, Inches(1), Inches(1), Inches(6), Inches(2)
    ).table
    table.cell(0, 0).text = "last"
    table.cell(0, 1).text = "slide"
    drop_cells(table, 1, 0)


def break_only_deck(prs):
    slide = blank(prs)
    textbox(
        slide,
        1,
        1,
        [("r", "before")],
        [("br",)],
        [("br",), ("br",)],
        [],
        [("r", "   ")],
        [("r", "after")],
    )


def notes_frame_deck(prs):
    """Notes with no `p:txBody` on the body placeholder, with an empty one, and with text."""
    missing = blank(prs)
    missing.notes_slide.notes_text_frame.text = "to be removed"
    holder = missing.notes_slide.notes_placeholder._element
    holder.remove(holder.txBody)
    empty = blank(prs)
    empty.notes_slide.notes_text_frame.text = ""
    kept = blank(prs)
    kept.notes_slide.notes_text_frame.text = "kept"


EDGES = {
    "table-title": table_title_deck,
    "closing-hash": closing_hash_deck,
    "ragged-markers": ragged_marker_deck,
    "break-only": break_only_deck,
    "notes-frame": notes_frame_deck,
}


def build_edge(name, path):
    prs = Presentation()
    EDGES[name](prs)
    prs.save(path)


def reorder(path):
    """The deck with its first two slide-list entries swapped and every slide part renamed."""
    source = io.BytesIO()
    build(source)
    out = io.BytesIO()
    with (
        zipfile.ZipFile(source) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        names = {
            n: re.sub(r"slides/slide(\d+)\.xml", r"slides/part-\1-x.xml", n)
            for n in src.namelist()
        }
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename.endswith((".xml", ".rels")):
                text = data.decode("utf-8")
                text = re.sub(r"slides/slide(\d+)\.xml", r"slides/part-\1-x.xml", text)
                if info.filename == "ppt/presentation.xml":
                    ids = re.findall(r"<p:sldId [^>]*/>", text)
                    text = text.replace(ids[0], "\0A").replace(ids[1], "\0B")
                    text = text.replace("\0A", ids[1]).replace("\0B", ids[0])
                data = text.encode("utf-8")
            new = names[info.filename]
            new = re.sub(
                r"_rels/slide(\d+)\.xml\.rels", r"_rels/part-\1-x.xml.rels", new
            )
            dst.writestr(new, data)
    with open(path, "wb") as sink:
        sink.write(out.getvalue())


if __name__ == "__main__":
    if sys.argv[1] == "--edge":
        build_edge(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "--reordered":
        reorder(sys.argv[2])
    else:
        build(sys.argv[1])
