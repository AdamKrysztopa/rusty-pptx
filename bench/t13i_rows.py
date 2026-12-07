"""T13i perf rows: the text hot reads, on the protocol of bench/kit_sentinels.py (same `build`,
`measure`, `compare`: best of 9 x 20000, ns per call).

    uv run python -m bench.t13i_rows [--module rusty_pptx|pptx] [--json PATH] [--compare PATH]
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys

from bench import kit_sentinels as base

PARAGRAPHS = 20


def build(module: str) -> dict:
    env = base.build(module)
    api = importlib.import_module(module)
    shape = env["shape"]
    frame = shape.text_frame
    for i in range(PARAGRAPHS - 1):
        frame.add_paragraph()
    for i, paragraph in enumerate(frame.paragraphs):
        paragraph.add_run().text = f"paragraph {i}"
    env["frame"] = frame
    env["api"] = api
    env["run"] = frame.paragraphs[0].runs[0]
    env["paragraph"] = frame.paragraphs[0]
    env["run"].font.size = importlib.import_module(f"{module}.util").Pt(12)
    env["run"].font.bold = True
    return env


ROWS = [
    ("paragraph.text", lambda e: e["paragraph"].text),
    ("run.text", lambda e: e["run"].text),
    ("run.font.size", lambda e: e["run"].font.size),
    ("run.font.bold", lambda e: e["run"].font.bold),
    ("text_frame.text (20 paragraphs)", lambda e: e["frame"].text),
    ("len(text_frame.paragraphs)", lambda e: len(e["frame"].paragraphs)),
    ("shape.has_text_frame", lambda e: e["shape"].has_text_frame),
    ("shape.text_frame", lambda e: e["shape"].text_frame),
]


def run(module: str) -> dict:
    env = build(module)
    rows = {name: base.measure(call, env) for name, call in ROWS}
    rows.update(
        {name: base.measure(call, env) for name, call in base.ROWS if name in KEEP}
    )
    return rows


KEEP = {
    "shape.left",
    "prs.slide_width",
    "layouts[0]",
    "len(layouts)",
    "rels[rid]",
    "shape.shape_id",
}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", default="rusty_pptx")
    parser.add_argument("--json")
    parser.add_argument("--compare")
    args = parser.parse_args(argv)
    result = run(args.module)
    for name, ns in result.items():
        print(f"{name:45s} {ns}")
    if args.json:
        result = {
            **result,
            "_meta": {
                "provisional": os.getloadavg()[0] > 2.0,
                "load": [round(x, 2) for x in os.getloadavg()],
                "module": args.module,
            },
        }
        with open(args.json, "w", encoding="utf-8") as out:
            json.dump(result, out, indent=2)
            out.write("\n")
    if args.compare:
        with open(args.compare, encoding="utf-8") as saved:
            slow = base.compare(result, json.load(saved))
        for line in slow:
            print("SLOWER", line)
        return 1 if slow else 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
