"""Fill, line and colour formats of shapes, text, cells and slide backgrounds."""

from __future__ import annotations

from tests.stateful import targets
from tests.stateful.ops import EMU, INDEX, VALUE, Rules, choice

RULES = Rules("dml")

OWNERS = ("shape", "font", "cell", "background", "line")
FILLS = ("solid", "background", "gradient", "patterned")
PATTERNS = ("CROSS", "DARK_HORIZONTAL", "PERCENT_5", "MIXED", None, 3)
THEMES = ("ACCENT_1", "DARK_1", "HYPERLINK", "NOT_THEME_COLOR", "MIXED", None, 5)
DASHES = ("SOLID", "DASH", "ROUND_DOT", "DASH_STYLE_MIXED", None, 2)
RGB = (None, "FF0000", "000000", "123abc")


def _fill(ctx, owner, slide, k):
    if owner == "background":
        found = targets.slide(ctx, slide)
        return ctx.get("fill", lambda: found.background.fill)
    if owner == "font":
        run = targets.run(ctx, slide, k, 0, 0)
        return ctx.get("fill", lambda: run.font.fill)
    if owner == "cell":
        table = targets.table(ctx, slide, k)
        return ctx.get("fill", lambda: table.cell(0, 0).fill)
    found = targets.shape(
        ctx, slide, k, "Shape", "SlidePlaceholder", "Connector", "Picture"
    )
    if owner == "line":
        return ctx.get("fill", lambda: found.line.fill)
    return ctx.get("fill", lambda: found.fill)


def _color(ctx, color, rgb, theme, brightness):
    member = theme
    if isinstance(theme, str):
        member = getattr(ctx.imp("enum.dml").MSO_THEME_COLOR, theme)
    given = rgb
    if isinstance(rgb, str):
        given = ctx.imp("dml.color").RGBColor.from_string(rgb)
    ctx.call("type", lambda: color.type)
    ctx.call("set rgb", lambda: setattr(color, "rgb", given))
    ctx.call("get rgb", lambda: color.rgb)
    ctx.call("set theme", lambda: setattr(color, "theme_color", member))
    ctx.call("get theme", lambda: color.theme_color)
    ctx.call("set brightness", lambda: setattr(color, "brightness", brightness))
    ctx.call("get brightness", lambda: color.brightness)


BRIGHTNESS = choice(0, 0.5, -0.25, 1, -1, 1.5, 0.00001, "x")


@RULES.op(owner=choice(*OWNERS), slide=INDEX, shape=INDEX, kind=choice(*FILLS))
def set_fill(ctx, owner, slide, shape, kind):
    fill = _fill(ctx, owner, slide, shape)
    ctx.call(kind, getattr(fill, kind))
    ctx.call("type", lambda: fill.type)


@RULES.op(
    owner=choice(*OWNERS),
    slide=INDEX,
    shape=INDEX,
    which=choice("fore_color", "back_color"),
    rgb=choice(*RGB),
    theme=choice(*THEMES),
    brightness=BRIGHTNESS,
    solid_first=choice(True, False),
)
def fill_color(ctx, owner, slide, shape, which, rgb, theme, brightness, solid_first):
    fill = _fill(ctx, owner, slide, shape)
    if solid_first:
        ctx.call("solid", fill.solid if which == "fore_color" else fill.patterned)
    color = ctx.get(which, lambda: getattr(fill, which))
    _color(ctx, color, rgb, theme, brightness)


@RULES.op(
    owner=choice(*OWNERS),
    slide=INDEX,
    shape=INDEX,
    angle=choice(0, 90, 45.5, -720, 1e9, "x"),
    stop=VALUE,
    position=choice(0, 0.5, 1, -0.1, 2, "x"),
    rgb=choice(*RGB),
)
def gradient(ctx, owner, slide, shape, angle, stop, position, rgb):
    fill = _fill(ctx, owner, slide, shape)
    ctx.call("gradient", fill.gradient)
    ctx.call("set angle", lambda: setattr(fill, "gradient_angle", angle))
    ctx.call("angle", lambda: fill.gradient_angle)
    ok, stops = ctx.call("stops", lambda: fill.gradient_stops)
    if not ok:
        return
    ctx.call("len", lambda: len(stops))
    ok, chosen = ctx.call("stop", lambda: stops[stop])
    if ok:
        ctx.call("set position", lambda: setattr(chosen, "position", position))
        ctx.call("position", lambda: chosen.position)
        color = ctx.get("color", lambda: chosen.color)
        _color(ctx, color, rgb, "ACCENT_1", 0)


@RULES.op(
    reads="mutates",
    owner=choice(*OWNERS),
    slide=INDEX,
    shape=INDEX,
    prepare=choice("gradient", "patterned", None),
)
def fill_reads(ctx, owner, slide, shape, prepare):
    fill = _fill(ctx, owner, slide, shape)
    if prepare:
        ctx.call("prepare", getattr(fill, prepare))
    ctx.call("type", lambda: fill.type)
    ctx.call("fore", lambda: fill.fore_color)
    ctx.call("back", lambda: fill.back_color)
    ctx.call("pattern", lambda: fill.pattern)
    ctx.call("angle", lambda: fill.gradient_angle)
    ctx.call("stops", lambda: [s.position for s in fill.gradient_stops])


@RULES.op(owner=choice(*OWNERS), slide=INDEX, shape=INDEX, pattern=choice(*PATTERNS))
def pattern(ctx, owner, slide, shape, pattern):
    fill = _fill(ctx, owner, slide, shape)
    member = pattern
    if isinstance(pattern, str):
        member = getattr(ctx.imp("enum.dml").MSO_PATTERN_TYPE, pattern)
    ctx.call("patterned", fill.patterned)
    ctx.call("set", lambda: setattr(fill, "pattern", member))
    ctx.call("get", lambda: fill.pattern)


@RULES.op(slide=INDEX, shape=INDEX, width=EMU, dash=choice(*DASHES))
def line(ctx, slide, shape, width, dash):
    found = targets.shape(
        ctx, slide, shape, "Shape", "SlidePlaceholder", "Connector", "Picture"
    )
    fmt = ctx.get("line", lambda: found.line)
    member = dash
    if isinstance(dash, str):
        member = getattr(ctx.imp("enum.dml").MSO_LINE_DASH_STYLE, dash)
    ctx.call("set width", lambda: setattr(fmt, "width", targets.length(ctx, width)))
    ctx.call("width", lambda: fmt.width)
    ctx.call("set dash", lambda: setattr(fmt, "dash_style", member))
    ctx.call("dash", lambda: fmt.dash_style)


@RULES.op(
    slide=INDEX,
    shape=INDEX,
    rgb=choice(*RGB),
    theme=choice(*THEMES),
    brightness=BRIGHTNESS,
)
def line_color(ctx, slide, shape, rgb, theme, brightness):
    found = targets.shape(ctx, slide, shape, "Shape", "Connector", "Picture")
    color = ctx.get("color", lambda: found.line.color)
    _color(ctx, color, rgb, theme, brightness)


@RULES.op(
    slide=INDEX,
    frame=INDEX,
    rgb=choice(*RGB),
    theme=choice(*THEMES),
    brightness=BRIGHTNESS,
)
def font_color(ctx, slide, frame, rgb, theme, brightness):
    run = targets.run(ctx, slide, frame, 0, 0)
    color = ctx.get("color", lambda: run.font.color)
    _color(ctx, color, rgb, theme, brightness)
