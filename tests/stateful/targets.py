"""How operations choose what to act on.

Targets are filtered by class name, which reads nothing from the library beyond what listing the
shapes already read; a library predicate (`has_table`) goes through `ctx.call` like any call.
"""

from __future__ import annotations

import io

from tests.oracle import images
from tests.stateful.ops import Skip

GROUP_DEPTH = 3


def slide(ctx, index: int):
    return ctx.pick("slides", lambda: list(ctx.prs.slides), index)


def shapes(ctx, sld) -> list:
    """The slide's shapes, group members included down to GROUP_DEPTH."""
    found = ctx.get("shapes", lambda: list(sld.shapes))
    level = found
    for _ in range(GROUP_DEPTH):
        inner = []
        for shape in level:
            if type(shape).__name__ == "GroupShape":
                inner += ctx.get("group.shapes", lambda s=shape: list(s.shapes))
        found = found + inner
        level = inner
    return found


def shape(ctx, s: int, k: int, *classes: str, has: str | None = None):
    found = shapes(ctx, slide(ctx, s))
    if classes:
        found = [x for x in found if type(x).__name__ in classes]
    if has:
        found = [x for x in found if ctx.get(has, lambda x=x: getattr(x, has))]
    if not found:
        raise Skip
    return found[k % len(found)]


def tree(ctx, s: int, c: int):
    """The slide's shape tree or the shapes of one of its groups."""
    sld = slide(ctx, s)
    groups = [x for x in shapes(ctx, sld) if type(x).__name__ == "GroupShape"]
    owners = [sld, *groups]
    owner = owners[c % len(owners)]
    return ctx.get("tree", lambda: owner.shapes)


def text_frame(ctx, s: int, k: int):
    """A text frame of a shape, a table cell or the notes slide."""
    sld = slide(ctx, s)
    frames = []
    for x in shapes(ctx, sld):
        if ctx.get("has_text_frame", lambda x=x: x.has_text_frame):
            frames.append(("shape", x))
        elif type(x).__name__ in (
            "GraphicFrame",
            "PlaceholderGraphicFrame",
        ) and ctx.get("has_table", lambda x=x: x.has_table):
            frames.append(("cell", x))
    if not frames:
        raise Skip
    kind, x = frames[k % len(frames)]
    if kind == "cell":
        return ctx.get("cell.text_frame", lambda: x.table.cell(0, 0).text_frame)
    return ctx.get("text_frame", lambda: x.text_frame)


def paragraph(ctx, s: int, k: int, p: int):
    frame = text_frame(ctx, s, k)
    return ctx.pick("paragraphs", lambda: list(frame.paragraphs), p)


def run(ctx, s: int, k: int, p: int, r: int):
    para = paragraph(ctx, s, k, p)
    found = ctx.get("runs", lambda: list(para.runs))
    if not found:
        return ctx.get("add_run", para.add_run)
    return found[r % len(found)]


def table(ctx, s: int, k: int):
    frame = shape(ctx, s, k, "GraphicFrame", "PlaceholderGraphicFrame", has="has_table")
    return ctx.get("table", lambda: frame.table)


def chart(ctx, s: int, k: int):
    frame = shape(ctx, s, k, "GraphicFrame", "PlaceholderGraphicFrame", has="has_chart")
    return ctx.get("chart", lambda: frame.chart)


def image_stream(kind: int, width: int = 3, height: int = 2) -> io.BytesIO:
    builders = (
        lambda: images.png(width, height),
        lambda: images.png(width, height, phys=(3780, 7559, 1)),
        lambda: images.bmp(width, height, ppm=(2835, 2835)),
        lambda: images.gif(width, height),
        lambda: images.jpeg(width, height),
        lambda: images.tiff(width, height, dpi=(96, 96)),
        lambda: images.wmf(),
        lambda: images.png(width, height)[:20],
        lambda: b"not an image",
        lambda: b"",
    )
    return io.BytesIO(builders[kind % len(builders)]())


def length(ctx, value):
    """An `Emu` for a drawn integer; anything else is passed to the library as it is."""
    emu = ctx.imp("util").Emu
    return emu(value) if type(value) is int else value
