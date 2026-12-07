# ruff: noqa: B023 - ctx.call runs each lambda before the loop advances
"""Tables: creation, cells, merges, rows and columns."""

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
    counts,
)

RULES = Rules("tables")

FLAGS = (
    "first_row",
    "first_col",
    "last_row",
    "last_col",
    "horz_banding",
    "vert_banding",
)
MARGINS = ("margin_left", "margin_right", "margin_top", "margin_bottom")
CELL = choice(0, 1, 2, -1, -2, 3, 4)
FAR_CELL = choice(1, 0, -1, 2, -2, 3, 4)
FAR_CELL = choice(1, 0, -1, 2, -2, 3, 4)


@RULES.op(slide=INDEX, rows=counts(-1, 5), cols=counts(-1, 5), x=EMU, cx=EMU, cy=EMU)
def add_table(ctx, slide, rows, cols, x, cx, cy):
    found = targets.slide(ctx, slide)
    box = tuple(targets.length(ctx, v) for v in (x, x, cx, cy))
    ctx.call("add_table", lambda: found.shapes.add_table(rows, cols, *box).shape_id)


@RULES.op(slide=INDEX, table=INDEX, row=CELL, col=CELL, value=BODY)
def cell_text(ctx, slide, table, row, col, value):
    found = targets.table(ctx, slide, table)
    cell = ctx.get("cell", lambda: found.cell(row, col))
    ctx.call("set", lambda: setattr(cell, "text", value))
    ctx.call("get", lambda: cell.text)
    ctx.m.relate(f"{ctx.step}:cell twice", cell, found.cell(row, col))


@RULES.op(
    slide=INDEX,
    table=INDEX,
    row=CELL,
    col=CELL,
    other_row=FAR_CELL,
    other_col=FAR_CELL,
)
def merge(ctx, slide, table, row, col, other_row, other_col):
    found = targets.table(ctx, slide, table)
    cell = ctx.get("cell", lambda: found.cell(row, col))
    other = ctx.get("other", lambda: found.cell(other_row, other_col))
    ctx.call("merge", lambda: cell.merge(other))
    _spans(ctx, cell)


@RULES.op(slide=INDEX, table=INDEX, row=CELL, col=CELL, origin=choice(True, False))
def split(ctx, slide, table, row, col, origin):
    found = targets.table(ctx, slide, table)
    merged = []
    if origin:
        merged = ctx.get(
            "origins", lambda: [c for c in found.iter_cells() if c.is_merge_origin]
        )
    cell = merged[0] if merged else ctx.get("cell", lambda: found.cell(row, col))
    ctx.call("split", cell.split)
    _spans(ctx, cell)


def _spans(ctx, cell):
    ctx.call(
        "spans",
        lambda: (
            cell.is_merge_origin,
            cell.is_spanned,
            cell.span_height,
            cell.span_width,
            cell.text,
        ),
    )


@RULES.op(
    slide=INDEX,
    table=INDEX,
    row=CELL,
    col=CELL,
    name=choice(*MARGINS),
    value=EMU,
    anchor=choice("TOP", "MIDDLE", "BOTTOM", "MIXED", None, 3),
)
def cell_layout(ctx, slide, table, row, col, name, value, anchor):
    found = targets.table(ctx, slide, table)
    cell = ctx.get("cell", lambda: found.cell(row, col))
    member = anchor
    if isinstance(anchor, str):
        member = getattr(ctx.imp("enum.text").MSO_VERTICAL_ANCHOR, anchor)
    for attribute, given in (
        (name, targets.length(ctx, value)),
        ("vertical_anchor", member),
    ):
        ctx.call(f"set {attribute}", lambda: setattr(cell, attribute, given))
        ctx.call(f"get {attribute}", lambda: getattr(cell, attribute))


@RULES.op(slide=INDEX, table=INDEX, name=choice(*FLAGS), value=TRIBOOL)
def table_flag(ctx, slide, table, name, value):
    found = targets.table(ctx, slide, table)
    ctx.call("set", lambda: setattr(found, name, value))
    ctx.call("get", lambda: getattr(found, name))


@RULES.op(
    slide=INDEX,
    table=INDEX,
    axis=choice(("rows", "height"), ("columns", "width")),
    at=VALUE,
    value=EMU,
)
def row_column_size(ctx, slide, table, axis, at, value):
    collection, name = axis
    found = targets.table(ctx, slide, table)
    items = ctx.get(collection, lambda: getattr(found, collection))
    ctx.call("len", lambda: len(items))
    item = ctx.get("item", lambda: items[at])
    ctx.call("set", lambda: setattr(item, name, targets.length(ctx, value)))
    ctx.call("get", lambda: getattr(item, name))


@RULES.op(reads="pure", slide=INDEX, table=INDEX)
def table_walk(ctx, slide, table):
    found = targets.table(ctx, slide, table)
    ctx.call(
        "cells",
        lambda: [(c.text, c.is_merge_origin, c.is_spanned) for c in found.iter_cells()],
    )
    ctx.call("rows", lambda: [(r.height, len(r.cells)) for r in found.rows])
    ctx.call("columns", lambda: [c.width for c in found.columns])
    ctx.call("flags", lambda: [getattr(found, name) for name in FLAGS])
