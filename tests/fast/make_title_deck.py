"""Builds the chart-title deck (run in `.venv-oracle`), one chart per slide, in `FORMS` order,
or in `BROKEN` order with `broken`:

python tests/fast/make_title_deck.py OUT.pptx [broken]
"""

from __future__ import annotations

import sys

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.oxml import parse_xml
from pptx.oxml.ns import qn
from pptx.util import Inches

NS = (
    'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
)


def rich(body: str) -> str:
    return f"<c:tx><c:rich><a:bodyPr/>{body}</c:rich></c:tx>"


def run(text: str) -> str:
    return f"<a:r><a:t>{text}</a:t></a:r>"


FIELD = '<a:fld id="{1}" type="slidenum"><a:t>7</a:t></a:fld>'
STR_CACHE = (
    "<c:tx><c:strRef><c:f>Sheet1!$B$1</c:f><c:strCache>"
    '<c:ptCount val="1"/><c:pt idx="0"><c:v>Cached</c:v></c:pt>'
    "</c:strCache></c:strRef></c:tx>"
)
STR_BARE = "<c:tx><c:strRef><c:f>Sheet1!$B$1</c:f></c:strRef></c:tx>"
KEPT = rich(f"<a:p>{run('Kept')}</a:p>")

# name -> (the children of `c:title` or None for no title, `c:autoTitleDeleted` or None)
FORMS = {
    "no title": (None, None),
    "one run": (rich(f"<a:p>{run('Sales')}</a:p>"), None),
    "two paragraphs": (rich(f"<a:p>{run('One')}</a:p><a:p>{run('Two')}</a:p>"), None),
    "break": (rich(f"<a:p>{run('One')}<a:br/>{run('Two')}</a:p>"), None),
    "field": (rich(f"<a:p>{run('Page ')}{FIELD}</a:p>"), None),
    "no paragraph": (rich(""), None),
    "empty paragraph": (rich("<a:p/>"), None),
    "no tx": ("", None),
    "empty tx": ("<c:tx/>", None),
    "strRef with a cache": (STR_CACHE, None),
    "strRef without a cache": (STR_BARE, None),
    "no title, deleted=0": (None, '<c:autoTitleDeleted val="0"/>'),
    "no title, deleted=1": (None, '<c:autoTitleDeleted val="1"/>'),
    "title, deleted=1": (KEPT, '<c:autoTitleDeleted val="1"/>'),
    "title, deleted without val": (KEPT, "<c:autoTitleDeleted/>"),
}

# a run must hold a:t; a field need not
BROKEN = {
    "run without a:t": (rich(f"<a:p><a:r/>{run('Good')}</a:p>"), None),
    "field without a:t": (
        rich(f'<a:p>{run("Page ")}<a:fld id="{{1}}"/></a:p>'),
        None,
    ),
}


def build(out: str, forms: dict) -> None:
    prs = Presentation()
    for children, deleted in forms.values():
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        data = CategoryChartData()
        data.categories = ["a", "b"]
        data.add_series("S", (1, 2))
        frame = slide.shapes.add_chart(
            XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(4), Inches(3), data
        )
        chart = frame.chart._chartSpace.chart
        for tag in ("c:title", "c:autoTitleDeleted"):
            for old in chart.findall(qn(tag)):
                chart.remove(old)
        new = []
        if children is not None:
            new.append(f'<c:title {NS}>{children}<c:overlay val="0"/></c:title>')
        if deleted is not None:
            new.append(deleted.replace("/>", f" {NS}/>"))
        for at, text in enumerate(new):
            chart.insert(at, parse_xml(text))
    prs.save(out)


if __name__ == "__main__":
    build(sys.argv[1], BROKEN if sys.argv[2:] == ["broken"] else FORMS)
