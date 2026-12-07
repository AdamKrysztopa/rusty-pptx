"""python-pptx documentation, Working with charts: the first complete example."""

from __future__ import annotations

import importlib


def main(pptx, out_dir, fixtures):
    Presentation = pptx.Presentation
    CategoryChartData = importlib.import_module(
        pptx.__name__ + ".chart.data"
    ).CategoryChartData
    XL_CHART_TYPE = importlib.import_module(pptx.__name__ + ".enum.chart").XL_CHART_TYPE
    Inches = importlib.import_module(pptx.__name__ + ".util").Inches

    # create presentation with 1 slide ------
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])

    # define chart data ---------------------
    chart_data = CategoryChartData()
    chart_data.categories = ["East", "West", "Midwest"]
    chart_data.add_series("Series 1", (19.2, 21.4, 16.7))

    # add chart to slide --------------------
    x, y, cx, cy = Inches(2), Inches(2), Inches(6), Inches(4.5)
    slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, x, y, cx, cy, chart_data)

    path = out_dir / "charts_column.pptx"
    prs.save(str(path))
    return [path]
