"""`oxml.json`: element classes registered with the pptx lxml parser, from live xmlchemy."""

from __future__ import annotations

import ast
import gc

from .common import ContractError, assign_owners, jsonable
from .public import body_defs, load_modules, member_facts, qualified

CARDINALITY = (
    "OneAndOnlyOne",
    "OneOrMore",
    "ZeroOrMore",
    "ZeroOrOne",
    "ZeroOrOneChoice",
)


def registrations() -> dict[type, list[str]]:
    import pptx.opc.oxml  # noqa: F401  registers the OPC element classes too
    from pptx.oxml import element_class_lookup
    from pptx.oxml.ns import _nsmap

    tags: dict[type, list[str]] = {}
    for prefix, uri in sorted(_nsmap.items()):
        for local, cls in element_class_lookup.get_namespace(uri).items():
            tags.setdefault(cls, []).append(f"{prefix}:{local.decode()}")
    return {cls: sorted(set(names)) for cls, names in tags.items()}


def descriptors():
    from pptx.oxml import xmlchemy

    kinds = (xmlchemy.BaseAttribute, xmlchemy._BaseChildElement)
    found = [
        obj
        for obj in gc.get_objects()
        if isinstance(obj, kinds)
        and not isinstance(obj, xmlchemy.Choice)
        and hasattr(obj, "_element_cls")
    ]
    by_class: dict[type, list] = {}
    for obj in found:
        by_class.setdefault(obj._element_cls, []).append(obj)
    return by_class


def closure_refs(func) -> list:
    cells = getattr(func, "__closure__", None) or ()
    out = []
    for cell in cells:
        try:
            out.append(cell.cell_contents)
        except ValueError:
            pass
    return out


def generated_members(cls, descriptor) -> list[str]:
    owners = (descriptor, *getattr(descriptor, "_choices", ()))
    names = []
    for name, raw in vars(cls).items():
        funcs = [raw.fget, raw.fset] if isinstance(raw, property) else [raw]
        refs = [ref for func in funcs for ref in closure_refs(func)]
        if any(ref is owner for ref in refs for owner in owners):
            names.append(name)
    return sorted(names)


def descriptor_row(cls, descriptor, line) -> dict:
    from pptx.oxml import xmlchemy

    kind = type(descriptor).__name__
    row = {
        "declared_by": kind,
        "defined_at": line,
        "generated": generated_members(cls, descriptor),
    }
    if isinstance(descriptor, xmlchemy.BaseAttribute):
        row["kind"] = "attribute"
        row["attribute"] = descriptor._attr_name
        row["simple_type"] = qualified(descriptor._simple_type)
        row["required"] = isinstance(descriptor, xmlchemy.RequiredAttribute)
        if not row["required"]:
            row["default"] = jsonable(descriptor._default)
        return row
    row["kind"] = "child"
    if kind not in CARDINALITY:
        raise ContractError(
            f"unrecognised xmlchemy declaration {kind} on {qualified(cls)}"
        )
    row["cardinality"] = kind
    if isinstance(descriptor, xmlchemy.ZeroOrOneChoice):
        row["choices"] = [choice._nsptagname for choice in descriptor._choices]
    else:
        row["tag"] = descriptor._nsptagname
    row["successors"] = list(descriptor._successors)
    return row


_GENERATED = "tests/xml/test_oxml_generated.py::"
# The differential that runs a generated row, by row kind (hooks lane).
GENERATED_TESTS = {
    "element": _GENERATED + "test_registered_classes_match_upstream",
    "attribute": _GENERATED + "test_attribute_get_set_matches_upstream",
    "child": _GENERATED + "test_generated_accessors_match_upstream_insertions",
}


def add_evidence(rows: list[dict], hand: dict[str, list[str]]) -> None:
    """A generated row is run through every registered class that has it in its MRO; a hand row
    by the scenario files contracts/oxml-evidence.toml cites (scripts/gen_oxml_evidence.py)."""
    unknown = sorted(set(hand) - {r["id"] for r in rows if r["kind"] == "hand"})
    if unknown:
        raise ContractError(
            f"oxml-evidence.toml cites no hand row: {', '.join(unknown)}"
        )
    run = {k for r in rows if r["kind"] == "element" and r["tags"] for k in r["mro"]}
    for row in rows:
        if row["kind"] == "hand":
            row["evidence"] = hand.get(row["id"], [])
            continue
        owner = row["id"] if row["kind"] == "element" else row["id"].rpartition(".")[0]
        row["evidence"] = [GENERATED_TESTS[row["kind"]]] if owner in run else []


