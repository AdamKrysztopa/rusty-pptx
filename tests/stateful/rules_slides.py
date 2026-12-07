"""Presentation, slides, layouts, masters, core properties; save and reopen."""

from __future__ import annotations

import datetime as dt
import io

from tests.stateful import targets
from tests.stateful.ops import EMU, INDEX, TEXT, VALUE, Rules, Skip, choice

RULES = Rules("slides")

CORE_TEXT = (
    "author",
    "category",
    "comments",
    "content_status",
    "identifier",
    "keywords",
    "language",
    "last_modified_by",
    "subject",
    "title",
    "version",
)
CORE_TIMES = ("created", "last_printed", "modified")
TIMES = (
    "2020-01-02T03:04:05",
    "0001-01-01T00:00:00",
    "9999-12-31T23:59:59",
    "1899-12-31T00:00:00",
    None,
)


@RULES.op(layout=INDEX)
def add_slide(ctx, layout):
    chosen = ctx.pick("layouts", lambda: list(ctx.prs.slide_layouts), layout)
    ctx.call("add_slide", lambda: ctx.prs.slides.add_slide(chosen))


@RULES.op()
def reopen(ctx):
    buffer = io.BytesIO()
    ctx.get("save", lambda: ctx.prs.save(buffer))
    ctx.prs = ctx.get(
        "open", lambda: ctx.m.root.Presentation(io.BytesIO(buffer.getvalue()))
    )


@RULES.op(reads="pure")
def list_slides(ctx):
    slides = ctx.get("slides", lambda: ctx.prs.slides)
    ctx.call("len", lambda: len(slides))
    ctx.call(
        "ids",
        lambda: [
            (s.slide_id, str(s.part.partname), s.name, s.slide_layout.name)
            for s in slides
        ],
    )


@RULES.op(index=VALUE)
def slide_by_index(ctx, index):
    ctx.call("slides[i]", lambda: ctx.prs.slides[index])


@RULES.op(slide=INDEX, slide_id=VALUE)
def slide_lookup(ctx, slide, slide_id):
    found = targets.slide(ctx, slide)
    ctx.call("index", lambda: ctx.prs.slides.index(found))
    ctx.call("get(own id)", lambda: ctx.prs.slides.get(found.slide_id))
    ctx.call("get", lambda: ctx.prs.slides.get(slide_id, "missing"))


@RULES.op(slide=INDEX)
def slide_identity(ctx, slide):
    ctx.m.relate(
        f"{ctx.step}:slide twice",
        targets.slide(ctx, slide),
        targets.slide(ctx, slide),
    )
    first = targets.slide(ctx, slide)
    ctx.m.relate(f"{ctx.step}:shapes twice", first.shapes, first.shapes)
    ctx.m.relate(f"{ctx.step}:element twice", first.element, first._element)


@RULES.op(slide=INDEX, name=TEXT)
def slide_name(ctx, slide, name):
    found = targets.slide(ctx, slide)
    sld = ctx.get("cSld", lambda: found.element.xpath("p:cSld")[0])
    ctx.call("set name", lambda: sld.set("name", name))
    ctx.call("name", lambda: found.name)


@RULES.op(slide=INDEX)
def background(ctx, slide):
    found = targets.slide(ctx, slide)
    ctx.call("follow", lambda: found.follow_master_background)
    ctx.call("background", lambda: found.background.fill.type)
    ctx.call("follow after", lambda: found.follow_master_background)


@RULES.op(layout=INDEX)
def remove_layout(ctx, layout):
    layouts = ctx.get("layouts", lambda: ctx.prs.slide_layouts)
    chosen = ctx.pick("list", lambda: list(layouts), layout)
    ctx.call("used_by", lambda: chosen.used_by_slides)
    ctx.call("remove", lambda: layouts.remove(chosen))


@RULES.op(reads="pure", layout=INDEX)
def layout_reads(ctx, layout):
    chosen = ctx.pick("layouts", lambda: list(ctx.prs.slide_layouts), layout)
    ctx.call("name", lambda: chosen.name)
    ctx.call("index", lambda: ctx.prs.slide_layouts.index(chosen))
    ctx.call("by_name", lambda: ctx.prs.slide_layouts.get_by_name(chosen.name))
    ctx.call("shapes", lambda: [s.name for s in chosen.shapes])
    ctx.call(
        "placeholders",
        lambda: [p.placeholder_format.idx for p in chosen.placeholders],
    )
    ctx.call("master", lambda: [x.name for x in chosen.slide_master.shapes])
    ctx.call("masters", lambda: len(ctx.prs.slide_masters))


@RULES.op(side=choice("slide_width", "slide_height"), value=EMU)
def slide_size(ctx, side, value):
    ctx.call("set", lambda: setattr(ctx.prs, side, targets.length(ctx, value)))
    ctx.call("get", lambda: getattr(ctx.prs, side))


@RULES.op(name=choice(*CORE_TEXT), value=TEXT, repeat=choice(1, 1, 20))
def core_text(ctx, name, value, repeat):
    props = ctx.get("core_properties", lambda: ctx.prs.core_properties)
    ctx.call("set", lambda: setattr(props, name, value * repeat))
    ctx.call("get", lambda: getattr(props, name))


@RULES.op(value=VALUE)
def core_revision(ctx, value):
    props = ctx.get("core_properties", lambda: ctx.prs.core_properties)
    ctx.call("set", lambda: setattr(props, "revision", value))
    ctx.call("get", lambda: props.revision)


@RULES.op(name=choice(*CORE_TIMES), value=choice(*TIMES))
def core_time(ctx, name, value):
    props = ctx.get("core_properties", lambda: ctx.prs.core_properties)
    stamp = None if value is None else dt.datetime.fromisoformat(value)
    ctx.call("set", lambda: setattr(props, name, stamp))
    ctx.call("get", lambda: getattr(props, name))


@RULES.op(taken=choice(0, 1, 2))
def add_while_iterating(ctx, taken):
    layout = ctx.pick("layouts", lambda: list(ctx.prs.slide_layouts), 6)
    iterator = ctx.get("iter", lambda: iter(ctx.prs.slides))
    for n in range(taken):
        ctx.call(f"next{n}", lambda: next(iterator).slide_id)
    ctx.call("add", lambda: ctx.prs.slides.add_slide(layout))
    for n in range(4):
        ok, _ = ctx.call(f"after{n}", lambda: next(iterator).slide_id)
        if not ok:
            return


@RULES.op(slide=INDEX)
def keep_slide(ctx, slide):
    found = targets.slide(ctx, slide)
    ctx.stash.append(("slide", found))


@RULES.op(kept=INDEX, name=TEXT)
def use_kept(ctx, kept, name):
    """A proxy fetched earlier, possibly from a deck since reopened or a shape since removed."""
    if not ctx.stash:
        raise Skip
    kind, found = ctx.stash[kept % len(ctx.stash)]
    if kind == "slide":
        ctx.call("slide_id", lambda: found.slide_id)
        ctx.call("add_textbox", lambda: found.shapes.add_textbox(1, 2, 3, 4).shape_id)
    else:
        ctx.call("set name", lambda: setattr(found, "name", name))
        ctx.call("name", lambda: found.name)
        ctx.call("left", lambda: found.left)
        ctx.call("part", lambda: str(found.part.partname))
