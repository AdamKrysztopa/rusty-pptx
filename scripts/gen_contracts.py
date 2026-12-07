#!/usr/bin/env python3
"""Generate the contract and coverage ledgers in contracts/ from pinned python-pptx 1.0.2.

Inputs (reviewed by hand): exclusions.toml, owners.toml, upstream-test-review.toml,
recipes.toml, evidence.toml. Outputs: public.json, oxml.json, upstream-test-rules.toml,
baseline/public-ids.txt (only with `--freeze`),
upstream-tests.json, behave.json, recipes.json. `--check` regenerates in memory and fails when any output
differs from the committed file.
"""

from __future__ import annotations

import argparse
import difflib
import sys

import gen_oxml_evidence
from contracts_gen import behave_ledger, oxml, public, recipes, test_rules, upstream
from contracts_gen.common import (
    CONTRACTS,
    ContractError,
    dump_json,
    load_evidence,
    load_toml,
    upstream_source,
)

PYTHON = (3, 13)


BASELINE = CONTRACTS / "baseline" / "public-ids.txt"
EXPLICIT_EXCLUSION = ("module[", "name[")


def baseline_ids(text: str) -> dict[str, str]:
    rows = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            row_id, owner = line.split("\t")
            rows[row_id] = owner
    return rows


def freeze(public_doc: dict, previous: str) -> str:
    """The frozen id list for `public_doc`; refuses to drop an unexplained id."""
    rows = {r["id"]: r["owner"] for r in public_doc["rows"]}
    excluded = public_doc["excluded"]
    dropped = []
    for row_id in baseline_ids(previous):
        if row_id in rows:
            continue
        entry = excluded.get(row_id)
        if not entry or not entry["by"].startswith(EXPLICIT_EXCLUSION):
            dropped.append(row_id)
    if dropped:
        raise ContractError(
            "refusing to drop frozen rows without an explicit exclusions.toml "
            "[[module]]/[[name]] entry:\n  " + "\n  ".join(dropped)
        )
    header = (
        "# Frozen public.json row ids and owners. Written only by\n"
        "# `scripts/gen_contracts.py --freeze`, which refuses to drop an id that\n"
        "# exclusions.toml does not exclude explicitly with a reason.\n"
    )
    return header + "".join(f"{i}\t{rows[i]}\n" for i in sorted(rows))


def generate() -> dict[str, str]:
    owners = load_toml("owners.toml")
    recipe_doc = load_toml("recipes.toml")
    evidence = load_evidence()
    with upstream_source() as src:
        public_doc = public.build_public(
            src,
            load_toml("exclusions.toml"),
            owners,
            recipes.allowlist_candidates(recipe_doc),
            evidence,
        )
        oxml_doc = oxml.build_oxml(src, owners, gen_oxml_evidence.load_citations())
    rows_by_id = {r["id"]: r for r in public_doc["rows"] + oxml_doc["rows"]}
    test_ids = upstream.collect()
    rules, rules_text, accessed = test_rules.build_rules(
        test_ids,
        {r["id"] for r in public_doc["rows"]},
        load_toml("upstream-test-review.toml"),
    )
    previous = BASELINE.read_text("utf-8") if BASELINE.is_file() else ""
    return {
        "baseline/public-ids.txt": freeze(public_doc, previous),
        "public.json": dump_json(public_doc),
        "oxml.json": dump_json(oxml_doc),
        "upstream-test-rules.toml": rules_text,
        "upstream-tests.json": dump_json(
            upstream.build_upstream(test_ids, rules, owners, rows_by_id, accessed)
        ),
        "behave.json": dump_json(behave_ledger.build_behave(owners, rows_by_id)),
        "recipes.json": dump_json(
            recipes.build_recipes(recipe_doc, public_doc["rows"], oxml_doc["rows"])
        ),
    }


def check(outputs: dict[str, str]) -> list[str]:
    stale = []
    for name, text in outputs.items():
        path = CONTRACTS / name
        committed = path.read_text("utf-8") if path.is_file() else ""
        if committed != text:
            diff = difflib.unified_diff(
                committed.splitlines(),
                text.splitlines(),
                f"committed/{name}",
                f"generated/{name}",
                lineterm="",
                n=1,
            )
            stale.append("\n".join(list(diff)[:40]))
    return stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail if outputs are stale")
    mode.add_argument(
        "--freeze",
        action="store_true",
        help="also rewrite contracts/baseline/public-ids.txt (refuses unexplained drops)",
    )
    args = parser.parse_args(argv)
    if sys.version_info[:2] != PYTHON:
        print(f"error: run on CPython {PYTHON[0]}.{PYTHON[1]}", file=sys.stderr)
        return 2
    try:
        outputs = generate()
    except ContractError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if args.check:
        stale = check(outputs)
        for diff in stale:
            print(diff)
        if stale:
            print(
                f"{len(stale)} ledger(s) differ; run scripts/gen_contracts.py",
                file=sys.stderr,
            )
            return 1
        print("contracts up to date")
        return 0
    if not args.freeze:
        outputs.pop("baseline/public-ids.txt")
    for name, text in outputs.items():
        path = CONTRACTS / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    print("wrote " + ", ".join(sorted(outputs)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