HAND_FACTS = ("signature", "setter", "deleter", "value")


def verify_hand_rows(rows: list[dict], expected: dict[str, dict]) -> None:
    """Check every hand member and its observable facts against its live declaration."""
    hand_rows = [r for r in rows if r["kind"] == "hand"]
    hand = {r["id"]: r for r in hand_rows}
    if not expected or len(hand) != len(hand_rows) or set(hand) != set(expected):
        raise ContractError("hand member ids differ from the live declarations")
    for ident, facts in expected.items():
        row = hand[ident]
        if row["member_kind"] != facts["kind"]:
            raise ContractError(f"{ident}: member kind differs")
        for key in HAND_FACTS:
            if (key in row) != (key in facts) or (
                key in facts and row[key] != facts[key]
            ):
                raise ContractError(f"{ident}: {key} differs or is missing")


def verify_element_rows(rows: list[dict], classes: set[type], registered: dict) -> None:
    """Check class rows against live classes, including unregistered base classes."""
    from lxml import etree

    elements = [r for r in rows if r["kind"] == "element"]
    by_id = {r["id"]: r for r in elements}
    if (
        not classes
        or len(by_id) != len(elements)
        or set(by_id) != {qualified(c) for c in classes}
    ):
        raise ContractError("element class ids differ from the live classes")
    for cls in classes:
        ident = qualified(cls)
        facts = {
            "tags": registered.get(cls, []),
            "bases": [qualified(b) for b in cls.__bases__],
            "mro": [
                qualified(k)
                for k in cls.__mro__
                if k.__module__.startswith("pptx.") or k is etree.ElementBase
            ],
        }
        for key, value in facts.items():
            if by_id[ident].get(key) != value:
                raise ContractError(f"{ident}: {key} differs or is missing")


XMLCHEMY_DECLARATIONS = frozenset(
    {
        "OptionalAttribute",
        "RequiredAttribute",
        "ZeroOrOne",
        "ZeroOrMore",
        "OneAndOnlyOne",
        "OneOrMore",
        "ZeroOrOneChoice",
    }
)


def called_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    return func.attr if isinstance(func, ast.Attribute) else None


def source_inventory(modules: dict) -> tuple[set, set]:
    """What the sdist's source says, read without running it: the `(tag, class)` pairs its
    `register_element_cls` calls make and the `(class, property, declaration)` triples its
    class bodies assign from xmlchemy."""
    tags: set[tuple[str, str]] = set()
    declared: set[tuple[str, str, str]] = set()
    for module in modules.values():
        imported = {
            alias.asname or alias.name: f"{node.module}.{alias.name}"
            for node in ast.walk(module.tree)
            if isinstance(node, ast.ImportFrom) and node.module
            for alias in node.names
        }
        for node in module.tree.body:
            if (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Call)
                and called_name(node.value) == "register_element_cls"
            ):
                tag, cls = node.value.args
                if isinstance(tag, ast.Constant) and isinstance(cls, ast.Name):
                    tags.add(
                        (tag.value, imported.get(cls.id, f"{module.name}.{cls.id}"))
                    )
            elif isinstance(node, ast.ClassDef):
                for stmt in node.body:
                    if (
                        isinstance(stmt, (ast.Assign, ast.AnnAssign))
                        and isinstance(stmt.value, ast.Call)
                        and called_name(stmt.value) in XMLCHEMY_DECLARATIONS
                    ):
                        targets = (
                            stmt.targets
                            if isinstance(stmt, ast.Assign)
                            else [stmt.target]
                        )
                        for target in targets:
                            if isinstance(target, ast.Name):
                                declared.add(
                                    (
                                        f"{module.name}.{node.name}",
                                        target.id,
                                        called_name(stmt.value),
                                    )
                                )
    return tags, declared


def verify_inventory(rows: list[dict], inventory: tuple[set, set]) -> None:
    """The ledger holds exactly the tags, classes and xmlchemy declarations the source holds:
    a class or declaration the live discovery missed cannot slip through a ledger built from
    that same discovery."""
    tags, declared = inventory
    live_tags = {
        (tag, row["id"])
        for row in rows
        if row["kind"] == "element"
        for tag in row["tags"]
    }
    live_declared = {
        (*row["id"].rpartition(".")[::2], row["declared_by"])
        for row in rows
        if row["kind"] in ("attribute", "child")
    }
    for label, want, got in (
        ("registered tag", tags, live_tags),
        ("xmlchemy declaration", declared, live_declared),
    ):
        if want != got:
            lost, extra = sorted(want - got), sorted(got - want)
            raise ContractError(
                f"{label}s differ from the source: missing {lost[:5]}, unexpected {extra[:5]}"
            )


