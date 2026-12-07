"""Kit regression sentinels: ns per call of the hot reads of the binding kit.

    uv run python bench/kit_sentinels.py [--module rusty_pptx|pptx] [--json PATH] [--compare PATH]

Protocol of the T13c report: best of 9 rounds of 20000 calls, ns per call. A row whose object does
not exist on the tree prints `missing`. `--compare` fails a row that is slower than +5 % and +15 ns.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
import time

ROUNDS = 9
CALLS = 20000
TOLERANCE = 0.05
TOLERANCE_NS = 15.0
CALLS_OF = {"builder.convert_to_shape()": 300}


def _builder(shapes):
    builder = shapes.build_freeform(0, 0)
    builder.add_line_segments([(i, i * 2) for i in range(1, 101)])
    return builder


def build(module: str) -> dict:
    api = importlib.import_module(module)
    prs = api.Presentation()
    env: dict = {"prs": prs, "layouts": prs.slide_layouts}
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    env["slide"] = slide
    env["rels"] = slide.part.rels
    env["rid"] = next(iter(slide.part.rels))
    for name, make in (
        ("shape", lambda: slide.shapes.add_textbox(0, 0, 914400, 914400)),
        ("table", lambda: slide.shapes.add_table(2, 2, 0, 0, 914400, 914400).table),
        ("placeholder", lambda: next(iter(slide.placeholders))),
        ("shapes", lambda: slide.shapes),
        (
            "connector",
            lambda: slide.shapes.add_connector(
                importlib.import_module(f"{module}.enum.shapes").MSO_CONNECTOR.STRAIGHT,
                10,
                20,
                300,
                400,
            ),
        ),
        ("builder", lambda: _builder(slide.shapes)),
        ("points", lambda: [(i, i) for i in range(100)]),
    ):
        try:
            env[name] = make()
        except (AttributeError, TypeError, StopIteration):
            pass
    try:
        fill = env["shape"].fill
        fill.solid()
        fill.fore_color.rgb = importlib.import_module(f"{module}.dml.color").RGBColor(
            1, 2, 3
        )
    except (AttributeError, KeyError, TypeError):
        pass
    try:
        env["paragraph"] = env["shape"].text_frame.paragraphs[0]
        env["run"] = env["paragraph"].add_run()
    except (AttributeError, KeyError):
        pass
    try:
        rectangle = importlib.import_module(f"{module}.enum.shapes").MSO_SHAPE.RECTANGLE
        rgb = importlib.import_module(f"{module}.dml.color").RGBColor
        lined = slide.shapes.add_shape(rectangle, 0, 0, 100, 100)
        lined.line.fill.solid()
        lined.line.color.rgb = rgb(4, 5, 6)
        env["lined"] = lined
        graded = slide.shapes.add_shape(rectangle, 0, 0, 100, 100)
        graded.fill.gradient()
        env["graded_fill"] = graded.fill
    except (AttributeError, KeyError, TypeError):
        pass
    return env


ROWS = [
    ("shape.left", lambda e: e["shape"].left),
    ("prs.slide_width", lambda e: e["prs"].slide_width),
    ("layouts[0]", lambda e: e["layouts"][0]),
    ("len(layouts)", lambda e: len(e["layouts"])),
    ("rels[rid]", lambda e: e["rels"][e["rid"]]),
    ("shape.shape_id", lambda e: e["shape"].shape_id),
    ("placeholder.left", lambda e: e["placeholder"].left),
    ("shape.fill.fore_color.rgb", lambda e: e["shape"].fill.fore_color.rgb),
    ("shape.line.width", lambda e: e["shape"].line.width),
    ("run.font.size", lambda e: e["run"].font.size),
    ("paragraph.text", lambda e: e["paragraph"].text),
    ("cell.text", lambda e: e["table"].cell(0, 0).text),
    ("table.cell(0,0)", lambda e: e["table"].cell(0, 0)),
    ("len(table.rows)", lambda e: len(e["table"].rows)),
    (
        "shape.click_action.hyperlink.address",
        lambda e: e["shape"].click_action.hyperlink.address,
    ),
    ("slide.notes_slide", lambda e: e["slide"].notes_slide),
    ("next(iter(slide.placeholders))", lambda e: next(iter(e["slide"].placeholders))),
    ("next(table.iter_cells())", lambda e: next(e["table"].iter_cells())),
    ("shape.fill.type", lambda e: e["shape"].fill.type),
    ("shape.line.color.rgb", lambda e: e["lined"].line.color.rgb),
    ("shape.shadow.inherit", lambda e: e["shape"].shadow.inherit),
    ("len(fill.gradient_stops)", lambda e: len(e["graded_fill"].gradient_stops)),
    (
        "fill.gradient_stops[0].position",
        lambda e: e["graded_fill"].gradient_stops[0].position,
    ),
    ("connector.begin_x", lambda e: e["connector"].begin_x),
    ("connector.end_y", lambda e: e["connector"].end_y),
    ("len(builder)", lambda e: len(e["builder"])),
    ("build_freeform(0, 0)", lambda e: e["shapes"].build_freeform(0, 0)),
    (
        "build_freeform(0, 0).add_line_segments(100 points)",
        lambda e: e["shapes"].build_freeform(0, 0).add_line_segments(e["points"]),
    ),
    ("builder.convert_to_shape()", lambda e: e["builder"].convert_to_shape()),
]


def measure(call, env, calls: int = CALLS) -> float | str:
    try:
        call(env)
    except (AttributeError, TypeError, StopIteration, KeyError, NotImplementedError):
        return "missing"
    best = float("inf")
    for _ in range(ROUNDS):
        started = time.perf_counter_ns()
        for _ in range(calls):
            call(env)
        best = min(best, (time.perf_counter_ns() - started) / calls)
    return round(best, 1)


def run(module: str) -> dict[str, float | str]:
    env = build(module)
    return {name: measure(call, env, CALLS_OF.get(name, CALLS)) for name, call in ROWS}


def compare(now: dict, before: dict) -> list[str]:
    slow = []
    for name, ns in now.items():
        was = before.get(name)
        if not isinstance(ns, float) or not isinstance(was, float):
            continue
        if ns > was * (1 + TOLERANCE) and ns - was > TOLERANCE_NS:
            slow.append(f"{name}: {was} -> {ns} ns")
    return slow


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", default="rusty_pptx")
    parser.add_argument("--json")
    parser.add_argument("--compare")
    args = parser.parse_args(argv)
    result = run(args.module)
    for name, ns in result.items():
        print(f"{name:45s} {ns}")
    unmeasured = [name for name, ns in result.items() if ns == "missing"]
    if args.module == "pptx" and unmeasured:
        # A row both libraries skip would read as parity.
        print("MISSING ON THE ORACLE:", ", ".join(unmeasured), file=sys.stderr)
        return 1
    if args.json:
        with open(args.json, "w", encoding="utf-8") as out:
            json.dump(result, out, indent=2)
            out.write("\n")
    if args.compare:
        with open(args.compare, encoding="utf-8") as saved:
            slow = compare(result, json.load(saved))
        for line in slow:
            print("SLOWER", line)
        return 1 if slow else 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
