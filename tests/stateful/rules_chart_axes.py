# ruff: noqa: B023 - ctx.call runs each lambda before the loop advances
"""Chart axes: scale, units, crossing, tick marks, gridlines, titles, tick labels (T28a)."""

from __future__ import annotations

import datetime

from tests.stateful import targets
from tests.stateful.ops import (
    BODY,
    INDEX,
    TRIBOOL,
    Rules,
    choice,
    counts,
)

RULES = Rules("chart_axes")

WHICH = choice("category_axis", "value_axis")
ANY_AXIS_NUMBERS = ("maximum_scale", "minimum_scale")
VALUE_AXIS_NUMBERS = ("major_unit", "minor_unit", "crosses_at")
AXIS_FLAGS = (
    "visible",
    "reverse_order",
    "has_major_gridlines",
    "has_minor_gridlines",
    "has_title",
)
AXIS_MARKS = ("major_tick_mark", "minor_tick_mark", "tick_label_position")
TICK_LABEL_PROPERTIES = ("number_format", "number_format_is_linked", "offset")
NUMBERS = (None, 0, 1, -2.5, 1e308, 10**30, True, "x", float("nan"))
TICKS = ("CROSS", "INSIDE", "NONE", "OUTSIDE", None, 3)
POSITIONS = ("HIGH", "LOW", "NEXT_TO_AXIS", "NONE", None, 3)
CROSSES = ("AUTOMATIC", "CUSTOM", "MAXIMUM", "MINIMUM", None, 3)


def _member(ctx, name, value):
    if isinstance(value, str):
        return getattr(getattr(ctx.imp("enum.chart"), name), value)
    return value


def _axis(ctx, slide, chart, which):
    found = targets.chart(ctx, slide, chart)
    return ctx.get(which, lambda: getattr(found, which))


@RULES.op(
    slide=INDEX,
    categories=counts(0, 4),
    series=counts(0, 3),
    day=choice(1, 15, 28),
    once=choice(True, False),
)
def add_date_chart(ctx, slide, categories, series, day, once):
    found = targets.slide(ctx, slide)
    data = ctx.get("data", ctx.imp("chart.data").CategoryChartData)
    dates = [datetime.date(2024, 1 + i, day) for i in range(categories)]
    given = (d for d in dates) if once else dates
    ctx.get("categories", lambda: setattr(data, "categories", given))
    for index in range(series):
        ctx.get(
            f"series{index}",
            lambda: data.add_series(
                f"s{index}", [i + index for i in range(categories)]
            ),
        )
    member = ctx.imp("enum.chart").XL_CHART_TYPE.LINE
    ctx.call(
        "add_chart",
        lambda: found.shapes.add_chart(member, 0, 0, 99, 99, data).shape_id,
    )


@RULES.op(slide=INDEX, chart=INDEX, which=WHICH)
def axis_reads(ctx, slide, chart, which):
    axis = _axis(ctx, slide, chart, which)
    for name in (
        *AXIS_FLAGS,
        *AXIS_MARKS,
        *ANY_AXIS_NUMBERS,
        *VALUE_AXIS_NUMBERS,
        "category_type",
        "crosses",
    ):
        ctx.call(name, lambda: getattr(axis, name))


@RULES.op(slide=INDEX, chart=INDEX, which=WHICH, value=choice(*NUMBERS))
def axis_number(ctx, slide, chart, which, value):
    """The value goes to every numeric property: the scale ends on the drawn axis, the ones only
    a value axis has on the value axis, where assigning them is a property and not a new
    instance attribute. Each is read back, and again through a fresh proxy."""
    found = targets.chart(ctx, slide, chart)
    for names, kind in ((ANY_AXIS_NUMBERS, which), (VALUE_AXIS_NUMBERS, "value_axis")):
        axis = ctx.get(kind, lambda: getattr(found, kind))
        for name in names:
            ctx.call(f"set {name}", lambda: setattr(axis, name, value))
            ctx.call(f"get {name}", lambda: getattr(axis, name))
            fresh = ctx.get(f"fresh {kind}", lambda: getattr(found, kind))
            ctx.call(f"fresh {name}", lambda: getattr(fresh, name))


@RULES.op(slide=INDEX, chart=INDEX, value=choice(*CROSSES), at=choice(*NUMBERS))
def axis_crosses(ctx, slide, chart, value, at):
    axis = _axis(ctx, slide, chart, "value_axis")
    member = _member(ctx, "XL_AXIS_CROSSES", value)
    ctx.call("set crosses", lambda: setattr(axis, "crosses", member))
    ctx.call("get crosses", lambda: axis.crosses)
    ctx.call("set crosses_at", lambda: setattr(axis, "crosses_at", at))
    ctx.call("get crosses_at", lambda: (axis.crosses, axis.crosses_at))


