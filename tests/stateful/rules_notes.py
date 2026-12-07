"""Notes slides and the notes master."""

from __future__ import annotations

from tests.stateful import targets
from tests.stateful.ops import BODY, EMU, INDEX, Rules, choice

RULES = Rules("notes")


@RULES.op(slide=INDEX, value=BODY)
def notes_text(ctx, slide, value):
    found = targets.slide(ctx, slide)
    ctx.call("has before", lambda: found.has_notes_slide)
    notes = ctx.get("notes_slide", lambda: found.notes_slide)
    ctx.call("has after", lambda: found.has_notes_slide)
    ok, frame = ctx.call("frame", lambda: notes.notes_text_frame)
    if ok and frame is not None:
        ctx.call("set", lambda: setattr(frame, "text", value))
        ctx.call("get", lambda: frame.text)


@RULES.op(reads="mutates", slide=INDEX)
def notes_reads(ctx, slide):
    found = targets.slide(ctx, slide)
    notes = ctx.get("notes_slide", lambda: found.notes_slide)
    ctx.call("shapes", lambda: [s.name for s in notes.shapes])
    ctx.call(
        "placeholders",
        lambda: [p.placeholder_format.type for p in notes.placeholders],
    )
    ctx.call("placeholder", lambda: notes.notes_placeholder)
    ctx.call("part", lambda: str(notes.part.partname))
    ctx.m.relate(f"{ctx.step}:notes twice", notes, found.notes_slide)
    ctx.call("back", lambda: str(notes.part.notes_master.part.partname))


@RULES.op(
    slide=INDEX,
    shape=INDEX,
    name=choice("left", "top", "width", "height"),
    value=EMU,
)
def notes_geometry(ctx, slide, shape, name, value):
    found = targets.slide(ctx, slide)
    holder = ctx.pick("shapes", lambda: list(found.notes_slide.shapes), shape)
    ctx.call("set", lambda: setattr(holder, name, targets.length(ctx, value)))
    ctx.call("get", lambda: getattr(holder, name))


@RULES.op(slide=INDEX)
def notes_textbox(ctx, slide):
    found = targets.slide(ctx, slide)
    shapes = ctx.get("shapes", lambda: found.notes_slide.shapes)
    ok, _ = ctx.call("add", lambda: shapes.element.add_textbox(900, "n", 0, 0, 10, 10))
    if ok:
        ctx.call("text", lambda: [s.name for s in shapes])


@RULES.op()
def notes_master(ctx):
    master = ctx.get("notes_master", lambda: ctx.prs.notes_master)
    ctx.call("shapes", lambda: [s.name for s in master.shapes])
    ctx.call("placeholders", lambda: [p.name for p in master.placeholders])
