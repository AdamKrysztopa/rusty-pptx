# ruff: noqa: B023 - ctx.call runs each lambda before the loop advances
"""Charts, as far as the chart tasks merged into the feature branch go: creation, plots,
series, points, data labels. A later chart task adds its own `rules_chart_<x>.py`."""

from __future__ import annotations

from tests.stateful import targets
from tests.stateful.ops import (
    BODY,
    EMU,
    INDEX,
    TRIBOOL,
    VALUE,
    Rules,
    Skip,
    choice,
    counts,
)

RULES = Rules("charts")

CATEGORY_TYPES = (
    "COLUMN_CLUSTERED",
    "BAR_STACKED_100",
    "LINE_MARKERS",
    "PIE",
    "DOUGHNUT",
    "AREA",
    "RADAR",
)
XY_TYPES = ("XY_SCATTER", "XY_SCATTER_SMOOTH")
POSITIONS = ("CENTER", "OUTSIDE_END", "INSIDE_END", "BEST_FIT", "MIXED", None, 3)
NUMBERS = (None, 0, 1, -2.5, 1e308, 10**30)


@RULES.op(
    slide=INDEX,
    kind=choice(*CATEGORY_TYPES),
    categories=counts(0, 4),
    series=counts(0, 3),
    value=choice(*NUMBERS),
    name=BODY,
    once=choice(True, False),
    x=EMU,
)
def add_category_chart(ctx, slide, kind, categories, series, value, name, once, x):
    found = targets.slide(ctx, slide)
    data = ctx.get("data", ctx.imp("chart.data").CategoryChartData)
    labels = [f"{name}{i}" for i in range(categories)]
    given = (c for c in labels) if once else labels
    ctx.get("categories", lambda: setattr(data, "categories", given))
    for index in range(series):
        values = [value if i == index else i for i in range(categories)]
        items = (v for v in values) if once else values
        ctx.get(f"series{index}", lambda: data.add_series(f"{name} {index}", items))
    member = getattr(ctx.imp("enum.chart").XL_CHART_TYPE, kind)
    left = targets.length(ctx, x)
    ctx.call(
        "add_chart",
        lambda: found.shapes.add_chart(member, left, 0, 99, 99, data).shape_id,
    )


@RULES.op(
    slide=INDEX,
    kind=choice(*XY_TYPES, "BUBBLE"),
    points=counts(0, 4),
    value=choice(*NUMBERS),
    name=BODY,
)
def add_xy_chart(ctx, slide, kind, points, value, name):
    found = targets.slide(ctx, slide)
    module = ctx.imp("chart.data")
    bubble = kind == "BUBBLE"
    data = ctx.get("data", module.BubbleChartData if bubble else module.XyChartData)
    series = ctx.get("series", lambda: data.add_series(name))
    for i in range(points):
        extra = (i + 1,) if bubble else ()
        ctx.get(f"point{i}", lambda: series.add_data_point(i, value, *extra))
    member = getattr(ctx.imp("enum.chart").XL_CHART_TYPE, kind)
    ctx.call(
        "add_chart",
        lambda: found.shapes.add_chart(member, 0, 0, 99, 99, data).shape_id,
    )


@RULES.op(reads="pure", slide=INDEX, chart=INDEX)
def chart_reads(ctx, slide, chart):
    found = targets.chart(ctx, slide, chart)
    ctx.call("type", lambda: found.chart_type)
    ctx.call("style", lambda: found.chart_style)
    ctx.call(
        "plots",
        lambda: [
            (type(p).__name__, list(p.categories), p.vary_by_categories)
            for p in found.plots
        ],
    )
    ctx.call(
        "series",
        lambda: [(s.name, s.index, list(s.values)) for s in found.series],
    )
    ctx.call("labels", lambda: [(p.has_data_labels,) for p in found.plots])


@RULES.op(slide=INDEX, chart=INDEX, value=VALUE)
def chart_style(ctx, slide, chart, value):
    found = targets.chart(ctx, slide, chart)
    ctx.call("set", lambda: setattr(found, "chart_style", value))
    ctx.call("get", lambda: found.chart_style)


