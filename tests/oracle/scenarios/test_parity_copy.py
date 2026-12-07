"""`copy.copy` of the proxy objects."""

import copy

from tests.oracle.harness import scenario


def proxies(m):
    chart_data = m.imp("chart.data").CategoryChartData()
    chart_data.categories = ["a", "b"]
    chart_data.add_series("s", (1, 2))
    kind = m.imp("enum.chart").XL_CHART_TYPE.LINE_MARKERS
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    shapes = slide.shapes
    connector = shapes.add_connector(1, 0, 0, 10, 10)
    box = shapes.add_textbox(0, 0, 100, 100)
    box.text_frame.text = "a"
    auto = shapes.add_shape(1, 0, 0, 10, 10)
    auto.fill.gradient()
    group = shapes.add_group_shape([shapes.add_shape(1, 0, 0, 5, 5)])
    table = shapes.add_table(2, 2, 0, 0, 100, 100)
    frame = shapes.add_chart(kind, 0, 0, 100, 100, chart_data)
    chart = frame.chart
    chart.has_legend = True
    chart.has_title = True
    plot = chart.plots[0]
    axis = chart.value_axis
    paragraph = box.text_frame.paragraphs[0]
    run = paragraph.runs[0]
    return {
        "connector": connector,
        "background": slide.background,
        "gradient stop": auto.fill.gradient_stops[0],
        "shape": auto,
        "group": group,
        "graphic frame": frame,
        "table": table.table,
        "cell": table.table.cell(0, 0),
        "cells": table.table.rows[0].cells,
        "row": table.table.rows[0],
        "rows": table.table.rows,
        "column": table.table.columns[0],
        "columns": table.table.columns,
        "presentation": prs,
        "slide": slide,
        "slides": prs.slides,
        "shapes": shapes,
        "group shapes": group.shapes,
        "placeholders": slide.placeholders,
        "placeholder": slide.placeholders[0],
        "placeholder format": slide.placeholders[0].placeholder_format,
        "layout": prs.slide_layouts[0],
        "layouts": prs.slide_layouts,
        "layout shapes": prs.slide_layouts[0].shapes,
        "layout placeholders": prs.slide_layouts[0].placeholders,
        "master": prs.slide_master,
        "masters": prs.slide_masters,
        "master shapes": prs.slide_master.shapes,
        "notes slide": slide.notes_slide,
        "notes placeholders": slide.notes_slide.placeholders,
        "text frame": box.text_frame,
        "paragraph": paragraph,
        "run": run,
        "hyperlink": run.hyperlink,
        "chart": chart,
        "chart title": chart.chart_title,
        "chart format": chart.chart_title.format,
        "category axis": chart.category_axis,
        "value axis": axis,
        "gridlines": axis.major_gridlines,
        "axis title": axis.axis_title,
        "plot": plot,
        "marker": plot.series[0].marker,
    }


STORED = ("_element", "_parent", "_part", "_p", "_r")


@scenario(owner="T30")
def scn_copy_of_a_proxy_is_shallow(m, out):
    for name, original in proxies(m).items():
        original.extra = [name]
        try:
            twin = copy.copy(original)
        except Exception as exc:  # noqa: BLE001
            m.record(name, f"{type(exc).__name__}: {exc}".replace(m.name, "pptx"))
            continue
        shared = {}
        for attr in STORED:
            try:
                shared[attr] = getattr(twin, attr) is getattr(original, attr)
            except AttributeError:
                shared[attr] = "absent"
        original_extra = original.extra
        twin.extra = "own"
        m.record(
            name,
            [
                type(twin) is type(original),
                twin is original,
                twin == original,
                original.extra is original_extra,
                twin.__dict__ is original.__dict__,
                sorted(shared.items()),
            ],
        )


@scenario(owner="T30")
def scn_copy_of_a_proxy_reads_and_writes_the_same_xml(m, out):
    all_of_them = proxies(m)
    connector = all_of_them["connector"]
    twin = copy.copy(connector)
    twin.begin_x = m.imp("util").Emu(5)
    m.record(
        "connector", [connector.begin_x, twin.begin_x, twin.part is connector.part]
    )
    background = copy.copy(all_of_them["background"])
    m.record("background", [background.fill.type, all_of_them["background"].fill.type])
    stop = all_of_them["gradient stop"]
    twin = copy.copy(stop)
    twin.position = 0.25
    m.record("stop", [stop.position, twin.position, twin.color.theme_color])
    run = all_of_them["run"]
    copy.copy(run).text = "written through the copy"
    m.record("run", run.text)
    cell = all_of_them["cell"]
    copy.copy(cell).text = "cell"
    m.record("cell", cell.text)
    m.record("slides", len(copy.copy(all_of_them["slides"])))

    class Sub(type(connector)):
        pass

    sub = Sub(connector._element, connector._parent)
    again = copy.copy(sub)
    m.record("subclass", [type(again) is Sub, again._element is sub._element])
    for name in ("chart format", "marker"):
        original = all_of_them[name]
        deep = copy.deepcopy(original)
        m.record(
            f"deep {name}",
            [type(deep) is type(original), deep._element is original._element],
        )
