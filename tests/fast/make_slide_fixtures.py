"""Builds the decks the slide-operation tests use with python-pptx (run in `.venv-oracle`):

    python tests/fast/make_slide_fixtures.py OUTDIR [--sdk-clean]

`base.pptx` holds slide jumps in every direction, a shared picture, notes, a chart with its
workbook and an external link. The others share its template: `other.pptx` has other content,
`theme.pptx` a master family whose theme differs, `geometry.pptx` a layout of the same name with
other placeholder geometry, `moved.pptx` the same family under other member paths and `wide.pptx`
another slide size.

`--sdk-clean` leaves out the one construct the Open XML SDK rejects in a source (a second slide
relationship on a notes slide); python-pptx's negative chart axis ids are always made positive.
"""

from __future__ import annotations

import io
import pathlib
import sys

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.packuri import PackURI
from pptx.oxml.ns import qn
from pptx.util import Inches

BOX = (Inches(1), Inches(1), Inches(4), Inches(3))
NEXT_SLIDE = "ppaction://hlinkshowjump?jump=nextslide"


def png(colour):
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), colour).save(buffer, "PNG")
    buffer.seek(0)
    return buffer


def run_jump(owner_part, run, target):
    rid = owner_part.relate_to(target.part, RT.SLIDE)
    r_pr = run._r.get_or_add_rPr()
    link = etree.SubElement(r_pr, qn("a:hlinkClick"))
    link.set(qn("r:id"), rid)
    link.set("action", "ppaction://hlinksldjump")


def slide_with_text(prs, layout, text):
    slide = prs.slides.add_slide(prs.slide_layouts[layout])
    box = slide.shapes.add_textbox(Inches(1), Inches(5), Inches(4), Inches(1))
    box.text_frame.text = text
    return slide, box


def chart(slide, categories, values):
    data = CategoryChartData()
    data.categories = categories
    data.add_series("Series", values)
    frame = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *BOX, data)
    for element in frame.chart.part._element.iter(qn("c:axId"), qn("c:crossAx")):
        element.set("val", str(abs(int(element.get("val")))))


def build_base(path, sdk_clean=False):
    prs = Presentation()
    s0 = prs.slides.add_slide(prs.slide_layouts[1])
    s0.shapes.title.text_frame.text = "Alpha"
    s0.placeholders[1].text_frame.text = "first"
    s1, box1 = slide_with_text(prs, 6, "second")
    s2, _ = slide_with_text(prs, 6, "third")
    s3 = prs.slides.add_slide(prs.slide_layouts[1])
    s3.shapes.title.text_frame.text = "Chart"
    s4 = prs.slides.add_slide(prs.slide_layouts[5])
    s4.shapes.title.text_frame.text = "Fifth"
    slide_with_text(prs, 6, "sixth")
    s6 = prs.slides.add_slide(prs.slide_layouts[1])
    s6.shapes.title.text_frame.text = "Seventh"

    forward = s0.shapes.add_textbox(Inches(1), Inches(6), Inches(4), Inches(1))
    forward.text_frame.text = "to third"
    forward.click_action.target_slide = s2
    external = s0.shapes.add_textbox(Inches(6), Inches(6), Inches(3), Inches(1))
    external.text_frame.text = "web"
    external.text_frame.paragraphs[0].runs[
        0
    ].hyperlink.address = "https://example.com/a"

    run_jump(s1.part, box1.text_frame.paragraphs[0].runs[0], s0)
    own = s1.shapes.add_textbox(Inches(6), Inches(5), Inches(3), Inches(1))
    own.text_frame.text = "self"
    own.click_action.target_slide = s1
    s1.shapes.add_picture(png((200, 30, 30)), Inches(1), Inches(1))
    s2.shapes.add_picture(png((200, 30, 30)), Inches(1), Inches(1))
    s2.notes_slide.notes_text_frame.text = "notes of third"
    note_run = s2.notes_slide.notes_text_frame.paragraphs[0].runs[0]
    if not sdk_clean:
        run_jump(s2.notes_slide.part, note_run, s4)
    chart(s3, ["a", "b", "c"], (1.0, 2.0, 3.0))
    following = s4.shapes.add_textbox(Inches(1), Inches(5), Inches(4), Inches(1))
    following.text_frame.text = "next"
    link = etree.SubElement(following._element.nvSpPr.cNvPr, qn("a:hlinkClick"))
    link.set(qn("r:id"), "")
    link.set("action", NEXT_SLIDE)
    s6.notes_slide.notes_text_frame.text = "notes of seventh"
    prs.core_properties.title = "Base"
    prs.save(path)


def build_other(path):
    prs = Presentation()
    a = prs.slides.add_slide(prs.slide_layouts[1])
    a.shapes.title.text_frame.text = "Other one"
    b, _ = slide_with_text(prs, 6, "other two")
    b.shapes.add_picture(png((30, 30, 200)), Inches(1), Inches(1))
    b.notes_slide.notes_text_frame.text = "other notes"
    c = prs.slides.add_slide(prs.slide_layouts[1])
    c.shapes.title.text_frame.text = "Other chart"
    chart(c, ["x", "y"], (5.0, 6.0))
    d, box = slide_with_text(prs, 5, "other four")
    d.shapes.title.text_frame.text = "Other four"
    run_jump(d.part, box.text_frame.paragraphs[0].runs[0], a)
    prs.save(path)


def build_theme(path):
    prs = Presentation()
    theme = prs.slide_master.part.part_related_by(RT.THEME)
    theme._blob = theme.blob.replace(b'name="Office Theme"', b'name="Another Theme"', 1)
    s, _ = slide_with_text(prs, 6, "themed")
    s.notes_slide.notes_text_frame.text = "themed notes"
    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text_frame.text = "Themed two"
    prs.save(path)


def build_geometry(path):
    prs = Presentation()
    layout = prs.slide_layouts[1]
    title = layout.placeholders[0]
    title.left, title.top = Inches(2), Inches(2)
    title.width, title.height = Inches(5), Inches(1)
    s = prs.slides.add_slide(layout)
    s.shapes.title.text_frame.text = "Moved title"
    slide_with_text(prs, 6, "geometry")
    prs.save(path)


def build_moved(path):
    prs = Presentation()
    master = prs.slide_master
    master.part.partname = PackURI("/ppt/slideMasters/slideMaster7.xml")
    for at, layout in enumerate(prs.slide_layouts):
        layout.part.partname = PackURI(f"/ppt/slideLayouts/slideLayout{20 + at}.xml")
    theme = master.part.part_related_by(RT.THEME)
    theme.partname = PackURI("/ppt/theme/theme9.xml")
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text_frame.text = "Moved"
    s2, _ = slide_with_text(prs, 6, "moved two")
    s2.shapes.add_picture(png((200, 30, 30)), Inches(1), Inches(1))
    prs.save(path)


def build_wide(path):
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    slide_with_text(prs, 6, "wide")
    prs.save(path)


def main(out, sdk_clean=False):
    out = pathlib.Path(out)
    for name, build in (
        ("base", build_base),
        ("other", build_other),
        ("theme", build_theme),
        ("geometry", build_geometry),
        ("moved", build_moved),
        ("wide", build_wide),
    ):
        if build is build_base:
            build(str(out / f"{name}.pptx"), sdk_clean)
        else:
            build(str(out / f"{name}.pptx"))


if __name__ == "__main__":
    main(sys.argv[1], "--sdk-clean" in sys.argv[2:])
