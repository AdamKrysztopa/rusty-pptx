"""`upstream-tests.json`: every upstream unit-test id, its disposition rule and owner."""

from __future__ import annotations

import os
import re
import subprocess
import sys

from .common import REPO, TASK, ContractError, glob_first
from .test_rules import describe_target

TESTS_DIR = "tests/upstream_unit/src"
EXPECTED_COUNT = 2700
DISPOSITION = re.compile(
    r"^(run-unchanged|private-interaction|covered-by:[^\s,]+(,[^\s,]+)*)$"
)

# Upstream pyproject: python_classes / python_functions and filterwarnings = error.
# pyparsing >= 3.3 deprecates the camelCase names upstream's cxml helper still uses.
PYTEST_ARGS = [
    "--collect-only",
    "-q",
    "-c",
    os.devnull,
    "--rootdir",
    str(REPO),
    "-p",
    "no:cacheprovider",
    "-o",
    "python_classes=Test Describe",
    "-o",
    "python_functions=test_ it_ they_ but_ and_",
    "-W",
    "error",
    "-W",
    "ignore::DeprecationWarning:xdist",
    "-W",
    "ignore::pyparsing.warnings.PyparsingDeprecationWarning",
    TESTS_DIR,
]


def collect() -> list[str]:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", *PYTEST_ARGS],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ContractError(
            f"pytest collection failed:\n{result.stdout}\n{result.stderr}"
        )
    ids = [
        line for line in result.stdout.splitlines() if line.startswith(TESTS_DIR + "/")
    ]
    if len(ids) != EXPECTED_COUNT or len(set(ids)) != len(ids):
        raise ContractError(
            f"collected {len(ids)} upstream test ids, expected {EXPECTED_COUNT}"
        )
    return ids


def rule_hits(rules: list[dict], test_id: str) -> list[int]:
    return [
        i
        for i, rule in enumerate(rules)
        if test_id == rule["match"]
        or test_id.startswith((rule["match"] + "::", rule["match"] + "["))
    ]


def member_index(rows_by_id: dict[str, dict]) -> dict[str, list[str]]:
    members: dict[str, list[str]] = {}
    for row_id in rows_by_id:
        parent = row_id.rpartition(".")[0]
        if rows_by_id.get(parent, {}).get("kind") in ("class", "element"):
            members.setdefault(parent, []).append(row_id)
    return members


def stem(token: str) -> str:
    return token[:-1] if len(token) > 3 and token.endswith("s") else token


def subject_members(target, rows_by_id, members) -> list[tuple[str, str]]:
    """(class id, member row id) for the Describe subject and its in-ledger bases."""
    cls_row = rows_by_id.get(target)
    if cls_row is None:
        return []
    return [(k, r) for k in cls_row.get("mro", [target]) for r in members.get(k, [])]


def member_match(target, func_name, rows_by_id, members) -> str | None:
    """The member of `target` (or a base) the test function names.

    Score: number of member-name words found among the function-name words (plural
    insensitive, any order); a contiguous run wins ties. Upstream names tests of
    private helpers `..._to_help`, which keep the class owner, and a one-word name
    matched only on a base class (`partname`) is too weak to count.
    """
    if func_name.endswith("_to_help"):
        return None
    words = [t for t in func_name.split("_") if t]
    stems = {stem(w) for w in words}
    scored = []
    for klass, row_id in subject_members(target, rows_by_id, members):
        name = [t for t in row_id.rpartition(".")[2].split("_") if t]
        if not name or (klass != target and len(name) == 1):
            continue
        if all(stem(t) in stems for t in name):
            size = len(name)
            contiguous = any(words[i : i + size] == name for i in range(len(words)))
            scored.append(((size, contiguous), row_id))
    if not scored:
        return None
    best = max(score for score, _ in scored)
    winners = [r for score, r in scored if score == best]
    owners = {rows_by_id[r]["owner"] for r in winners}
    return winners[0] if len(owners) == 1 else None


