"""Builds the deck of `reader_features.py`'s test (run in `.venv-oracle`):

python tests/fast/make_feature_deck.py OUT.pptx
"""

from __future__ import annotations

import io
import sys

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.oxml import parse_xml
from pptx.oxml.ns import qn
from pptx.util import Inches

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
P14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"


def c_nv_pr(shape):
    return shape._element.xpath("./*[1]/p:cNvPr")[0]


def png():
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), (0, 120, 60)).save(buffer, "PNG")
    buffer.seek(0)
    return buffer


def build(out: str) -> None:
    prs = Presentation()
    first = prs.slides.add_slide(prs.slide_layouts[6])
    first._element.set("show", "0")
    second = prs.slides.add_slide(prs.slide_layouts[6])
    picture = second.shapes.add_picture(png(), 0, 0)
    c_nv_pr(picture).set("descr", "a green square")
    c_nv_pr(picture).set("title", "square")
    box = second.shapes.add_textbox(Inches(1), Inches(1), Inches(1), Inches(1))
    c_nv_pr(box).set("hidden", "1")
    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("s", (1,))
    chart = second.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(4), Inches(3), data
    ).chart
    chart.chart_title.text_frame.text = "Revenue"
    sections = "".join(
        f'<p14:section name="{name}" id="{{{name}}}"><p14:sldIdLst>'
        f'<p14:sldId id="{slide.slide_id}"/></p14:sldIdLst></p14:section>'
        for name, slide in (("Start", first), ("Rest", second))
    )
    ext = parse_xml(
        f'<p:ext xmlns:p="{P}" xmlns:p14="{P14}" uri="x">'
        f"<p14:sectionLst>{sections}</p14:sectionLst></p:ext>"
    )
    etree.SubElement(prs.part._element, qn("p:extLst")).append(ext)
    prs.save(out)


if __name__ == "__main__":
    build(sys.argv[1])
