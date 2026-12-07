"""Click actions and hyperlinks of shapes."""

from __future__ import annotations

from tests.stateful import targets
from tests.stateful.ops import INDEX, Rules, choice

RULES = Rules("actions")

ADDRESSES = (
    "http://example.com/",
    "mailto:a@example.com",
    "file:///tmp/x%20y",
    "a b",
    "",
    None,
    7,
)


@RULES.op(slide=INDEX, shape=INDEX, address=choice(*ADDRESSES))
def address(ctx, slide, shape, address):
    found = targets.shape(ctx, slide, shape)
    action = ctx.get("click_action", lambda: found.click_action)
    link = ctx.get("hyperlink", lambda: action.hyperlink)
    ctx.call("set", lambda: setattr(link, "address", address))
    ctx.call("get", lambda: link.address)
    ctx.call("action", lambda: action.action)


@RULES.op(slide=INDEX, shape=INDEX, other=INDEX, clear=choice(False, False, True))
def target_slide(ctx, slide, shape, other, clear):
    found = targets.shape(ctx, slide, shape)
    action = ctx.get("click_action", lambda: found.click_action)
    to = None if clear else targets.slide(ctx, other)
    ctx.call("set", lambda: setattr(action, "target_slide", to))
    ctx.call("action", lambda: action.action)
    ctx.call("target", lambda: action.target_slide)
    ctx.call("address", lambda: action.hyperlink.address)


@RULES.op(
    slide=INDEX,
    shape=INDEX,
    verb=choice(
        "firstslide",
        "lastslide",
        "nextslide",
        "previousslide",
        "lastslideviewed",
        "endshow",
        "x",
    ),
)
def jump(ctx, slide, shape, verb):
    found = targets.shape(ctx, slide, shape)
    element = ctx.get("cNvPr", lambda: found.element.xpath(".//p:cNvPr")[0])
    make = ctx.imp("oxml.xmlchemy").OxmlElement
    link = ctx.get("hlinkClick", lambda: make("a:hlinkClick"))
    ctx.call("insert", lambda: element.insert(0, link))
    ctx.call(
        "set",
        lambda: link.set("action", f"ppaction://hlinkshowjump?jump={verb}"),
    )
    action = ctx.get("click_action", lambda: found.click_action)
    ctx.call("action", lambda: action.action)
    ctx.call("target", lambda: action.target_slide)


@RULES.op(reads="pure", slide=INDEX, shape=INDEX)
def action_reads(ctx, slide, shape):
    found = targets.shape(ctx, slide, shape)
    action = ctx.get("click_action", lambda: found.click_action)
    ctx.call("action", lambda: action.action)
    ctx.call("target", lambda: action.target_slide)
    ctx.call("address", lambda: action.hyperlink.address)
    ctx.m.relate(f"{ctx.step}:action twice", action, found.click_action)
