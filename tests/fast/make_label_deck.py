"""Builds the data-label format decks (run in `.venv-oracle`):

    python tests/fast/make_label_deck.py OUT_DIR

`labels.pptx` holds a bar chart (slide 0) and an XY chart (slide 1); `faulty.pptx` a bar chart
whose labels cannot all be read; `reordered.pptx` a bar chart whose `c:order` runs against the
order of its `c:ser` elements; `area3d.pptx` a 3-D area chart, a plot whose series have no
reader, with a `c:dLbls` that holds two `c:numFmt`.
"""

from __future__ import annotations

import pathlib
import sys

from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.oxml import parse_xml
from pptx.oxml.ns import qn
from pptx.util import Inches

C = "http://schemas.openxmlformats.org/drawingml/2006/chart"


def num_fmt(code: str | None, linked: str | None = None) -> str:
    attributes = "" if code is None else f' formatCode="{code}"'
    if linked is not None:
        attributes += f' sourceLinked="{linked}"'
    return f"<c:numFmt{attributes}/>"


def label(idx: str | None, body: str) -> str:
    head = "" if idx is None else f'<c:idx val="{idx}"/>'
    return f'<c:dLbl>{head}{body}<c:showVal val="1"/></c:dLbl>'


def labels(*children: str):
    return parse_xml(
        f'<c:dLbls xmlns:c="{C}">{"".join(children)}<c:showVal val="1"/></c:dLbls>'
    )


def give(owner, element, *before: str) -> None:
    """Puts `element` where the schema wants `c:dLbls` in `owner`, in place of any: ahead of the
    first child named in `before`."""
    for old in owner.findall(qn("c:dLbls")):
        owner.remove(old)
    tags = {qn(name) for name in before}
    next(child for child in owner if child.tag in tags).addprevious(element)


def chart_of(prs, kind, data):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    frame = slide.shapes.add_chart(kind, 0, 0, Inches(6), Inches(4), data)
    return frame.chart._chartSpace


def bar(prs):
    data = CategoryChartData()
    data.categories = ["a", "b", "c"]
    data.add_series("one", (1, 2, 3), number_format="0.000")
    data.add_series("two", (4, 5, 6))
    space = chart_of(prs, XL_CHART_TYPE.COLUMN_CLUSTERED, data)
    return space.chart.plotArea.find(qn("c:barChart"))


def build(out: pathlib.Path) -> None:
    prs = Presentation()
    plot = bar(prs)
    first, second = plot.findall(qn("c:ser"))
    give(
        first,
        labels(
            label("2", num_fmt("#,##0", "1")),
            label("0", ""),
            label("1", num_fmt("", "true")),
            num_fmt("0%"),
        ),
        "c:cat",
    )
    give(second, labels(label("2", num_fmt("General", "false"))), "c:cat")
    give(plot, labels(num_fmt("0.0", "0")), "c:gapWidth", "c:overlap", "c:axId")

    data = XyChartData()
    series = data.add_series("xy")
    series.add_data_point(1, 2)
    series.add_data_point(3, 4)
    space = chart_of(prs, XL_CHART_TYPE.XY_SCATTER, data)
    plot = space.chart.plotArea.find(qn("c:scatterChart"))
    give(plot.find(qn("c:ser")), labels(num_fmt("0.00E+00", "0")), "c:xVal")
    prs.save(out / "labels.pptx")

    prs = Presentation()
    plot = bar(prs)
    first, _ = plot.findall(qn("c:ser"))
    give(
        first,
        labels(
            label(None, num_fmt("no idx")),
            label("x", num_fmt("text idx")),
            label("-1", num_fmt("negative idx")),
            label("0", num_fmt(None, "1")),
            label("1", num_fmt("kept", "maybe")),
            num_fmt(None),
        ),
        "c:cat",
    )
    prs.save(out / "faulty.pptx")

    prs = Presentation()
    plot = bar(prs)
    first, second = plot.findall(qn("c:ser"))
    first.find(qn("c:order")).set("val", "1")
    second.find(qn("c:order")).set("val", "0")
    give(first, labels(num_fmt("first in the file")), "c:cat")
    give(second, labels(num_fmt("second in the file")), "c:cat")
    give(plot, labels(num_fmt("plot")), "c:gapWidth", "c:overlap", "c:axId")
    prs.save(out / "reordered.pptx")

    prs = Presentation()
    data = CategoryChartData()
    data.categories = ["a", "b"]
    data.add_series("one", (1, 2))
    space = chart_of(prs, XL_CHART_TYPE.AREA, data)
    plot = space.chart.plotArea.find(qn("c:areaChart"))
    plot.tag = qn("c:area3DChart")
    give(
        plot.find(qn("c:ser")),
        labels(label("0", num_fmt("0.00")), num_fmt("0%")),
        "c:cat",
    )
    give(plot, labels(num_fmt("0.0%"), num_fmt("never read")), "c:axId")
    prs.save(out / "area3d.pptx")


if __name__ == "__main__":
    build(pathlib.Path(sys.argv[1]))