def exercised_rows(target, names, rows_by_id, members) -> list[str]:
    """Subject-class rows whose names (or xmlchemy-generated names) the test code touches."""
    found = set()
    for _, row_id in subject_members(target, rows_by_id, members):
        row = rows_by_id[row_id]
        candidates = {row_id.rpartition(".")[2], *row.get("generated", ())}
        if candidates & names:
            found.add(row_id)
    return sorted(found)


def build_upstream(
    ids: list[str],
    rules: list[dict],
    owners: dict,
    rows_by_id: dict[str, dict],
    accessed: dict[str, list[str]],
) -> dict:
    for rule in rules:
        if not DISPOSITION.match(rule["disposition"]):
            raise ContractError(f"upstream-test-rules bad disposition {rule}")
    owner_rules = owners.get("tests", [])
    for rule in owner_rules:
        if not TASK.match(rule["task"]):
            raise ContractError(f"owners.toml [tests] bad task {rule}")
    members = member_index(rows_by_id)
    tests = []
    errors = []
    used_rules: set[int] = set()
    used_owner_rules: set[int] = set()
    for test_id in ids:
        hits = rule_hits(rules, test_id)
        if len(hits) != 1:
            errors.append(f"{test_id}: matched {len(hits)} rules {hits}")
            continue
        used_rules.add(hits[0])
        disposition = rules[hits[0]]["disposition"]
        entry = {
            "id": test_id,
            "rule": rules[hits[0]]["match"],
            "disposition": disposition,
            "placeholder": "scn_pending_" in disposition,
        }
        target = describe_target(test_id)
        func_name = test_id.split("::")[-1].split("[")[0]
        member = member_match(target, func_name, rows_by_id, members)
        exercised = exercised_rows(target, set(accessed[test_id]), rows_by_id, members)
        if exercised:
            entry["exercises"] = exercised
        index = glob_first(owner_rules, test_id)
        if index is not None:
            used_owner_rules.add(index)
            entry["owner"] = owner_rules[index]["task"]
            entry["owner_rule"] = f"tests[{index}]"
        elif member:
            entry["owner"] = rows_by_id[member]["owner"]
            entry["owner_rule"] = f"member:{member}"
        elif target in rows_by_id:
            entry["owner"] = rows_by_id[target]["owner"]
            entry["owner_rule"] = f"describe:{target}"
        elif target is not None:
            section = (
                "oxml"
                if target.startswith(("pptx.oxml", "pptx.opc.oxml"))
                else "public"
            )
            fallback = glob_first(owners[section], target)
            if fallback is None:
                errors.append(f"{test_id}: no owner for describe target {target}")
                continue
            entry["owner"] = owners[section][fallback]["task"]
            entry["owner_rule"] = f"{section}[{fallback}]"
            entry["owner_target"] = target
        else:
            errors.append(f"{test_id}: not in a Describe class and no [[tests]] rule")
            continue
        exercised_owners = {rows_by_id[r]["owner"] for r in exercised}
        reasoned = index is not None and owner_rules[index].get("reason")
        if exercised and entry["owner"] not in exercised_owners and not reasoned:
            errors.append(
                f"{test_id}: owner {entry['owner']} ({entry['owner_rule']}) is not an owner "
                f"of the rows it exercises {sorted(exercised_owners)}: {exercised}"
            )
        tests.append(entry)
    errors += [
        f"rule matches no test: {rules[i]}"
        for i in range(len(rules))
        if i not in used_rules
    ]
    errors += [
        f"owners.toml tests[{i}] owns no test: {owner_rules[i]}"
        for i in range(len(owner_rules))
        if i not in used_owner_rules
    ]
    if errors:
        raise ContractError("upstream tests:\n  " + "\n  ".join(errors[:5000]))
    counts: dict[str, int] = {}
    for entry in tests:
        key = entry["disposition"].split(":")[0]
        counts[key] = counts.get(key, 0) + 1
    return {
        "meta": {
            "pytest_args": PYTEST_ARGS[:2] + PYTEST_ARGS[6:],
            "dispositions": counts,
            "pending_placeholders": sum(t["placeholder"] for t in tests),
        },
        "count": len(tests),
        "tests": tests,
    }
