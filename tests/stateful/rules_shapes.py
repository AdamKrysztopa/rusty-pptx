# ruff: noqa: B023 - ctx.call runs each lambda before the loop advances
"""Shape trees: adding, grouping, freeforms, geometry, names and adjustments."""

from __future__ import annotations

from tests.stateful import targets
from tests.stateful.ops import (
    EMU,
    FLAG,
    FLOAT,
    INDEX,
    TEXT,
    VALUE,
    Rules,
    Skip,
    choice,
    counts,
)

RULES = Rules("shapes")

AUTOSHAPES = (
    "RECTANGLE",
    "ROUNDED_RECTANGLE",
    "OVAL",
    "CHEVRON",
    "LEFT_ARROW",
    "LINE_CALLOUT_1",
    "STAR_5_POINT",
    "NO_SYMBOL",
    "FLOWCHART_PROCESS",
)
CONNECTORS = ("STRAIGHT", "ELBOW", "CURVE", "MIXED")
GEOMETRY = ("left", "top", "width", "height")


def _box(ctx, x, y, cx, cy):
    return tuple(targets.length(ctx, v) for v in (x, y, cx, cy))


@RULES.op(slide=INDEX, container=INDEX, x=EMU, y=EMU, cx=EMU, cy=EMU)
def add_textbox(ctx, slide, container, x, y, cx, cy):
    tree = targets.tree(ctx, slide, container)
    box = _box(ctx, x, y, cx, cy)
    ctx.call("add_textbox", lambda: tree.add_textbox(*box).shape_id)


@RULES.op(
    slide=INDEX,
    container=INDEX,
    kind=choice(*AUTOSHAPES),
    x=EMU,
    y=EMU,
    cx=EMU,
    cy=EMU,
)
def add_shape(ctx, slide, container, kind, x, y, cx, cy):
    tree = targets.tree(ctx, slide, container)
    member = getattr(ctx.imp("enum.shapes").MSO_SHAPE, kind)
    box = _box(ctx, x, y, cx, cy)
    ok, shape = ctx.call("add_shape", lambda: tree.add_shape(member, *box))
    if ok:
        ctx.call("auto_shape_type", lambda: shape.auto_shape_type)


@RULES.op(
    slide=INDEX,
    container=INDEX,
    kind=choice(*CONNECTORS),
    x=EMU,
    y=EMU,
    x2=EMU,
    y2=EMU,
)
def add_connector(ctx, slide, container, kind, x, y, x2, y2):
    tree = targets.tree(ctx, slide, container)
    member = getattr(ctx.imp("enum.shapes").MSO_CONNECTOR, kind)
    ends = _box(ctx, x, y, x2, y2)
    ctx.call("add_connector", lambda: tree.add_connector(member, *ends).shape_id)


@RULES.op(
    slide=INDEX,
    connector=INDEX,
    end=choice("begin", "end"),
    other=INDEX,
    site=counts(-1, 5),
)
def connect(ctx, slide, connector, end, other, site):
    line = targets.shape(ctx, slide, connector, "Connector")
    to = targets.shape(ctx, slide, other)
    ctx.call("connect", lambda: getattr(line, f"{end}_connect")(to, site))
    ctx.call("x", lambda: getattr(line, f"{end}_x"))
    ctx.call("y", lambda: getattr(line, f"{end}_y"))


@RULES.op(
    slide=INDEX,
    connector=INDEX,
    name=choice("begin_x", "begin_y", "end_x", "end_y"),
    value=EMU,
)
def move_end(ctx, slide, connector, name, value):
    line = targets.shape(ctx, slide, connector, "Connector")
    ctx.call("set", lambda: setattr(line, name, targets.length(ctx, value)))
    ctx.call("ends", lambda: (line.begin_x, line.begin_y, line.end_x, line.end_y))


@RULES.op(slide=INDEX, container=INDEX, taken=INDEX, once=FLAG)
def add_group(ctx, slide, container, taken, once):
    tree = targets.tree(ctx, slide, container)
    members = ctx.get("members", lambda: list(tree))[: taken % 3]
    given = (m for m in members) if once else members
    ctx.call("add_group_shape", lambda: tree.add_group_shape(given).shape_id)


@RULES.op(slide=INDEX, container=INDEX, depth=choice(2, 5, 12, 40))
def nest_groups(ctx, slide, container, depth):
    tree = targets.tree(ctx, slide, container)
    for level in range(depth):
        group = ctx.get(f"group{level}", tree.add_group_shape)
        tree = ctx.get(f"tree{level}", lambda: group.shapes)
    ctx.call("leaf", lambda: tree.add_textbox(914400, 914400, 914400, 914400).shape_id)
    ctx.call("extents", lambda: (group.left, group.top, group.width, group.height))


