# ruff: noqa: B023 - ctx.call runs each lambda before the loop advances
"""Text frames, paragraphs, runs and fonts, in shapes, cells and notes."""

from __future__ import annotations

import pathlib

from tests.stateful import targets
from tests.stateful.ops import BODY, EMU, INDEX, TRIBOOL, VALUE, Rules, choice

RULES = Rules("text")

FONT = (
    pathlib.Path(__file__).resolve().parents[1] / "corpus" / "fonts" / "DejaVuSans.ttf"
)
MARGINS = ("margin_left", "margin_right", "margin_top", "margin_bottom")
SPACING = ("line_spacing", "space_before", "space_after")
AUTO_SIZE = ("NONE", "SHAPE_TO_FIT_TEXT", "TEXT_TO_FIT_SHAPE", "MIXED", None)
ANCHORS = ("TOP", "MIDDLE", "BOTTOM", "MIXED", None)
ALIGNMENTS = ("LEFT", "CENTER", "RIGHT", "JUSTIFY", "DISTRIBUTE", "MIXED", None)
UNDERLINES = (True, False, None, "SINGLE_LINE", "DOUBLE_LINE", "NONE", "WAVY_LINE", 7)
LANGUAGES = ("ENGLISH_US", "POLISH", "NONE", "MIXED", None)


def _member(enum, name):
    return getattr(enum, name) if isinstance(name, str) else name


@RULES.op(slide=INDEX, frame=INDEX, value=BODY, repeat=choice(1, 1, 30))
def frame_text(ctx, slide, frame, value, repeat):
    found = targets.text_frame(ctx, slide, frame)
    ctx.call("set", lambda: setattr(found, "text", value * repeat))
    ctx.call("get", lambda: found.text)


@RULES.op(slide=INDEX, shape=INDEX, value=BODY)
def shape_text(ctx, slide, shape, value):
    found = targets.shape(ctx, slide, shape, has="has_text_frame")
    ctx.call("set", lambda: setattr(found, "text", value))
    ctx.call("get", lambda: found.text)


@RULES.op(slide=INDEX, frame=INDEX, value=BODY, at=VALUE)
def add_paragraph(ctx, slide, frame, value, at):
    found = targets.text_frame(ctx, slide, frame)
    ok, para = ctx.call("add_paragraph", found.add_paragraph)
    if ok:
        ctx.call("set", lambda: setattr(para, "text", value))
        ctx.call("get", lambda: para.text)
    ctx.call("paragraphs[at]", lambda: found.paragraphs[at].text)


@RULES.op(slide=INDEX, frame=INDEX, para=INDEX, value=BODY)
def paragraph_edit(ctx, slide, frame, para, value):
    found = targets.paragraph(ctx, slide, frame, para)
    ctx.call("add_run", lambda: setattr(found.add_run(), "text", value))
    ctx.call("add_line_break", found.add_line_break)
    ctx.call("runs", lambda: [r.text for r in found.runs])
    ctx.call("text", lambda: found.text)


@RULES.op(slide=INDEX, frame=INDEX, para=INDEX, which=choice("paragraph", "frame"))
def clear_text(ctx, slide, frame, para, which):
    if which == "paragraph":
        found = targets.paragraph(ctx, slide, frame, para)
    else:
        found = targets.text_frame(ctx, slide, frame)
    ctx.call("clear", found.clear)
    ctx.call("text", lambda: found.text)


@RULES.op(slide=INDEX, frame=INDEX, para=INDEX, value=VALUE)
def paragraph_level(ctx, slide, frame, para, value):
    found = targets.paragraph(ctx, slide, frame, para)
    ctx.call("set", lambda: setattr(found, "level", value))
    ctx.call("get", lambda: found.level)


@RULES.op(slide=INDEX, frame=INDEX, para=INDEX, value=choice(*ALIGNMENTS))
def paragraph_alignment(ctx, slide, frame, para, value):
    found = targets.paragraph(ctx, slide, frame, para)
    member = _member(ctx.imp("enum.text").PP_ALIGN, value)
    ctx.call("set", lambda: setattr(found, "alignment", member))
    ctx.call("get", lambda: found.alignment)


@RULES.op(
    slide=INDEX,
    frame=INDEX,
    para=INDEX,
    name=choice(*SPACING),
    value=choice(None, 1.0, 1.5, 0, -1.0, 132.0, 200.5, "emu", "x"),
    emu=EMU,
)
def paragraph_spacing(ctx, slide, frame, para, name, value, emu):
    found = targets.paragraph(ctx, slide, frame, para)
    given = targets.length(ctx, emu) if value == "emu" else value
    ctx.call("set", lambda: setattr(found, name, given))
    ctx.call("get", lambda: getattr(found, name))


