"""The owned list of crash-matrix cells that are red and known to be: each names the task that
closes it, and is strict both ways. A listed cell that now agrees (or fails another way) is an
error until the entry is edited, so a fix cannot go unnoticed and a new failure cannot hide
behind an old entry. Standard library only.
"""

from __future__ import annotations

import pathlib
import re

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parents[2]
PATH = REPO / "contracts" / "crash-expected-red.toml"
KEYS = {"target", "python", "cell", "verdict", "owner", "reason"}
VERDICTS = {"crash", "memory", "hang", "family", "depth"}


def load(path: pathlib.Path = PATH) -> list:
    if not path.is_file():
        return []
    entries = tomllib.loads(path.read_text("utf-8")).get("expected", [])
    seen = set()
    for e in entries:
        if set(e) != KEYS:
            raise ValueError(f"{path.name}: an entry has keys {sorted(KEYS)}: {e}")
        if e["verdict"] not in VERDICTS or not re.fullmatch(
            r"T\d{2}[a-z]?", e["owner"]
        ):
            raise ValueError(
                f"{path.name}: verdict {sorted(VERDICTS)}, owner a task id: {e}"
            )
        if not e["reason"].strip():
            raise ValueError(f"{path.name}: {e['target']} / {e['cell']} has no reason")
        key = (e["target"], e["python"], e["cell"])
        if key in seen:
            raise ValueError(f"{path.name}: {key} is listed twice")
        seen.add(key)
    return entries


def apply(report, python: str, entries: list) -> list:
    """Mark the cells of `report` (run under `python`) that an entry owns; return the strict
    failures: entries whose cell is no longer red, or fails another way than the entry says."""
    mine = {
        e["cell"]: e
        for e in entries
        if e["target"] == report.target and e["python"] == python
    }
    problems = []
    seen = {}
    for v in report.verdicts:
        entry = mine.get(v.cell)
        if entry is None:
            continue
        seen[v.cell] = v
        if v.verdict == entry["verdict"] and not v.waived:
            v.owned = entry["owner"]
        elif v.verdict == "ok" or v.waived:
            problems.append(
                f"{report.target} [{python}] {v.cell}: listed as {entry['verdict']} "
                f"(owner {entry['owner']}) but the cell now agrees; delete the entry"
            )
        else:
            problems.append(
                f"{report.target} [{python}] {v.cell}: listed as {entry['verdict']} "
                f"(owner {entry['owner']}), now {v.verdict}{' (waived)' if v.waived else ''}"
            )
    for cell, entry in mine.items():
        if cell not in seen:
            problems.append(
                f"{report.target} [{python}] {cell}: listed as {entry['verdict']} "
                f"(owner {entry['owner']}) but the cell now agrees; delete the entry"
            )
    return problems