@RULES.op(
    slide=INDEX,
    container=INDEX,
    points=counts(0, 6),
    close=FLAG,
    once=FLAG,
    scale=choice(1.0, 100.0, 0.0, -1.0, 12700.5, "x"),
    x=EMU,
    y=EMU,
)
def freeform(ctx, slide, container, points, close, once, scale, x, y):
    tree = targets.tree(ctx, slide, container)
    ok, builder = ctx.call(
        "build_freeform", lambda: tree.build_freeform(x, y, scale=scale)
    )
    if not ok:
        return
    path = [(10 * i, (i * 37) % 23) for i in range(points)]
    given = (p for p in path) if once else path
    ctx.call("segments", lambda: builder.add_line_segments(given, close=close))
    ctx.call("move_to", lambda: builder.move_to(5, 7).add_line_segments([(9, 9)]))
    ctx.call("convert", lambda: builder.convert_to_shape(x, y).shape_id)


@RULES.op(slide=INDEX, shape=INDEX, name=choice(*GEOMETRY), value=EMU)
def set_geometry(ctx, slide, shape, name, value):
    found = targets.shape(ctx, slide, shape)
    ctx.call("set", lambda: setattr(found, name, targets.length(ctx, value)))
    ctx.call("get", lambda: getattr(found, name))


@RULES.op(slide=INDEX, shape=INDEX, value=FLOAT)
def rotation(ctx, slide, shape, value):
    found = targets.shape(ctx, slide, shape)
    ctx.call("set", lambda: setattr(found, "rotation", value))
    ctx.call("get", lambda: found.rotation)


@RULES.op(slide=INDEX, shape=INDEX, name=TEXT)
def rename(ctx, slide, shape, name):
    found = targets.shape(ctx, slide, shape)
    ctx.call("set", lambda: setattr(found, "name", name))
    ctx.call("get", lambda: found.name)


@RULES.op(reads="pure", slide=INDEX, shape=INDEX)
def shape_reads(ctx, slide, shape):
    found = targets.shape(ctx, slide, shape)
    for name in (
        "shape_id",
        "name",
        "shape_type",
        "left",
        "top",
        "width",
        "height",
        "rotation",
        "has_text_frame",
        "has_table",
        "has_chart",
        "is_placeholder",
        "placeholder_format",
        "auto_shape_type",
        "shadow",
        "part",
    ):
        ctx.call(name, lambda: getattr(found, name))


@RULES.op(slide=INDEX, shape=INDEX, flag=choice(True, False, None))
def shadow(ctx, slide, shape, flag):
    found = targets.shape(ctx, slide, shape)
    effect = ctx.get("shadow", lambda: found.shadow)
    ctx.call("set", lambda: setattr(effect, "inherit", flag))
    ctx.call("get", lambda: effect.inherit)


@RULES.op(slide=INDEX, shape=INDEX, at=VALUE, value=FLOAT)
def adjust(ctx, slide, shape, at, value):
    able = []
    for x in targets.shapes(ctx, targets.slide(ctx, slide)):
        if type(x).__name__ == "Shape" and ctx.get(
            "count", lambda x=x: len(x.adjustments)
        ):
            able.append(x)
    if not able:
        raise Skip
    found = able[shape % len(able)]
    handles = ctx.get("adjustments", lambda: found.adjustments)
    ctx.call("len", lambda: len(handles))
    ctx.call("all", lambda: list(handles))
    ctx.call("set", lambda: handles.__setitem__(at, value))
    ctx.call("get", lambda: handles[at])


@RULES.op(slide=INDEX, container=INDEX, at=VALUE)
def shape_lookup(ctx, slide, container, at):
    tree = targets.tree(ctx, slide, container)
    ctx.call("len", lambda: len(tree))
    ctx.call("tree[at]", lambda: tree[at])
    ok, first = ctx.call("tree[0]", lambda: tree[0])
    if ok:
        ctx.call("index", lambda: tree.index(first))
        ctx.m.relate(f"{ctx.step}:shape twice", first, tree[0])
    ctx.call("title", lambda: targets.slide(ctx, slide).shapes.title)


@RULES.op(slide=INDEX, value=choice(True, False, 0, "x"))
def turbo(ctx, slide, value):
    found = targets.slide(ctx, slide)
    shapes = ctx.get("shapes", lambda: found.shapes)
    ctx.call("set", lambda: setattr(shapes, "turbo_add_enabled", value))
    ctx.call("get", lambda: shapes.turbo_add_enabled)
    ctx.call("add", lambda: shapes.add_textbox(0, 0, 1, 1).shape_id)


@RULES.op(slide=INDEX, container=INDEX, taken=counts(0, 3))
def add_to_tree_while_iterating(ctx, slide, container, taken):
    tree = targets.tree(ctx, slide, container)
    iterator = ctx.get("iter", lambda: iter(tree))
    for n in range(taken):
        ctx.call(f"next{n}", lambda: next(iterator).shape_id)
    ctx.call("add", lambda: tree.add_textbox(0, 0, 1, 1).shape_id)
    for n in range(6):
        ok, _ = ctx.call(f"after{n}", lambda: next(iterator).shape_id)
        if not ok:
            return


@RULES.op(slide=INDEX, shape=INDEX)
def keep_shape(ctx, slide, shape):
    ctx.stash.append(("shape", targets.shape(ctx, slide, shape)))