@RULES.op(
    slide=INDEX,
    frame=INDEX,
    para=INDEX,
    run=INDEX,
    name=choice("bold", "italic"),
    value=TRIBOOL,
    of=choice("run", "paragraph"),
)
def font_flag(ctx, slide, frame, para, run, name, value, of):
    if of == "run":
        owner = targets.run(ctx, slide, frame, para, run)
    else:
        owner = targets.paragraph(ctx, slide, frame, para)
    font = ctx.get("font", lambda: owner.font)
    ctx.call("set", lambda: setattr(font, name, value))
    ctx.call("get", lambda: getattr(font, name))


@RULES.op(
    slide=INDEX,
    frame=INDEX,
    para=INDEX,
    run=INDEX,
    underline=choice(*UNDERLINES),
    size=EMU,
    name=choice(None, "Arial", "", "Zażółć", 3),
    language=choice(*LANGUAGES),
)
def font_values(ctx, slide, frame, para, run, underline, size, name, language):
    owner = targets.run(ctx, slide, frame, para, run)
    font = ctx.get("font", lambda: owner.font)
    kind = underline
    if isinstance(underline, str):
        kind = getattr(ctx.imp("enum.text").MSO_UNDERLINE, underline)
    lang = _member(ctx.imp("enum.lang").MSO_LANGUAGE_ID, language)
    for attribute, value in (
        ("underline", kind),
        ("size", targets.length(ctx, size)),
        ("name", name),
        ("language_id", lang),
    ):
        ctx.call(f"set {attribute}", lambda: setattr(font, attribute, value))
        ctx.call(f"get {attribute}", lambda: getattr(font, attribute))


@RULES.op(slide=INDEX, frame=INDEX, para=INDEX, run=INDEX, value=BODY)
def run_text(ctx, slide, frame, para, run, value):
    found = targets.run(ctx, slide, frame, para, run)
    ctx.call("set", lambda: setattr(found, "text", value))
    ctx.call("get", lambda: found.text)
    ctx.m.relate(f"{ctx.step}:font twice", found.font, found.font)


@RULES.op(
    slide=INDEX,
    frame=INDEX,
    para=INDEX,
    run=INDEX,
    address=choice("http://example.com/a?b=1&c=2", "", None, "x yą", "#s", 5),
)
def run_hyperlink(ctx, slide, frame, para, run, address):
    found = targets.run(ctx, slide, frame, para, run)
    link = ctx.get("hyperlink", lambda: found.hyperlink)
    ctx.call("set", lambda: setattr(link, "address", address))
    ctx.call("get", lambda: link.address)


@RULES.op(
    slide=INDEX,
    frame=INDEX,
    name=choice(*MARGINS),
    value=EMU,
    wrap=TRIBOOL,
    auto=choice(*AUTO_SIZE),
    anchor=choice(*ANCHORS),
)
def frame_layout(ctx, slide, frame, name, value, wrap, auto, anchor):
    found = targets.text_frame(ctx, slide, frame)
    text = ctx.imp("enum.text")
    for attribute, given in (
        (name, targets.length(ctx, value)),
        ("word_wrap", wrap),
        ("auto_size", _member(text.MSO_AUTO_SIZE, auto)),
        ("vertical_anchor", _member(text.MSO_VERTICAL_ANCHOR, anchor)),
    ):
        ctx.call(f"set {attribute}", lambda: setattr(found, attribute, given))
        ctx.call(f"get {attribute}", lambda: getattr(found, attribute))


@RULES.op(
    slide=INDEX,
    shape=INDEX,
    size=choice(18, 1, 400, 0, -1),
    bold=TRIBOOL,
    italic=TRIBOOL,
)
def fit_text(ctx, slide, shape, size, bold, italic):
    found = targets.shape(ctx, slide, shape, has="has_text_frame")
    frame = ctx.get("text_frame", lambda: found.text_frame)
    ctx.call(
        "fit_text",
        lambda: frame.fit_text(
            "Arial", size, bold=bold, italic=italic, font_file=str(FONT)
        ),
    )
    ctx.call("text", lambda: frame.text)


@RULES.op(reads="mutates", slide=INDEX, frame=INDEX)
def text_reads(ctx, slide, frame):
    found = targets.text_frame(ctx, slide, frame)
    ctx.call(
        "frame",
        lambda: (found.text, found.auto_size, found.word_wrap, found.vertical_anchor),
    )
    ctx.call(
        "paragraphs",
        lambda: [
            (p.text, p.level, p.alignment, p.line_spacing, p.space_before)
            for p in found.paragraphs
        ],
    )
    ctx.call(
        "fonts",
        lambda: [
            (r.font.bold, r.font.size, r.font.name, r.font.underline)
            for p in found.paragraphs
            for r in p.runs
        ],
    )
    ctx.call("paragraph fonts", lambda: [p.font.language_id for p in found.paragraphs])
    ctx.call(
        "links", lambda: [r.hyperlink.address for p in found.paragraphs for r in p.runs]
    )
