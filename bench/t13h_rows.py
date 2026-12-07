"""T13h perf rows: placeholder and picture reads plus the kit sentinels.

The JSON metadata gives the default calls per round and any per-row overrides.

    uv run python bench/t13h_rows.py [--module rusty_pptx|pptx] [--json PATH] [--compare PATH]
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench import kit_sentinels as protocol

PLACEHOLDER = (
    '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    '<p:nvSpPr><p:cNvPr id="{id}" name="Body {idx}"/><p:cNvSpPr/>'
    '<p:nvPr><p:ph type="body" idx="{idx}"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
)
ROWS = [
    ("ph.left (inherited)", lambda e: e["ph"].left),
    ("own.height", lambda e: e["own"].height),
    ("ph.placeholder_format.idx", lambda e: e["ph"].placeholder_format.idx),
    ("next(iter(slide.placeholders))", lambda e: next(iter(e["slide"].placeholders))),
    ("list(slide10.placeholders)", lambda e: list(e["slide10"].placeholders)),
    ("slide.placeholders[0]", lambda e: e["slide"].placeholders[0]),
    ("pic.crop_left", lambda e: e["pic"].crop_left),
]


def build(module: str) -> dict:
    env = protocol.build(module)
    api = importlib.import_module(module)
    prs = env["prs"]
    slide = prs.slides.add_slide(prs.slide_layouts[8])
    env["slide"] = slide
    env["ph"] = slide.placeholders[1]
    env["own"] = slide.placeholders[0]
    env["own"].height = importlib.import_module(f"{module}.util").Emu(1000)
    parse_xml = importlib.import_module(f"{module}.oxml").parse_xml
    slide10 = prs.slides.add_slide(prs.slide_layouts[1])
    tree = slide10.shapes._spTree
    for idx in range(2, 10):
        tree.append(parse_xml(PLACEHOLDER.format(id=100 + idx, idx=idx)))
    assert len(slide10.placeholders) == 10, len(slide10.placeholders)
    env["slide10"] = slide10
    fixture = Path(__file__).resolve().parent / "fixtures" / "img1.png"
    env["pic"] = slide.shapes.add_picture(str(fixture), 0, 0)
    del api
    return env


def run(module: str) -> dict:
    env = build(module)
    rows = {name: protocol.measure(call, env) for name, call in ROWS}
    for name, call in protocol.ROWS:
        rows[name] = protocol.measure(
            call, env, protocol.CALLS_OF.get(name, protocol.CALLS)
        )
    return rows


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", default="rusty_pptx")
    parser.add_argument("--json")
    parser.add_argument("--compare")
    args = parser.parse_args(argv)
    load = os.getloadavg()[0]
    result = run(args.module)
    result["_meta"] = {
        "module": args.module,
        "load_average_at_start": round(load, 2),
        "provisional": load > 2.0,
        "protocol": (
            f"bench/kit_sentinels.py: best of {protocol.ROUNDS} rounds of "
            f"{protocol.CALLS} calls, ns per call, except the rows of calls_override"
        ),
        "calls_override": dict(protocol.CALLS_OF),
    }
    for name, ns in result.items():
        if name != "_meta":
            print(f"{name:45s} {ns}")
    if args.json:
        Path(args.json).write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8"
        )
    if args.compare:
        slow = protocol.compare(
            result, json.loads(Path(args.compare).read_text("utf-8"))
        )
        for line in slow:
            print("SLOWER", line)
        return 1 if slow else 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
