"""Who owns a differential case, and which state its pending mark takes.

Standard library only: the plugin, T30 and `scripts/check_task.py` import it.
"""

from __future__ import annotations

import ast
import json
import pathlib
import re

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parents[2]
TASK_ID = re.compile(r"^T\d{2}[a-z]?$")

OWNED, PASSING, DIFFERING = "owned", "passing", "differing"


class NoOwner(Exception):
    """A case no task owns: nothing says who must close it."""


def contracts_dir(root: pathlib.Path = REPO, contracts: pathlib.Path | None = None):
    """The directory holding the contract files: `contracts` itself when given (the plugin's
    --oracle-contracts), else `<root>/contracts`."""
    return pathlib.Path(contracts) if contracts is not None else root / "contracts"


def load_ledger(
    root: pathlib.Path = REPO, contracts: pathlib.Path | None = None
) -> dict:
    path = contracts_dir(root, contracts) / "public.json"
    return {r["id"]: r for r in json.loads(path.read_text("utf-8"))["rows"]}


def evidence_tables(
    root: pathlib.Path = REPO, contracts: pathlib.Path | None = None
) -> dict:
    """Task id to its raw table in contracts/task-evidence.toml (no defaults merged)."""
    text = (contracts_dir(root, contracts) / "task-evidence.toml").read_text("utf-8")
    return {k: v for k, v in tomllib.loads(text).items() if TASK_ID.match(k)}


def closed_tasks(
    root: pathlib.Path = REPO, contracts: pathlib.Path | None = None
) -> frozenset:
    """Base ids of the tasks whose ledger rows are all closed (contracts/closed-tasks.toml)."""
    data = tomllib.loads(
        (contracts_dir(root, contracts) / "closed-tasks.toml").read_text("utf-8")
    )
    closed = data["closed"]
    bad = [t for t in closed if not re.fullmatch(r"T\d{2}", t)]
    if bad or len(set(closed)) != len(closed):
        raise ValueError(f"closed-tasks.toml: base ids, once each: {bad or closed}")
    return frozenset(closed)


def pending_passing(
    root: pathlib.Path = REPO, contracts: pathlib.Path | None = None
) -> list:
    """Case keys of contracts/pending-passing.txt, in file order (duplicates kept)."""
    path = contracts_dir(root, contracts) / "pending-passing.txt"
    if not path.is_file():
        return []
    return [ln for ln in path.read_text("utf-8").splitlines() if ln.strip()]


def rows_citing(ledger: dict, name: str) -> tuple:
    return tuple(
        r["id"]
        for r in ledger.values()
        if any(
            e == name or e.endswith((":" + name, "::" + name))
            for e in r.get("evidence", ())
        )
    )


def row_owners(ledger: dict) -> frozenset:
    """Base ids of the tasks that own a public row."""
    return frozenset(r["owner"] for r in ledger.values() if r.get("owner"))


def owning_tasks(ledger: dict, tables: dict, declared=()) -> frozenset:
    """Every base task id that owns a row or a scenario: a row owner, a task whose evidence table
    lists scenarios, or an owner a scenario declares."""
    return (
        row_owners(ledger)
        | {t[:3] for t, table in tables.items() if table.get("scenarios")}
        | {d for d in declared if d}
    )


def declared_scenario_owners(root: pathlib.Path = REPO) -> frozenset:
    """Owners named by `@scenario(owner=...)` in tests/oracle/scenarios, read from the source;
    an owner written any other way than as a string literal is a ValueError."""
    found = set()
    for path in sorted((root / "tests" / "oracle" / "scenarios").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if not (isinstance(node, ast.Call) and _is_scenario(node.func)):
                continue
            for kw in node.keywords:
                if kw.arg != "owner":
                    continue
                if not isinstance(kw.value, ast.Constant):
                    raise ValueError(  # noqa: TRY004 - the contract is wrong, not a type
                        f"{path.name}:{node.lineno}: owner= must be a string literal"
                    )
                found.add(kw.value.value)
    return frozenset(found)


def _is_scenario(func) -> bool:
    return (isinstance(func, ast.Name) and func.id == "scenario") or (
        isinstance(func, ast.Attribute) and func.attr == "scenario"
    )


def owners_of(case, ledger: dict, tables: dict) -> frozenset:
    """Zoo case: the owner of every row it exercises (a row missing from the ledger is an error).
    Scenario: (a) its declared `owner` (takes precedence), else (b) the owners of the rows citing it,
    else (c) every task whose `scenarios` list names its area (a sub-task counts for its parent).
    A task that owns no public row is an owner all the same; none at all is `NoOwner`."""
    rows = tuple(getattr(case, "rows", ()))
    if rows:
        missing = [r for r in rows if r not in ledger]
        if missing:
            raise NoOwner(f"{case.id}: row(s) {missing} are not in the ledger")
        return frozenset(ledger[r]["owner"] for r in rows)
    declared = getattr(case, "owner", None)
    if declared:
        return frozenset({declared})
    citing = {ledger[r]["owner"] for r in rows_citing(ledger, case.id)}
    if citing:
        return frozenset(citing)
    area = getattr(case, "area", None)
    listing = {
        task[:3]
        for task, table in tables.items()
        if isinstance(table.get("scenarios"), list) and area in table["scenarios"]
    }
    if listing:
        return frozenset(listing)
    raise NoOwner(
        f"scenario {case.id} has no owner: no row cites it and no task lists area {area!r}"
    )


def state_of(case, closed: frozenset, passing: frozenset, owners: frozenset) -> str:
    """All `owners` closed: owned (must agree). An open owner: listed in the ratchet means it
    must keep agreeing (passing), otherwise it is known to differ."""
    if owners <= closed:
        return OWNED
    return PASSING if case.key in passing else DIFFERING
