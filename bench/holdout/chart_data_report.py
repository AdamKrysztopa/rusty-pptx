"""Replace the data of every chart in two decks from tabular rows, retitle, save, report."""

from __future__ import annotations

import importlib

QUARTERS = ("Q1", "Q2", "Q3", "Q4", "Q5")
TABLE = (
    ("Region", "Revenue", "Cost", "Margin"),
    ("East", 120.5, 80.25, 40.25),
    ("West", 98.0, 70.5, 27.5),
    ("North", 143.75, 101.0, 42.75),
    ("South", 77.25, 60.0, 17.25),
    ("Other", 31.5, 20.5, 11.0),
)
POINTS = (
    ("Alpha", ((1.0, 2.5, 4), (2.0, 3.5, 9), (3.5, 1.25, 6))),
    ("Beta", ((0.5, 1.0, 2), (2.5, 2.0, 5), (4.0, 3.0, 8), (5.0, 0.5, 3))),
)


def main(pptx, out_dir, fixtures):
    def sub(name):
        return importlib.import_module(pptx.__name__ + "." + name)

    data_module = sub("chart.data")
    lines = []

    def category_table(width, single):
        data = data_module.CategoryChartData(number_format="0.00")
        data.categories = [row[0] for row in TABLE[1:]]
        for column in range(1, 2 if single else width):
            data.add_series(TABLE[0][column], [row[column] for row in TABLE[1:]])
        return data

    def xy_table():
        data = data_module.XyChartData(number_format="0.00")
        for name, rows in POINTS:
            series = data.add_series(name)
            for x, y, _ in rows:
                series.add_data_point(x, y)
        return data

    def bubble_table():
        data = data_module.BubbleChartData(number_format="0.00")
        for name, rows in POINTS:
            series = data.add_series(name)
            for x, y, size in rows:
                series.add_data_point(x, y, size)
        return data

    def build(chart):
        kind = chart.chart_type.name
        if "BUBBLE" in kind:
            return bubble_table()
        if "SCATTER" in kind:
            return xy_table()
        return category_table(len(TABLE[0]), "PIE" in kind or "DOUGHNUT" in kind)

    def describe(label, chart):
        lines.append(
            "%s | %s | title=%s"
            % (label, chart.chart_type.name, chart.chart_title.text_frame.text)
        )
        for plot in chart.plots:
            try:
                names = list(plot.categories)
            except Exception as error:
                names = [type(error).__name__]
            lines.append("  plot %s categories=%s" % (type(plot).__name__, names))
            try:
                for series in plot.series:
                    lines.append(
                        "    series %s values=%s" % (series.name, list(series.values))
                    )
            except Exception as error:
                lines.append("    series unreadable: %s" % type(error).__name__)

    def charts_of(prs):
        for number, slide in enumerate(prs.slides, 1):
            for shape in slide.shapes:
                if shape.has_chart:
                    yield number, shape.name, shape.chart

    outputs = []
    for stem, new_name in (
        ("cht-replace-data", "replaced_basic.pptx"),
        ("cht-chart-type", "replaced_types.pptx"),
    ):
        prs = pptx.Presentation(str(fixtures[stem]))
        lines.append("== %s" % stem)
        for number, name, chart in charts_of(prs):
            label = "slide %d %s" % (number, name)
            try:
                chart.replace_data(build(chart))
                chart.has_title = True
                chart.chart_title.text_frame.text = "Report %d: %s" % (
                    number,
                    chart.chart_type.name,
                )
            except Exception as error:
                lines.append("%s | replace failed: %s" % (label, type(error).__name__))
                continue
            describe(label, chart)
        path = out_dir / new_name
        prs.save(str(path))
        outputs.append(path)

    prs = pptx.Presentation(str(fixtures["cht-replace-data"]))
    first = next(charts_of(prs))[2]
    for rounds in range(1, 4):
        data = data_module.CategoryChartData()
        data.categories = QUARTERS[: rounds + 2]
        for series in range(rounds):
            data.add_series(
                "Series %d" % series,
                [float(n * rounds + series) for n in range(rounds + 2)],
            )
        first.replace_data(data)
        lines.append("round %d series=%d" % (rounds, len(first.plots[0].series)))
    path = out_dir / "replaced_repeatedly.pptx"
    prs.save(str(path))
    outputs.append(path)

    report = out_dir / "chart_report.txt"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    outputs.append(report)
    return outputs
