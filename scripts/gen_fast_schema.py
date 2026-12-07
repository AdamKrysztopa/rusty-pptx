#!/usr/bin/env python3
"""Generate the FAST schema ledger and what it drives.

    gen_fast_schema.py                 write contracts/fast.json and the mirror modules
    gen_fast_schema.py --check         regenerate in memory; exit 1 naming each stale file
    gen_fast_schema.py --check --base REF
                                       also compare the ledger with the one at git REF: a
                                       breaking change needs exactly one version increment
                                       (FAST_SCHEMA_BASE sets REF when --base is absent)

The Rust declarations are the source (scripts/fast_schema.py); `gen_stubs.py` renders the stubs
from the same ledger.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import fast_schema

OBSOLETE = ("python/rusty_pptx/fast.py", "python/rusty_pptx/fast.pyi")


def outputs(root: pathlib.Path) -> dict[str, str]:
    ledger = fast_schema.build_ledger(root)
    return fast_schema.generated_files(ledger, root)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true")
    ap.add_argument(
        "--base", metavar="REF", default=os.environ.get("FAST_SCHEMA_BASE") or None
    )
    ap.add_argument("--root", type=pathlib.Path, default=fast_schema.REPO)
    args = ap.parse_args(argv)
    root = args.root
    try:
        files = outputs(root)
        problems = []
        for rel in OBSOLETE:
            if (root / rel).exists():
                problems.append(
                    f"{rel} is obsolete: the package python/rusty_pptx/fast/ replaces it"
                )
        if args.base:
            current = fast_schema.build_ledger(root)
            base = fast_schema.base_ledger(args.base, root)
            if base is None:
                if current["schema_version"] != 1:
                    problems.append(
                        f"{args.base} has no ledger, so the first one is schema_version 1,"
                        f" not {current['schema_version']}"
                    )
            else:
                problems += fast_schema.compare(base, current)
    except fast_schema.SchemaError as error:
        print(f"gen_fast_schema: {error}", file=sys.stderr)
        return 1
    if not args.check:
        for rel, text in files.items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, "utf-8")
        for problem in problems:
            print(f"gen_fast_schema: {problem}", file=sys.stderr)
        return 1 if problems else 0
    for rel, text in sorted(files.items()):
        target = root / rel
        if not target.exists():
            problems.append(f"{rel} is missing")
        elif target.read_text("utf-8") != text:
            problems.append(f"{rel} is stale")
    for problem in problems:
        print(f"gen_fast_schema: {problem}", file=sys.stderr)
    if problems:
        print("run scripts/gen_fast_schema.py", file=sys.stderr)
        return 1
    print(f"fast schema current: {len(files)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
