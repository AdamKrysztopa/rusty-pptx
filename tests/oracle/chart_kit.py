"""Helpers for the chart scenarios: a deck with one chart, and the small XML readers every chart
scenario shares. Nothing here reads a chart member, so the helper adds no read to the trace."""

from __future__ import annotations

import re

EMU = 914400

CATEGORY, XY, BUBBLE = "category", "xy", "bubble"

KINDS = {
    "COLUMN_CLUSTERED": CATEGORY,
    "BAR_CLUSTERED": CATEGORY,
    "LINE": CATEGORY,
    "LINE_MARKERS": CATEGORY,
    "PIE": CATEGORY,
    "DOUGHNUT": CATEGORY,
    "AREA": CATEGORY,
    "RADAR": CATEGORY,
    "XY_SCATTER": XY,
    "BUBBLE": BUBBLE,
}


def chart(m, kind_name, cats=3, series=2):
    """A new deck, its blank slide and a chart of `kind_name` (an `XL_CHART_TYPE` member name) with
    `cats` categories (points for XY and bubble data) and `series` series: `(prs, chart)`."""
    data_mod = m.imp("chart.data")
    kind = getattr(m.imp("enum.chart").XL_CHART_TYPE, kind_name)
    shape = KINDS[kind_name]
    if shape == CATEGORY:
        data = data_mod.CategoryChartData()
        data.categories = [f"c{i}" for i in range(cats)]
        for s in range(series):
            data.add_series(f"S{s}", [1.5 * j for j in range(cats)])
    else:
        data = data_mod.XyChartData() if shape == XY else data_mod.BubbleChartData()
        for s in range(series):
            ser = data.add_series(f"S{s}")
            for j in range(cats):
                if shape == XY:
                    ser.add_data_point(j, 2 * j)
                else:
                    ser.add_data_point(j, 2 * j, j + 1)
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    frame = slide.shapes.add_chart(kind, 0, 0, 4 * EMU, 3 * EMU, data)
    return prs, frame.chart


def xml(el):
    """The element serialized without the namespace declarations."""
    return re.sub(r' xmlns(?::\w+)?="[^"]*"', "", str(el.xml))


def tree(el):
    """The element as nested names and attribute values, for an element that has no `xml`."""
    return [
        el.tag.split("}")[-1],
        [str(value) for value in el.xpath("@*")],
        [tree(child) for child in el],
    ]


def kids(el):
    """The local names of the children of `el`, in order."""
    return [child.tag.split("}")[1] for child in el]


def parse_c(m, text):
    """The element `text` holds, with `{ns}` standing for the declarations of `c`, `a` and `r`."""
    nsdecls = m.imp("oxml.ns").nsdecls
    return m.imp("oxml").parse_xml(text.replace("{ns}", nsdecls("c", "a", "r")))


def strip(el, tag):
    """Remove every child of `el` with local name `tag`; the number removed."""
    gone = [child for child in el if child.tag.split("}")[1] == tag]
    for child in gone:
        el.remove(child)
    return len(gone)


def reopen(m, prs, out, name):
    """Save `prs` as `out/<name>.pptx` and open that file again."""
    path = f"{out}/{name}.pptx"
    prs.save(path)
    return m.root.Presentation(path)


def embedded_workbooks(m, count=12):
    """Nominate the embedded workbooks python-pptx writes (`Microsoft_Excel_Sheet<n>.xlsx`): a
    saved package is then compared by the facts of each workbook, not its bytes."""
    for n in range(1, count + 1):
        m.generated_workbook(f"ppt/embeddings/Microsoft_Excel_Sheet{n}.xlsx")
