"""Builds the decks of the shared-chart tests (run in `.venv-oracle`):

    python tests/fast/make_shared_title_deck.py OUT_DIR

Each has 41 chart frames that name one chart part: all on one slide (`slide.pptx`) or one per
slide (`slides.pptx`). `*_plain.pptx` is the same deck without the 512 KiB title, and
`*_labels.pptx` has instead a data-label format of that length.
"""

from __future__ import annotations

import copy
import pathlib
import sys

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.util import Inches

FRAMES = 41


def build(
    out: pathlib.Path, spread: bool, title: bool = False, label: bool = False
) -> None:
    prs = Presentation()
    first = prs.slides.add_slide(prs.slide_layouts[6])
    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("s", (1,))
    frame = first.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(4), Inches(3), data
    )
    if title:
        frame.chart.chart_title.text_frame.text = "T" * (512 << 10)
    if label:
        plot = frame.chart.plots[0]
        plot.has_data_labels = True
        plot.data_labels.number_format = "0" * (512 << 10)
    part = frame.chart_part
    for number in range(1, FRAMES):
        slide = prs.slides.add_slide(prs.slide_layouts[6]) if spread else first
        again = copy.deepcopy(frame._element)
        again.xpath("./p:nvGraphicFramePr/p:cNvPr")[0].set("id", str(100 + number))
        if spread:
            reference = again.xpath("./a:graphic/a:graphicData/c:chart")[0]
            reference.set(qn("r:id"), slide.part.relate_to(part, RT.CHART))
        slide.shapes._spTree.append(again)
    prs.save(out)


if __name__ == "__main__":
    target = pathlib.Path(sys.argv[1])
    for stem, spread in (("slide", False), ("slides", True)):
        build(target / f"{stem}.pptx", spread, title=True)
        build(target / f"{stem}_plain.pptx", spread)
        build(target / f"{stem}_labels.pptx", spread, label=True)
