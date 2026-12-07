"""`recipes.json`: recipe corpus and behave-step members resolved to ledger rows."""

from __future__ import annotations

import re

from .common import REPO, TASK, ContractError

STEPS = REPO / "features" / "steps"
PRIVATE_ACCESS = re.compile(r"\.(_[A-Za-z]\w*)")
LXML = "lxml.etree._Element."
OXML_OWNER = "T14"


def proxy_ref(ref: str) -> bool:
    return ref.startswith("pptx.") and not ref.startswith(
        ("pptx.oxml", "pptx.opc.oxml")
    )


def allowlist_candidates(doc: dict) -> set[str]:
    """Private proxy members public.json must keep as rows."""
    refs = [m["ref"] for r in doc["recipe"] for m in r["member"] if not m.get("absent")]
    refs += [m["ref"] for m in doc["behave_member"]]
    return {
        ref
        for ref in refs
        if proxy_ref(ref)
        and ref.rsplit(".", 1)[-1].startswith("_")
        and not ref.rsplit(".", 1)[-1].startswith("__")
    }


def step_accesses(pattern: re.Pattern = PRIVATE_ACCESS) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in sorted(STEPS.glob("*.py")):
        for lineno, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            for name in pattern.findall(code):
                found.setdefault(name, []).append(
                    f"features/steps/{path.name}:{lineno}"
                )
    return found


def resolve(ref: str, public: dict, oxml: dict) -> tuple[str, str | None, str]:
    """Return (kind, resolved row id, owner) for a member reference."""
    from lxml import etree

    if ref.startswith("python:"):
        return "python", None, OXML_OWNER
    if ref.startswith(LXML):
        name = ref.removeprefix(LXML)
        if not hasattr(etree._Element, name):
            raise ContractError(f"{ref}: lxml elements have no such member")
        return "lxml", None, OXML_OWNER
    if ref in public:
        return "public", ref, public[ref]["owner"]
    if ref in oxml:
        return "oxml", ref, OXML_OWNER
    cls_id, _, member = ref.rpartition(".")
    for row_id, row in oxml.items():
        if row_id.rpartition(".")[0] == cls_id and member in row.get("generated", ()):
            return "oxml-generated", row_id, OXML_OWNER
    raise ContractError(f"recipe member {ref} resolves to no ledger row")


def build_recipes(doc: dict, public_rows: list[dict], oxml_rows: list[dict]) -> dict:
    public = {r["id"]: r for r in public_rows}
    oxml = {r["id"]: r for r in oxml_rows}
    allow: dict[str, dict] = {}
    recipes = []

    def note(ref, kind, row_id, owner, user):
        entry = allow.setdefault(
            ref,
            {"ref": ref, "kind": kind, "row": row_id, "owner": owner, "used_by": []},
        )
        entry["used_by"].append(user)

    for recipe in doc["recipe"]:
        if not TASK.match(recipe["owner"]):
            raise ContractError(f"recipe {recipe['id']}: bad owner {recipe['owner']}")
        members = []
        for member in recipe["member"]:
            ref = member["ref"]
            if member.get("absent"):
                if ref in public or ref in oxml:
                    raise ContractError(f"{ref} marked absent but exists in 1.0.2")
                members.append({**member, "kind": "absent-in-1.0.2"})
                continue
            kind, row_id, owner = resolve(ref, public, oxml)
            members.append({**member, "kind": kind, "row": row_id})
            note(ref, kind, row_id, owner, f"recipe:{recipe['id']}")
        recipes.append(
            {**recipe, "snippet": recipe["snippet"].strip("\n"), "member": members}
        )

    accesses = step_accesses()
    listed = {m["ref"].rsplit(".", 1)[-1] for m in doc["behave_member"]}
    unlisted = sorted(set(accesses) - listed)
    if unlisted:
        raise ContractError(
            f"behave steps touch private members not in recipes.toml: {unlisted}"
        )
    for member in doc["behave_member"]:
        ref = member["ref"]
        kind, row_id, owner = resolve(ref, public, oxml)
        name = ref.rsplit(".", 1)[-1]
        locations = accesses.get(name) or step_accesses(
            re.compile(rf"\.({name})\b")
        ).get(name)
        if not locations:
            raise ContractError(f"behave member {ref} is not used by any step")
        for location in locations:
            note(ref, kind, row_id, owner, f"behave:{location}")
    allowlist = [allow[k] for k in sorted(allow)]
    return {"recipes": recipes, "allowlist": allowlist}
