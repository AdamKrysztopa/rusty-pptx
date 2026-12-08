"""Builds a deck whose booleans carry XML white space, which `xsd:boolean` collapses (run in
`.venv-oracle`):

    python tests/fast/make_padded_deck.py OUT.pptx

Every text that `include_hidden=False` must drop holds `SECRET`; every other holds `OPEN`.
"""

from __future__ import annotations

import sys

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.oxml.ns import qn
from pptx.util import Inches


def flag(shape, value: str) -> None:
    shape._element.xpath("./*[1]/p:cNvPr")[0].set("hidden", value)


def box(shapes, text: str, hidden: str | None = None):
    shape = shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
    shape.text_frame.text = text
    if hidden is not None:
        flag(shape, hidden)
    return shape


def main(out: str) -> None:
    prs = Presentation()
    first = prs.slides.add_slide(prs.slide_layouts[6])
    box(first.shapes, "OPEN plain")
    box(first.shapes, "OPEN padded false", " false ")
    box(first.shapes, "SECRET one", " 1 ")
    box(first.shapes, "SECRET true", "\ttrue\r\n")
    group = first.shapes.add_group_shape()
    flag(group, " true ")
    box(group.shapes, "SECRET child of a hidden group")
    notes = first.notes_slide.notes_placeholder
    notes.text_frame.text = "SECRET notes"
    flag(notes, " 1 ")

    second = prs.slides.add_slide(prs.slide_layouts[6])
    box(second.shapes, "SECRET slide")
    second._element.set("show", " false ")

    third = prs.slides.add_slide(prs.slide_layouts[6])
    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("OPEN series", [1])
    chart = third.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(2), Inches(2), data
    ).chart
    chart.plots[0].has_data_labels = True
    labels = chart.plots[0].data_labels
    labels.number_format = "0%"
    labels._element.find(qn("c:numFmt")).set("sourceLinked", " 0 ")
    third._element.set("show", "\n1 ")
    prs.save(out)


if __name__ == "__main__":
    main(sys.argv[1])
