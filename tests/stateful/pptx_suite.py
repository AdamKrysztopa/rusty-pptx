"""The decks a program starts from, how a deck is saved after each step, and the rule modules."""

from __future__ import annotations

import importlib
import io
import os
import pathlib
import pkgutil
import zipfile

from tests.stateful.targets import image_stream

DECKS = (
    "rich",
    "default",
    "shp-groupshape.pptx",
    "shp-common-props.pptx",
    "ph-unpopulated-placeholders.pptx",
    "tbl-cell.pptx",
    "txt-text.pptx",
    "cht-charts.pptx",
    "sld-notes.pptx",
    "shp-connector-props.pptx",
)


def ops() -> dict:
    found = {}
    here = str(pathlib.Path(__file__).resolve().parent)
    for module in sorted(m.name for m in pkgutil.iter_modules([here])):
        if module.startswith("rules_"):
            rules = importlib.import_module(f"tests.stateful.{module}").RULES
            for name, op in rules.ops.items():
                if (rules.area, name) in found:
                    raise ValueError(f"operation {rules.area}.{name} is defined twice")
                found[(rules.area, name)] = op
    return found


def setup(ctx, deck: str) -> None:
    pptx = ctx.m.root
    if deck == "default":
        ctx.prs = ctx.get("open", pptx.Presentation)
    elif deck == "rich":
        ctx.prs = ctx.get("open", pptx.Presentation)
        _fill(ctx)
    else:
        path = ctx.m.fixture(deck)
        with zipfile.ZipFile(path) as z:
            ctx.state["workbooks"] = {n: z.read(n) for n in z.namelist()}
        ctx.prs = ctx.get("open", lambda: pptx.Presentation(path))


def _fill(ctx) -> None:
    """One target for every rule: placeholders, text, a picture, a table, a chart, a group."""
    emu = ctx.imp("util").Emu
    shape_types = ctx.imp("enum.shapes")
    chart_data = ctx.imp("chart.data")
    chart_types = ctx.imp("enum.chart")
    layouts = ctx.get("layouts", lambda: list(ctx.prs.slide_layouts))
    first = ctx.get("add_slide", lambda: ctx.prs.slides.add_slide(layouts[1]))
    ctx.get("add_slide", lambda: ctx.prs.slides.add_slide(layouts[8]))
    title = ctx.get("title", lambda: first.shapes.title)
    ctx.get("title.text", lambda: setattr(title, "text", "Title"))
    box = (emu(914400), emu(914400), emu(2743200), emu(914400))
    textbox = ctx.get("textbox", lambda: first.shapes.add_textbox(*box))
    ctx.get("textbox.text", lambda: setattr(textbox.text_frame, "text", "one\ntwo"))
    ctx.get(
        "autoshape",
        lambda: first.shapes.add_shape(shape_types.MSO_SHAPE.ROUNDED_RECTANGLE, *box),
    )
    ctx.get(
        "picture",
        lambda: first.shapes.add_picture(image_stream(0), emu(0), emu(0)),
    )
    ctx.get("table", lambda: first.shapes.add_table(2, 3, *box))
    data = ctx.get("chart_data", chart_data.CategoryChartData)
    ctx.get(
        "categories", lambda: setattr(data, "categories", ["East", "West", "North"])
    )
    ctx.get("series", lambda: data.add_series("S1", (1.5, 2, None)))
    ctx.get(
        "chart",
        lambda: first.shapes.add_chart(
            chart_types.XL_CHART_TYPE.COLUMN_CLUSTERED, *box, data
        ),
    )
    group = ctx.get("group", first.shapes.add_group_shape)
    ctx.get(
        "group.child",
        lambda: group.shapes.add_shape(shape_types.MSO_SHAPE.OVAL, *box),
    )


def checkpoint(ctx, step: int) -> None:
    """Save after the step; the parent compares the packages of both sides."""
    ctx.step = f"{step}"
    path = os.path.join(ctx.out, f"step{step:03}.pptx")

    buffer = io.BytesIO()

    def save():
        ctx.prs.save(buffer)
        with open(path, "wb") as f:
            f.write(buffer.getvalue())

    saved, _ = ctx.call("save", save)
    if saved:
        _nominate_workbooks(ctx, buffer)


def _nominate_workbooks(ctx, saved: io.BytesIO) -> None:
    """A workbook the library generates carries its clock, so its facts are compared instead of
    its bytes. One still as the starting deck held it, or an embedded object that is not a
    workbook, stays a byte comparison."""
    original = ctx.state.setdefault("workbooks", {})
    nominated = ctx.state.setdefault("nominated", set())
    with zipfile.ZipFile(saved) as package:
        for name in package.namelist():
            if not name.endswith(".xlsx") or name in nominated:
                continue
            data = package.read(name)
            if data != original.get(name) and zipfile.is_zipfile(io.BytesIO(data)):
                nominated.add(name)
                ctx.m.generated_workbook(name)