@RULES.op(slide=INDEX, chart=INDEX, bold=TRIBOOL, size=EMU)
def chart_font(ctx, slide, chart, bold, size):
    found = targets.chart(ctx, slide, chart)
    font = ctx.get("font", lambda: found.font)
    ctx.call("bold", lambda: setattr(font, "bold", bold))
    ctx.call("size", lambda: setattr(font, "size", targets.length(ctx, size)))
    ctx.call("get", lambda: (font.bold, font.size))


@RULES.op(
    slide=INDEX,
    chart=INDEX,
    name=choice("vary_by_categories", "gap_width", "overlap", "bubble_scale"),
    value=choice(True, False, 0, 50, -100, 100, 501, None, 1.5, "x"),
)
def plot_property(ctx, slide, chart, name, value):
    found = targets.chart(ctx, slide, chart)
    plot = ctx.pick("plots", lambda: list(found.plots), 0)
    ctx.call("set", lambda: setattr(plot, name, value))
    ctx.call("get", lambda: getattr(plot, name))


@RULES.op(
    slide=INDEX,
    chart=INDEX,
    shown=TRIBOOL,
    position=choice(*POSITIONS),
    number_format=choice("General", "0.0%", "", None, 3),
    flag=choice(
        "show_value",
        "show_percentage",
        "show_legend_key",
        "show_category_name",
        "show_series_name",
    ),
)
def plot_data_labels(ctx, slide, chart, shown, position, number_format, flag):
    found = targets.chart(ctx, slide, chart)
    plot = ctx.pick("plots", lambda: list(found.plots), 0)
    ctx.call("has", lambda: setattr(plot, "has_data_labels", shown))
    ok, labels = ctx.call("data_labels", lambda: plot.data_labels)
    if not ok:
        return
    member = position
    if isinstance(position, str):
        member = getattr(ctx.imp("enum.chart").XL_LABEL_POSITION, position)
    for attribute, value in (
        ("position", member),
        ("number_format", number_format),
        ("number_format_is_linked", shown),
        (flag, shown),
    ):
        ctx.call(f"set {attribute}", lambda: setattr(labels, attribute, value))
        ctx.call(f"get {attribute}", lambda: getattr(labels, attribute))


@RULES.op(slide=INDEX, chart=INDEX, series=INDEX, point=VALUE, text=BODY)
def point_label(ctx, slide, chart, series, point, text):
    found = targets.chart(ctx, slide, chart)
    chosen = ctx.pick("series", lambda: list(found.series), series)
    points = ctx.get("points", lambda: chosen.points)
    ctx.call("len", lambda: len(points))
    item = ctx.get("point", lambda: points[point])
    label = ctx.get("data_label", lambda: item.data_label)
    ctx.call("has_text_frame", lambda: label.has_text_frame)
    ctx.call("set text", lambda: setattr(label.text_frame, "text", text))
    ctx.call("font", lambda: setattr(label.font, "bold", True))
    ctx.call("position", lambda: label.position)
    ctx.call("unset", lambda: setattr(label, "has_text_frame", False))


@RULES.op(
    slide=INDEX,
    chart=INDEX,
    series=INDEX,
    flag=TRIBOOL,
    style=choice("CIRCLE", "NONE", "DIAMOND", None, 3),
    size=VALUE,
)
def series_format(ctx, slide, chart, series, flag, style, size):
    found = targets.chart(ctx, slide, chart)
    chosen = ctx.pick("series", lambda: list(found.series), series)
    ctx.call("fill", lambda: chosen.format.fill.solid())
    ctx.call("line", lambda: setattr(chosen.format.line, "width", 12700))
    ctx.call("invert", lambda: setattr(chosen, "invert_if_negative", flag))
    ctx.call("smooth", lambda: setattr(chosen, "smooth", flag))
    ok, marker = ctx.call("marker", lambda: chosen.marker)
    if not ok:
        return
    member = style
    if isinstance(style, str):
        member = getattr(ctx.imp("enum.chart").XL_MARKER_STYLE, style)
    ctx.call("marker style", lambda: setattr(marker, "style", member))
    ctx.call("marker size", lambda: setattr(marker, "size", size))
    ctx.call("marker get", lambda: (marker.style, marker.size))


@RULES.op(slide=INDEX, chart=INDEX, series=VALUE)
def keep_series(ctx, slide, chart, series):
    found = targets.chart(ctx, slide, chart)
    ctx.call("series[at]", lambda: found.plots[0].series[series].name)
    if not ctx.completed:
        raise Skip