@RULES.op(
    slide=INDEX,
    chart=INDEX,
    which=WHICH,
    name=choice(*AXIS_FLAGS),
    value=TRIBOOL,
)
def axis_flag(ctx, slide, chart, which, name, value):
    axis = _axis(ctx, slide, chart, which)
    ctx.call(f"set {name}", lambda: setattr(axis, name, value))
    ctx.call(f"get {name}", lambda: getattr(axis, name))


@RULES.op(
    slide=INDEX,
    chart=INDEX,
    which=WHICH,
    major=choice(*TICKS),
    minor=choice(*TICKS),
    position=choice(*POSITIONS),
)
def axis_marks(ctx, slide, chart, which, major, minor, position):
    axis = _axis(ctx, slide, chart, which)
    for attribute, enum, value in zip(
        AXIS_MARKS,
        ("XL_TICK_MARK", "XL_TICK_MARK", "XL_TICK_LABEL_POSITION"),
        (major, minor, position),
    ):
        member = _member(ctx, enum, value)
        ctx.call(f"set {attribute}", lambda: setattr(axis, attribute, member))
        ctx.call(f"get {attribute}", lambda: getattr(axis, attribute))


@RULES.op(
    slide=INDEX,
    chart=INDEX,
    which=WHICH,
    text=BODY,
    width=choice(0, 12700, -1, None),
)
def axis_title(ctx, slide, chart, which, text, width):
    """Edits the title and reads what the edit left; `axis_title_remove` is a step of its own,
    so the deck saved after this one still carries the text."""
    axis = _axis(ctx, slide, chart, which)
    ctx.call("has_title", lambda: setattr(axis, "has_title", True))
    title = ctx.get("axis_title", lambda: axis.axis_title)
    ctx.call("has_text_frame", lambda: title.has_text_frame)
    ctx.call("set text", lambda: setattr(title.text_frame, "text", text))
    ctx.call("get text", lambda: title.text_frame.text)
    ctx.call("fill", lambda: title.format.fill.solid())
    ctx.call("fill type", lambda: title.format.fill.type)
    ctx.call("set width", lambda: setattr(title.format.line, "width", width))
    ctx.call("get width", lambda: title.format.line.width)
    ctx.call("get", lambda: (axis.has_title, title.has_text_frame))


@RULES.op(slide=INDEX, chart=INDEX, which=WHICH, shown=TRIBOOL, remove=TRIBOOL)
def axis_title_remove(ctx, slide, chart, which, shown, remove):
    axis = _axis(ctx, slide, chart, which)
    title = ctx.get("axis_title", lambda: axis.axis_title)
    ctx.call("set has_text_frame", lambda: setattr(title, "has_text_frame", shown))
    ctx.call("get has_text_frame", lambda: title.has_text_frame)
    ctx.call("remove title", lambda: setattr(axis, "has_title", remove))
    ctx.call("again", lambda: axis.axis_title.has_text_frame)


@RULES.op(
    slide=INDEX,
    chart=INDEX,
    which=WHICH,
    number_format=choice("General", "0.0%", "", None, 3),
    linked=TRIBOOL,
    offset=choice(0, 100, 1000, -1, 1001, 1.5, None, "x"),
    bold=TRIBOOL,
)
def tick_labels(ctx, slide, chart, which, number_format, linked, offset, bold):
    axis = _axis(ctx, slide, chart, which)
    labels = ctx.get("tick_labels", lambda: axis.tick_labels)
    for name, value in zip(TICK_LABEL_PROPERTIES, (number_format, linked, offset)):
        ctx.call(f"set {name}", lambda: setattr(labels, name, value))
        ctx.call(f"get {name}", lambda: getattr(labels, name))
    ctx.call("set bold", lambda: setattr(labels.font, "bold", bold))
    ctx.call("get bold", lambda: labels.font.bold)


@RULES.op(slide=INDEX, chart=INDEX, which=WHICH, width=choice(0, 12700, -1, None))
def gridlines(ctx, slide, chart, which, width):
    axis = _axis(ctx, slide, chart, which)
    ctx.call("major", lambda: setattr(axis, "has_major_gridlines", True))
    lines = ctx.get("major_gridlines", lambda: axis.major_gridlines)
    ctx.call("fill", lambda: lines.format.fill.solid())
    ctx.call("width", lambda: setattr(lines.format.line, "width", width))
    ctx.call("get", lambda: lines.format.line.width)
    ctx.call("axis format", lambda: axis.format.line.width)
