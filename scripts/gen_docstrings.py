#!/usr/bin/env python3
"""Generate contracts/docstrings.json, the docstring of each public member of python-pptx.

    gen_docstrings.py            write the table
    gen_docstrings.py --check    regenerate in memory; exit 1 if the file differs

Each text is read from the pinned python-pptx sdist at the row's `defined_at` and must hash to the
row's `doc_hash`. The binding kit is its only reader (`crates/rusty-pptx-kit-macros`): a binding's
Rust doc comments never reach `__doc__`.

A row maps to `null` when upstream has no docstring, to a string when every CPython shows the same
`__doc__`, and to `[raw, compiled]` when CPython 3.13 onwards strips the indentation
(`__doc__` before 3.13 is `raw`).
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from contracts_gen.common import dump_json, short_hash, upstream_source

REPO = pathlib.Path(__file__).resolve().parent.parent
LEDGER = REPO / "contracts" / "public.json"
OUT = REPO / "contracts" / "docstrings.json"
DEFINITIONS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def node_at(tree: ast.Module, line: int, name: str) -> ast.AST | None:
    for node in ast.walk(tree):
        if isinstance(node, DEFINITIONS) and node.name == name:
            first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            if line in (node.lineno, first):
                return node
    return None


def compiled(raw: str) -> str:
    """`raw` as the running compiler stores a docstring."""
    # a module's docstring is the first constant of its code
    return compile(f"{raw!r}\n", "<docstring>", "exec").co_consts[0]


def entry(row: dict, tree: ast.Module):
    if row["kind"] == "module":
        node = tree
    else:
        line = int(row["defined_at"].rsplit(":", 1)[1])
        node = node_at(tree, line, row["id"].rsplit(".", 1)[-1])
        if node is None:
            raise SystemExit(f"{row['id']}: no definition at {row['defined_at']}")
    raw = ast.get_docstring(node, clean=False)
    if short_hash(raw) != row["doc_hash"]:
        raise SystemExit(f"{row['id']}: the source docstring is not the ledger's")
    if raw is None:
        return None
    stored = compiled(raw)
    return raw if stored == raw else [raw, stored]


def fast_rows(root: pathlib.Path = REPO) -> dict:
    """The FAST rows of `contracts/fast-docstrings.json`; the rows must be exactly the names
    `contracts/fast.json` declares."""
    import fast_schema

    ledger = json.loads((root / fast_schema.LEDGER).read_text("utf-8"))
    written = json.loads((root / fast_schema.FAST_DOCS).read_text("utf-8"))["docs"]
    wanted = set(fast_schema.doc_ids(ledger))
    missing, orphans = sorted(wanted - set(written)), sorted(set(written) - wanted)
    if missing or orphans:
        raise SystemExit(
            f"{fast_schema.FAST_DOCS}: missing rows {missing[:3]}, orphan rows {orphans[:3]};"
            " run scripts/gen_fast_schema.py"
        )
    docs = {}
    for row, raw in written.items():
        if not isinstance(raw, str) or not raw:
            raise SystemExit(f"{row}: a FAST docstring is a non-empty string")
        stored = compiled(raw)
        docs[row] = raw if stored == raw else [raw, stored]
    return docs


def generate() -> str:
    if sys.version_info < (3, 13):
        raise SystemExit("gen_docstrings.py needs CPython 3.13 or newer")
    rows = json.loads(LEDGER.read_text("utf-8"))["rows"]
    docs: dict = {}
    trees: dict[str, ast.Module] = {}
    with upstream_source() as src:
        for row in rows:
            # An enum member's docstring is computed at import, in modules that are
            # upstream's own source here (contracts/value-type-copies.txt).
            if "doc_hash" not in row or row["kind"] == "enum-member":
                continue
            path = row["defined_at"].rsplit(":", 1)[0]
            if path not in trees:
                trees[path] = ast.parse((src.parent / path).read_text("utf-8"))
            docs[row["id"]] = entry(row, trees[path])
    docs.update(fast_rows())
    return dump_json(
        {
            "meta": {
                "upstream": "python-pptx 1.0.2",
                "fast": "contracts/fast-docstrings.json",
            },
            "docs": docs,
        }
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--out", type=pathlib.Path, default=OUT)
    args = ap.parse_args(argv)
    text = generate()
    if not args.check:
        args.out.write_text(text, "utf-8")
        return 0
    if args.out.exists() and args.out.read_text("utf-8") == text:
        return 0
    print(f"{args.out} is stale; run scripts/gen_docstrings.py", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
