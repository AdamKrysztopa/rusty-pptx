"""T13k perf rows: the action and notes reads of the kit sentinels' protocol (best of 9 rounds of
20000 calls, ns per call), plus the sentinels themselves.

    uv run python bench/t13k_rows.py [--module rusty_pptx|pptx] [--json PATH] [--compare PATH]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench import kit_sentinels as protocol

ROWS = [
    ("shape.click_action.action", lambda e: e["shape"].click_action.action),
    ("slide.has_notes_slide", lambda e: e["slide"].has_notes_slide),
    (
        "notes_slide.notes_text_frame.text",
        lambda e: e["slide"].notes_slide.notes_text_frame.text,
    ),
    ("prs.notes_master", lambda e: e["prs"].notes_master),
]


def run(module: str) -> dict:
    env = protocol.build(module)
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
        "protocol": "bench/kit_sentinels.py: best of 9 rounds of 20000 calls, ns per call, except the rows of calls_override",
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