def expected_hand_facts(classes: set[type], modules: dict, by_class: dict) -> dict:
    """Independently enumerate declared hand members before emitting any rows."""
    expected = {}
    for cls in classes:
        node = modules[cls.__module__].defs.get(cls.__name__)
        if not isinstance(node, ast.ClassDef):
            raise ContractError(f"no source for element class {qualified(cls)}")
        declared = {getattr(d, "_prop_name", None) for d in by_class.get(cls, [])}
        for name, decl in body_defs(node.body).items():
            if (
                name not in declared
                and isinstance(decl, (ast.FunctionDef, ast.AsyncFunctionDef))
                and vars(cls).get(name) is not None
            ):
                expected[f"{qualified(cls)}.{name}"] = member_facts(cls, name)
    return expected


def build_oxml(src, owners, hand_evidence: dict[str, list[str]]) -> dict:
    from lxml import etree

    modules = load_modules(src)
    registered = registrations()
    by_class = descriptors()
    classes = set(registered)
    for cls in list(classes):
        classes.update(
            k for k in cls.__mro__ if k.__module__.startswith("pptx.") and k is not cls
        )
    rows = []
    hand_facts = expected_hand_facts(classes, modules, by_class)
    inventory = source_inventory(modules)
    simple_types: dict[str, dict] = {}
    for cls in sorted(classes, key=qualified):
        cls_id = qualified(cls)
        module = modules[cls.__module__]
        node = module.defs.get(cls.__name__)
        if not isinstance(node, ast.ClassDef):
            raise ContractError(f"no source for element class {cls_id}")
        members = body_defs(node.body)
        rows.append(
            {
                "id": cls_id,
                "kind": "element",
                "tags": registered.get(cls, []),
                "bases": [qualified(b) for b in cls.__bases__],
                "mro": [
                    qualified(k)
                    for k in cls.__mro__
                    if k.__module__.startswith("pptx.") or k is etree.ElementBase
                ],
                "defined_at": f"{module.rel}:{node.lineno}",
            }
        )
        declared = set()
        for descriptor in by_class.get(cls, []):
            prop = getattr(descriptor, "_prop_name", None)
            decl = members.get(prop)
            if decl is None:
                raise ContractError(f"{cls_id}.{prop}: declaration not found in source")
            declared.add(prop)
            row = descriptor_row(cls, descriptor, f"{module.rel}:{decl.lineno}")
            row["id"] = f"{cls_id}.{prop}"
            rows.append(row)
            if row["kind"] == "attribute":
                st = descriptor._simple_type
                for klass in st.__mro__:
                    if klass.__module__.startswith("pptx."):
                        st_mod = modules[klass.__module__]
                        st_node = st_mod.defs.get(klass.__name__)
                        simple_types[qualified(klass)] = {
                            "bases": [qualified(b) for b in klass.__bases__],
                            "defined_at": f"{st_mod.rel}:{getattr(st_node, 'lineno', 0)}",
                        }
        for name in sorted(members):
            decl = members[name]
            if name in declared or not isinstance(
                decl, (ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                continue
            raw = vars(cls).get(name)
            if raw is None:
                continue
            facts = member_facts(cls, name)
            hand = {
                "id": f"{cls_id}.{name}",
                "kind": "hand",
                "member_kind": facts["kind"],
                "defined_at": f"{module.rel}:{decl.lineno}",
            }
            for key in HAND_FACTS:
                if key in facts:
                    hand[key] = facts[key]
            rows.append(hand)
    verify_inventory(rows, inventory)
    verify_hand_rows(rows, hand_facts)
    verify_element_rows(rows, classes, registered)
    rows.sort(key=lambda r: r["id"])
    assign_owners("oxml", owners["oxml"], rows)
    add_evidence(rows, hand_evidence)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["kind"]] = counts.get(row["kind"], 0) + 1
    return {
        "meta": {
            "upstream": "python-pptx 1.0.2",
            "registered_tags": sum(len(t) for t in registered.values()),
            "counts": dict(sorted(counts.items())),
        },
        "rows": rows,
        "simple_types": dict(sorted(simple_types.items())),
    }
