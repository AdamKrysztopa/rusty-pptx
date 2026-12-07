"""Slide placeholders: lookup, inherited geometry and the insert methods."""

from __future__ import annotations

from tests.stateful import targets
from tests.stateful.ops import (
    BODY,
    EMU,
    INDEX,
    VALUE,
    Rules,
    Skip,
    choice,
    counts,
)

RULES = Rules("placeholders")

INSERTS = ("insert_picture", "insert_table", "insert_chart")


def _placeholder(ctx, slide, at):
    found = targets.slide(ctx, slide)
    return ctx.pick("placeholders", lambda: list(found.placeholders), at)


@RULES.op(slide=INDEX, at=VALUE)
def lookup(ctx, slide, at):
    found = targets.slide(ctx, slide)
    holders = ctx.get("placeholders", lambda: found.placeholders)
    ctx.call("len", lambda: len(holders))
    ctx.call("[at]", lambda: holders[at])


@RULES.op(reads="pure", slide=INDEX, at=INDEX)
def inherited(ctx, slide, at):
    holder = _placeholder(ctx, slide, at)
    ctx.call(
        "format",
        lambda: (
            holder.placeholder_format.idx,
            holder.placeholder_format.type,
            holder.is_placeholder,
        ),
    )
    ctx.call(
        "geometry",
        lambda: (holder.left, holder.top, holder.width, holder.height),
    )
    ctx.call("name", lambda: (holder.name, holder.shape_type))


@RULES.op(
    slide=INDEX,
    at=INDEX,
    name=choice("left", "top", "width", "height"),
    value=EMU,
)
def override(ctx, slide, at, name, value):
    holder = _placeholder(ctx, slide, at)
    ctx.call("set", lambda: setattr(holder, name, targets.length(ctx, value)))
    ctx.call(
        "geometry",
        lambda: (holder.left, holder.top, holder.width, holder.height),
    )


@RULES.op(slide=INDEX, at=INDEX, value=BODY)
def fill_text(ctx, slide, at, value):
    holder = _placeholder(ctx, slide, at)
    ctx.call("set", lambda: setattr(holder, "text", value))
    ctx.call("get", lambda: holder.text)


@RULES.op(
    slide=INDEX,
    at=INDEX,
    method=choice(*INSERTS),
    kind=counts(0, 9),
    rows=counts(-1, 4),
    cols=counts(-1, 4),
    keep=choice(True, False),
)
def insert(ctx, slide, at, method, kind, rows, cols, keep):
    slides = ctx.get("slides", lambda: list(ctx.prs.slides))
    able = []
    for sld in slides:
        holders = ctx.get("placeholders", lambda sld=sld: list(sld.placeholders))
        able += [(sld, h) for h in holders if _can(method, h)]
    if not able:
        raise Skip
    found, holder = able[(slide + at) % len(able)]
    if keep:
        ctx.stash.append(("shape", holder))
    ok, bound = ctx.call(method, lambda: getattr(holder, method))
    if not ok:
        return
    if method == "insert_picture":
        stream = targets.image_stream(kind)
        ctx.call("insert", lambda: bound(stream).shape_id)
    elif method == "insert_table":
        ctx.call("insert", lambda: bound(rows, cols).shape_id)
    else:
        data = ctx.get("data", ctx.imp("chart.data").CategoryChartData)
        ctx.get("categories", lambda: setattr(data, "categories", ["a", "b"]))
        ctx.get("series", lambda: data.add_series("s", [1, 2]))
        chart_type = ctx.imp("enum.chart").XL_CHART_TYPE.PIE
        ctx.call("insert", lambda: bound(chart_type, data).shape_id)
    ctx.call("again", lambda: holder.name)
    ctx.call("after", lambda: [p.name for p in found.placeholders])


def _can(method: str, holder) -> bool:
    return (
        type(holder).__name__
        == {
            "insert_picture": "PicturePlaceholder",
            "insert_table": "TablePlaceholder",
            "insert_chart": "ChartPlaceholder",
        }[method]
    )


@RULES.op(layout=choice(2, 3, 4, 7, 8), new=choice(True, False))
def placeholder_slide(ctx, layout, new):
    """A slide from a layout with several placeholders, so the other rules have targets."""
    chosen = ctx.pick("layouts", lambda: list(ctx.prs.slide_layouts), layout)
    if new:
        ctx.call("add_slide", lambda: ctx.prs.slides.add_slide(chosen))
    ctx.call(
        "layout placeholders",
        lambda: [
            (p.placeholder_format.idx, p.width, p.element.ph_type)
            for p in chosen.placeholders
        ],
    )
    ctx.call("get", lambda: chosen.placeholders.get(layout, "none"))
