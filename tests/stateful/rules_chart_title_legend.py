# ruff: noqa: B023 - ctx.call runs each lambda before the loop advances
"""Chart title, legend and replace_data (T28c)."""

from __future__ import annotations

from tests.stateful import targets
from tests.stateful.ops import (
    BODY,
    EMU,
    INDEX,
    TRIBOOL,
    VALUE,
    Rules,
    choice,
)

RULES = Rules("chart_title_legend")

LEGEND_POSITIONS = ("BOTTOM", "CORNER", "CUSTOM", "LEFT", "RIGHT", "TOP", None, 3)
LEGEND_PROPERTIES = ("position", "include_in_layout", "horz_offset")
NUMBERS = (None, 0, 1, -2.5, 1e308, 10**30, True, "x")


@RULES.op(slide=INDEX, chart=INDEX, shown=TRIBOOL, text=BODY)
def chart_title(ctx, slide, chart, shown, text):
    """Edits the title and reads what the edit left; `chart_title_remove` is a step of its own,
    so the deck saved after this one still carries the text."""
    found = targets.chart(ctx, slide, chart)
    ctx.call("has_title", lambda: found.has_title)
    ctx.call("set has_title", lambda: setattr(found, "has_title", shown))
    title = ctx.get("chart_title", lambda: found.chart_title)
    ctx.call("has_text_frame", lambda: title.has_text_frame)
    ctx.call("set text", lambda: setattr(title.text_frame, "text", text))
    ctx.call("get text", lambda: title.text_frame.text)
    ctx.call("fill", lambda: title.format.fill.solid())
    ctx.call("fill type", lambda: title.format.fill.type)
    ctx.call("get", lambda: (found.has_title, title.has_text_frame))


@RULES.op(slide=INDEX, chart=INDEX, unset=TRIBOOL, remove=TRIBOOL)
def chart_title_remove(ctx, slide, chart, unset, remove):
    found = targets.chart(ctx, slide, chart)
    title = ctx.get("chart_title", lambda: found.chart_title)
    ctx.call("set has_text_frame", lambda: setattr(title, "has_text_frame", unset))
    ctx.call("get has_text_frame", lambda: title.has_text_frame)
    ctx.call("remove title", lambda: setattr(found, "has_title", remove))
    ctx.call("again", lambda: found.chart_title.has_text_frame)


@RULES.op(
    slide=INDEX,
    chart=INDEX,
    shown=TRIBOOL,
    position=choice(*LEGEND_POSITIONS),
    layout=TRIBOOL,
    offset=choice(*NUMBERS),
    bold=TRIBOOL,
    size=EMU,
)
def legend(ctx, slide, chart, shown, position, layout, offset, bold, size):
    found = targets.chart(ctx, slide, chart)
    ctx.call("set has_legend", lambda: setattr(found, "has_legend", shown))
    ctx.call("get has_legend", lambda: found.has_legend)
    item = ctx.get("legend", lambda: found.legend)
    member = position
    if isinstance(position, str):
        member = getattr(ctx.imp("enum.chart").XL_LEGEND_POSITION, position)
    for name, value in zip(LEGEND_PROPERTIES, (member, layout, offset)):
        ctx.call(f"set {name}", lambda: setattr(item, name, value))
        ctx.call(f"get {name}", lambda: getattr(item, name))
    ctx.call("set font bold", lambda: setattr(item.font, "bold", bold))
    ctx.call("get font bold", lambda: item.font.bold)
    ctx.call(
        "set font size", lambda: setattr(item.font, "size", targets.length(ctx, size))
    )
    ctx.call("get font size", lambda: item.font.size)


@RULES.op(slide=INDEX, chart=INDEX)
def legend_remove(ctx, slide, chart):
    found = targets.chart(ctx, slide, chart)
    ctx.call("set has_legend", lambda: setattr(found, "has_legend", True))
    ctx.call("legend", lambda: found.legend.position)
    ctx.call("remove", lambda: setattr(found, "has_legend", False))
    ctx.call("again", lambda: found.legend)


@RULES.op(
    slide=INDEX,
    chart=INDEX,
    categories=choice(2, 0, 3, 1),
    series=choice(1, 0, 2, 3),
    value=VALUE,
    name=BODY,
    once=choice(True, False),
)
def replace_data(ctx, slide, chart, categories, series, value, name, once):
    found = targets.chart(ctx, slide, chart)
    data = ctx.get("data", ctx.imp("chart.data").CategoryChartData)
    labels = [f"{name}{i}" for i in range(categories)]
    given = (c for c in labels) if once else labels
    ctx.get("categories", lambda: setattr(data, "categories", given))
    for index in range(series):
        values = [value if i == index else i for i in range(categories)]
        ctx.get(f"series{index}", lambda: data.add_series(f"{name} {index}", values))
    ctx.call("replace_data", lambda: found.replace_data(data))
    ctx.call("series", lambda: [(s.name, list(s.values)) for s in found.series])
    ctx.call("plots", lambda: [list(p.categories) for p in found.plots])
    ctx.call("type", lambda: found.chart_type)
    ctx.call("plot series", lambda: [len(p.series) for p in found.plots])
