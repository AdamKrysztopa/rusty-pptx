"""T13j perf rows: the table reads and iterators, in the protocol of the kit sentinels (best of 9
rounds of N calls, ns per call), plus the sentinels themselves.

    uv run python bench/t13j_rows.py [--module rusty_pptx|pptx] [--json PATH] [--compare PATH]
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


class Holder:
    """Stands for a `CT_Table`: `iter_tcs()` answers the iterator it was made with."""

    def __init__(self, inner):
        self.inner = inner

    def iter_tcs(self):
        return self.inner


def chain_step(env):
    it = env["table"]._tbl.iter_tcs()
    for _ in range(5):
        it = env["Table"](Holder(it), None).iter_cells()
    return next(it)


CALLS_OF = {
    "list(table.iter_cells()) 20x10": 200,
    "list(row.cells)": 5000,
    "5-level mapped chain: build and one step": 2000,
}
ROWS = [
    ("table.cell(0, 0)", lambda e: e["table"].cell(0, 0)),
    ("cell.text", lambda e: e["table"].cell(0, 0).text),
    ("cell == cell", lambda e: e["cell"] == e["cell"]),
    ("len(table.rows)", lambda e: len(e["table"].rows)),
    ("table.rows[0].height", lambda e: e["table"].rows[0].height),
    ("next(table.iter_cells())", lambda e: next(e["table"].iter_cells())),
    ("list(table.iter_cells()) 20x10", lambda e: list(e["big"].iter_cells())),
    ("list(row.cells)", lambda e: list(e["row"].cells)),
    ("5-level mapped chain: build and one step", chain_step),
]


def build(module: str) -> dict:
    env = protocol.build(module)
    slide = env["slide"]
    env["table"] = slide.shapes.add_table(2, 2, 0, 0, 914400, 914400).table
    env["cell"] = env["table"].cell(0, 0)
    env["big"] = slide.shapes.add_table(20, 10, 0, 0, 914400, 914400).table
    env["row"] = env["big"].rows[0]
    env["Table"] = importlib.import_module(f"{module}.table").Table
    return env


def run(module: str) -> dict:
    env = build(module)
    rows = {
        name: protocol.measure(call, env, CALLS_OF.get(name, protocol.CALLS))
        for name, call in ROWS
    }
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
        "protocol": "bench/kit_sentinels.py: best of 9 rounds, ns per call (calls per round per row in bench/t13j_rows.py)",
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
