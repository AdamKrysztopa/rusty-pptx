"""`behave.json`: upstream acceptance scenarios expanded to one case per example row."""

from __future__ import annotations

import fnmatch
import re

from .common import REPO, TASK, ContractError

FEATURES = REPO / "features"
EXPECTED_DEFINITIONS = 371
EXPECTED_CASES = 973
MEMBER_REF = re.compile(r"(?<![\w.])(_?[A-Z]\w*)\.(\w+)((?:\s*,\s*\.\w+)*)")


def class_index(rows_by_id: dict[str, dict]) -> dict[str, str | None]:
    index: dict[str, str | None] = {}
    for row_id, row in rows_by_id.items():
        if row.get("kind") == "class":
            short = row_id.rpartition(".")[2]
            index[short] = None if short in index else row_id
    return index


def exercised_rows(name: str, classes, rows_by_id) -> list[str]:
    """Public rows a scenario title names as `Class.member` (`, .other` continues)."""
    found = []
    for cls_name, member, more in MEMBER_REF.findall(name):
        cls_id = classes.get(cls_name)
        if cls_id is None:
            continue
        for attr in [member, *re.findall(r"\.(\w+)", more)]:
            for klass in rows_by_id[cls_id]["mro"]:
                if f"{klass}.{attr}" in rows_by_id:
                    found.append(f"{klass}.{attr}")
                    break
    return sorted(set(found))


def expand() -> tuple[int, list[dict]]:
    from behave.model import ScenarioOutline
    from behave.parser import parse_file

    definitions = 0
    cases = []
    for path in sorted(FEATURES.glob("*.feature")):
        feature = parse_file(str(path))
        rel = f"features/{path.name}"
        for scenario in feature.scenarios:
            definitions += 1
            tags = sorted(set(feature.tags) | set(scenario.tags))
            if isinstance(scenario, ScenarioOutline):
                for example in scenario.scenarios:
                    cases.append(
                        {
                            "id": f"{rel}:{scenario.line}:{example._row.line}",
                            "file": path.name,
                            "line": scenario.line,
                            "example_row_line": example._row.line,
                            "keyword": "Scenario Outline",
                            "name": scenario.name,
                            "title": example.name,
                            "tags": tags,
                            "steps": [f"{s.keyword} {s.name}" for s in example.steps],
                        }
                    )
            else:
                cases.append(
                    {
                        "id": f"{rel}:{scenario.line}",
                        "file": path.name,
                        "line": scenario.line,
                        "keyword": "Scenario",
                        "name": scenario.name,
                        "title": scenario.name,
                        "tags": tags,
                        "steps": [f"{s.keyword} {s.name}" for s in scenario.steps],
                    }
                )
    return definitions, cases


def build_behave(owners: dict, rows_by_id: dict[str, dict]) -> dict:
    definitions, cases = expand()
    if definitions != EXPECTED_DEFINITIONS or len(cases) != EXPECTED_CASES:
        raise ContractError(
            f"behave: {definitions} definitions / {len(cases)} cases, "
            f"expected {EXPECTED_DEFINITIONS} / {EXPECTED_CASES}"
        )
    rules = owners["behave"]
    classes = class_index(rows_by_id)
    used: set[int] = set()
    unowned = []
    disagreements = []
    for case in cases:
        for index, rule in enumerate(rules):
            if not TASK.match(rule["task"]):
                raise ContractError(f"owners.toml [behave] bad task {rule}")
            if not fnmatch.fnmatchcase(case["file"], rule["file"]):
                continue
            pattern = rule.get("scenario")
            if pattern is None or re.search(pattern, case["name"]):
                case["owner"] = rule["task"]
                case["owner_rule"] = f"behave[{index}]"
                used.add(index)
                exercised = exercised_rows(case["name"], classes, rows_by_id)
                if exercised:
                    case["exercises"] = exercised
                others = {
                    r for r in exercised if rows_by_id[r]["owner"] != rule["task"]
                }
                if others and not rule.get("reason"):
                    disagreements.append(
                        f"{case['id']} ({rule['task']}): {sorted(others)}"
                    )
                break
        else:
            unowned.append(case["id"])
    if unowned:
        raise ContractError("unowned behave cases:\n  " + "\n  ".join(unowned))
    if disagreements:
        raise ContractError(
            "behave owners disagree with the rows they exercise (fix the rule or give "
            "it a `reason`):\n  " + "\n  ".join(disagreements)
        )
    dead = [f"behave[{i}] {rules[i]}" for i in range(len(rules)) if i not in used]
    if dead:
        raise ContractError(
            "owners.toml behave rules that own no case:\n  " + "\n  ".join(dead)
        )
    return {"definitions": definitions, "count": len(cases), "cases": cases}
