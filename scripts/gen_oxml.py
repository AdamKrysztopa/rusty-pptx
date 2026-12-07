#!/usr/bin/env python3
"""Generate crates/rusty-pptx-core/src/oxml/schema_generated.rs from contracts/oxml.json.

    gen_oxml.py           write the file
    gen_oxml.py --check   exit 1 when the committed file differs from what would be written

Per element class the output holds its MRO, registered tags, child declarations
(cardinality, tag, successors, choice members), attribute declarations (simple type,
default, required), the members upstream defines by hand (dispatch goes to
oxml/overrides.rs), and one Rust function per generated upstream member. The
`BaseXmlEnum` tables for enum-typed attributes are read from the installed python-pptx.
Any declaration the generator does not recognise fails the run.
"""

from __future__ import annotations

import argparse
import importlib
import json
import pathlib
import re
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
LEDGER = REPO / "contracts" / "oxml.json"
OUT = REPO / "crates" / "rusty-pptx-core" / "src" / "oxml" / "schema_generated.rs"
ST_PREFIX = "pptx.oxml.simpletypes."
ENUM_PREFIX = "pptx.enum."
CARDINALITIES = {
    "ZeroOrOne",
    "ZeroOrMore",
    "OneOrMore",
    "OneAndOnlyOne",
    "ZeroOrOneChoice",
}
ATTR_KINDS = {"OptionalAttribute", "RequiredAttribute"}
KEYWORDS = {
    "as",
    "break",
    "const",
    "continue",
    "dyn",
    "else",
    "enum",
    "extern",
    "false",
    "fn",
    "for",
    "if",
    "impl",
    "in",
    "let",
    "loop",
    "match",
    "mod",
    "move",
    "mut",
    "pub",
    "ref",
    "return",
    "static",
    "struct",
    "trait",
    "true",
    "type",
    "unsafe",
    "use",
    "where",
    "while",
    "async",
    "await",
    "abstract",
    "become",
    "box",
    "do",
    "final",
    "macro",
    "override",
    "priv",
    "typeof",
    "unsized",
    "virtual",
    "yield",
    "try",
}
UNRAWABLE = {"self", "Self", "super", "crate", "_"}
SIMPLETYPES_RS = REPO / "crates" / "rusty-pptx-core" / "src" / "oxml" / "simpletypes.rs"


def st_variants() -> set[str]:
    """Variants of the Rust `SimpleType` enum: the simple types the engine implements."""
    src = SIMPLETYPES_RS.read_text("utf-8")
    body = src[src.index("pub enum SimpleType {") :].split("}", 1)[0]
    return {m for m in re.findall(r"^\s+(\w+),", body, re.MULTILINE)}


class GenError(Exception):
    pass


def rs_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def ident(name: str) -> str:
    if name in UNRAWABLE:
        raise GenError(f"member name {name!r} cannot be a Rust identifier")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise GenError(f"member name {name!r} is not an identifier")
    return f"r#{name}" if name in KEYWORDS else name


def const_name(cls_id: str) -> str:
    return re.sub(r"[^A-Z0-9]", "_", cls_id.rsplit(".", 1)[1].upper())


def module_name(cls_id: str) -> str:
    short = cls_id.rsplit(".", 1)[1]
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", short).lower()
    return ident(re.sub(r"_+", "_", snake).strip("_") or "base")


def simple_type(path: str, enums: dict) -> str:
    if path.startswith(ST_PREFIX):
        name = path[len(ST_PREFIX) :]
        variant = name.removeprefix("ST_")
        if variant in st_variants():
            return f"S::{variant}"
        raise GenError(f"unrecognised simple type {path}")
    if path.startswith(ENUM_PREFIX):
        enums[path] = None
        return f"S::Enum(&{enum_const(path)})"
    raise GenError(f"unrecognised simple type {path}")


def enum_const(path: str) -> str:
    return "ENUM_" + path.rsplit(".", 1)[1]


def default_expr(row: dict, enums: dict) -> str:
    if "default" not in row:
        if row["declared_by"] == "RequiredAttribute":
            return "Default::None"
        raise GenError(f"{row['id']}: optional attribute without a default")
    d = row["default"]
    if d is None:
        return "Default::None"
    if isinstance(d, bool):
        return f"Default::Bool({str(d).lower()})"
    if isinstance(d, int):
        return f"Default::Int({d})"
    if isinstance(d, str):
        return f"Default::Str({rs_str(d)})"
    if isinstance(d, dict) and set(d) == {"float"}:
        v = float(d["float"])
        return f"Default::Float({v!r})"
    if (
        isinstance(d, dict)
        and set(d) == {"int", "type"}
        and d["type"] == "pptx.util.Emu"
    ):
        return f"Default::Emu({d['int']})"
    if isinstance(d, dict) and set(d) == {"enum", "member"}:
        enums[d["enum"]] = None
        return f"Default::Enum(&{enum_const(d['enum'])}, {rs_str(d['member'])})"
    raise GenError(f"{row['id']}: unrecognised default {d!r}")


def enum_table(path: str) -> str:
    mod, name = path.rsplit(".", 1)
    cls = getattr(importlib.import_module(mod), name)
    members = []
    for m in cls:
        xml = getattr(m, "xml_value", None)
        xml_rs = f"Some({rs_str(xml)})" if xml else "None"
        members.append(
            f"        EnumMember {{ name: {rs_str(m.name)}, value: {int(m.value)}, xml: {xml_rs} }},"
        )
    return (
        f"pub static {enum_const(path)}: XmlEnum = XmlEnum {{\n    name: {rs_str(cls.__name__)},\n"
        f"    members: &[\n" + "\n".join(members) + "\n    ],\n};\n"
    )


def child_ops(row: dict) -> dict[str, str]:
    """Generated upstream member name -> operation, for one child declaration."""
    prop = row["id"].rsplit(".", 1)[1]
    card = row["cardinality"]
    if card == "ZeroOrOneChoice":
        ops = {prop: "Group", f"_remove_{prop}": "RemoveGroup"}
        for tag in row["choices"]:
            local = tag.split(":", 1)[1]
            ops.update(
                {
                    local: f"ChoiceGet({rs_str(tag)})",
                    f"_new_{local}": f"New({rs_str(tag)})",
                    f"_insert_{local}": f"Insert({rs_str(tag)})",
                    f"_add_{local}": f"Add({rs_str(tag)})",
                    f"get_or_change_to_{local}": f"GetOrChangeTo({rs_str(tag)})",
                }
            )
        return ops
    tag = rs_str(row["tag"])
    return {
        prop: "Get" if card != "OneAndOnlyOne" else "GetRequired",
        f"{prop}_lst": "List",
        f"_new_{prop}": f"New({tag})",
        f"_insert_{prop}": f"Insert({tag})",
        f"_add_{prop}": f"Add({tag})",
        f"get_or_add_{prop}": "GetOrAdd",
        f"_remove_{prop}": "Remove",
        f"add_{prop}": "PublicAdd",
    }


SIGNATURES = {
    "Get": (
        "doc: &Document, el: NodeId",
        "Result<Option<NodeId>>",
        "engine::get_child(doc, el, CLS, {m})",
    ),
    "ChoiceGet": (
        "doc: &Document, el: NodeId",
        "Result<Option<NodeId>>",
        "engine::get_child(doc, el, CLS, {m})",
    ),
    "Group": (
        "doc: &Document, el: NodeId",
        "Result<Option<NodeId>>",
        "engine::get_child(doc, el, CLS, {m})",
    ),
    "GetRequired": (
        "doc: &Document, el: NodeId",
        "Result<NodeId>",
        "engine::get_required(doc, el, CLS, {m})",
    ),
    "List": (
        "doc: &Document, el: NodeId",
        "Result<Vec<NodeId>>",
        "engine::list(doc, el, CLS, {m})",
    ),
    "New": (
        "doc: &mut Document, el: NodeId",
        "Result<NodeId>",
        "engine::new_child(doc, el, CLS, {m})",
    ),
    "Insert": (
        "doc: &mut Document, el: NodeId, child: NodeId",
        "Result<NodeId>",
        "engine::insert(doc, el, CLS, {m}, child)",
    ),
    "Add": (
        "doc: &mut Document, el: NodeId, attrs: &[(&str, PyVal)]",
        "Result<NodeId>",
        "engine::add(doc, el, CLS, {m}, attrs)",
    ),
    "GetOrAdd": (
        "doc: &mut Document, el: NodeId",
        "Result<NodeId>",
        "engine::get_or_add(doc, el, CLS, {m})",
    ),
    "GetOrChangeTo": (
        "doc: &mut Document, el: NodeId",
        "Result<NodeId>",
        "engine::get_or_change_to(doc, el, CLS, {m})",
    ),
    "PublicAdd": (
        "doc: &mut Document, el: NodeId",
        "Result<NodeId>",
        "engine::public_add(doc, el, CLS, {m})",
    ),
    "Remove": (
        "doc: &mut Document, el: NodeId",
        "Result<()>",
        "engine::remove(doc, el, CLS, {m})",
    ),
    "RemoveGroup": (
        "doc: &mut Document, el: NodeId",
        "Result<()>",
        "engine::remove(doc, el, CLS, {m})",
    ),
}


def generate(data: dict | None = None) -> str:
    if data is None:
        data = json.loads(LEDGER.read_text("utf-8"))
    if data["meta"]["upstream"] != "python-pptx 1.0.2":
        raise GenError(f"ledger is for {data['meta']['upstream']}")
    rows = data["rows"]
    classes = [r for r in rows if r["kind"] == "element"]
    index = {c["id"]: i for i, c in enumerate(classes)}
    decls: dict[str, list[dict]] = {c["id"]: [] for c in classes}
    hand: dict[str, list[dict]] = {c["id"]: [] for c in classes}
    for r in rows:
        kind = r["kind"]
        if kind == "element":
            continue
        owner = r["id"].rsplit(".", 1)[0]
        if owner not in decls:
            raise GenError(f"{r['id']}: declared on an unknown element class")
        if kind == "hand":
            hand[owner].append(r)
        elif kind == "child":
            if (
                r["declared_by"] not in CARDINALITIES
                or r["cardinality"] != r["declared_by"]
            ):
                raise GenError(
                    f"{r['id']}: unrecognised child declaration {r['declared_by']}"
                )
            decls[owner].append(r)
        elif kind == "attribute":
            if r["declared_by"] not in ATTR_KINDS:
                raise GenError(
                    f"{r['id']}: unrecognised attribute declaration {r['declared_by']}"
                )
            decls[owner].append(r)
        else:
            raise GenError(f"{r['id']}: unrecognised row kind {kind}")

    enums: dict[str, None] = {}
    class_src, modules, tags = [], [], []
    for c in classes:
        cid = c["id"]
        mro = [index[m] for m in c["mro"] if m in index]
        unknown = [
            m for m in c["mro"] if m not in index and m != "lxml.etree.ElementBase"
        ]
        if unknown or c["mro"][0] != cid:
            raise GenError(f"{cid}: unrecognised MRO {c['mro']}")
        for t in c["tags"]:
            tags.append((t, index[cid]))
        children, attrs, funcs, members = [], [], [], set()
        for r in sorted(
            decls[cid], key=lambda r: r["defined_at"].rsplit(":", 1)[1].zfill(6)
        ):
            prop = r["id"].rsplit(".", 1)[1]
            gen = sorted(r["generated"])
            if r["kind"] == "child":
                ops = child_ops(r)
                extra = [g for g in gen if g not in ops]
                if extra:
                    raise GenError(f"{r['id']}: unrecognised generated members {extra}")
                card = r["cardinality"]
                tag = rs_str(r.get("tag", ""))
                succ = ", ".join(rs_str(s) for s in r["successors"])
                choices = ", ".join(rs_str(s) for s in r.get("choices", []))
                gen_rs = ", ".join(f"({rs_str(g)}, Op::{ops[g]})" for g in gen)
                children.append(
                    f"            ChildDecl {{ prop: {rs_str(prop)}, card: Card::{card}, tag: {tag}, "
                    f"successors: &[{succ}], choices: &[{choices}], members: &[{gen_rs}] }},"
                )
                for g in gen:
                    args, ret, body = SIGNATURES[ops[g].split("(")[0]]
                    funcs.append((g, args, ret, body.format(m=rs_str(g))))
            else:
                if gen != [prop]:
                    raise GenError(f"{r['id']}: unrecognised generated members {gen}")
                st = simple_type(r["simple_type"], enums)
                required = r["declared_by"] == "RequiredAttribute"
                if required != bool(r["required"]):
                    raise GenError(
                        f"{r['id']}: required flag disagrees with its declaration"
                    )
                default = default_expr(r, enums)
                attrs.append(
                    f"            AttrDecl {{ prop: {rs_str(prop)}, attr: {rs_str(r['attribute'])}, st: {st}, "
                    f"required: {str(required).lower()}, default: {default} }},"
                )
                funcs.append(
                    (
                        prop,
                        "doc: &Document, el: NodeId",
                        "Result<PyVal>",
                        f"engine::get_attr(doc, el, CLS, {rs_str(prop)})",
                    )
                )
                funcs.append(
                    (
                        f"set_{prop}",
                        "doc: &mut Document, el: NodeId, value: &PyVal",
                        "Result<()>",
                        f"engine::set_attr(doc, el, CLS, {rs_str(prop)}, value)",
                    )
                )
        names = [f[0] for f in funcs]
        dup = {n for n in names if names.count(n) > 1}
        if dup:
            raise GenError(f"{cid}: generated names collide: {sorted(dup)}")
        members.update(names)
        hand_rs = ", ".join(
            rs_str(h["id"].rsplit(".", 1)[1])
            for h in sorted(hand[cid], key=lambda h: h["id"])
        )
        hand_owners = ", ".join(
            rs_str(h["owner"]) for h in sorted(hand[cid], key=lambda h: h["id"])
        )
        mod, name = cid.rsplit(".", 1)
        class_src.append(
            f"    ElementClass {{\n        name: {rs_str(name)},\n        module: {rs_str(mod)},\n"
            f"        mro: &[{', '.join(map(str, mro))}],\n"
            f"        tags: &[{', '.join(rs_str(t) for t in c['tags'])}],\n"
            f"        children: &[\n"
            + "\n".join(children)
            + ("\n" if children else "")
            + "        ],\n"
            "        attrs: &[\n"
            + "\n".join(attrs)
            + ("\n" if attrs else "")
            + "        ],\n"
            f"        hand: &[{hand_rs}],\n        hand_owners: &[{hand_owners}],\n    }},"
        )
        if funcs:
            body = [
                f"/// `{cid}`.",
                f"pub mod {module_name(cid)} {{",
                "    use super::*;",
                "",
                f"    const CLS: usize = {const_name(cid)};",
            ]
            for fname, args, ret, call in funcs:
                body += [
                    "",
                    f"    pub fn {ident(fname)}({args}) -> {ret} {{",
                    f"        {call}",
                    "    }",
                ]
            body.append("}")
            modules.append("\n".join(body))

    consts = [
        f"pub const {const_name(c['id'])}: usize = {i};" for i, c in enumerate(classes)
    ]
    if len(set(consts)) != len(consts) or len(
        {const_name(c["id"]) for c in classes}
    ) != len(classes):
        raise GenError("class constant names collide")
    mods = [module_name(c["id"]) for c in classes]
    if len(set(mods)) != len(mods):
        raise GenError("class module names collide")
    tags.sort()
    seen = set()
    for t, _ in tags:
        if t in seen:
            raise GenError(f"tag {t} registered twice")
        seen.add(t)
    head = (
        "// @generated by scripts/gen_oxml.py from contracts/oxml.json (python-pptx 1.0.2); do not edit.\n"
        "// Regenerate with `uv run python scripts/gen_oxml.py`; CI runs it with `--check`.\n"
        "#![allow(non_snake_case, clippy::approx_constant)]\n\n"
        "use super::engine;\n"
        "use super::pyval::{EnumMember, PyVal, XmlEnum};\n"
        "use super::simpletypes::SimpleType as S;\n"
        "use super::{AttrDecl, Card, ChildDecl, Default, ElementClass, Op};\n"
        "use crate::error::Result;\n"
        "use crate::xml::{Document, NodeId};\n"
    )
    out = [head]
    out += [enum_table(p) for p in sorted(enums)]
    out.append(
        "/// Every enumeration an attribute uses.\npub static ENUMS: &[&XmlEnum] = &["
        + ", ".join(f"&{enum_const(p)}" for p in sorted(enums))
        + "];\n"
    )
    out.append("\n".join(consts) + "\n")
    out.append(
        "pub static CLASSES: &[ElementClass] = &[\n" + "\n".join(class_src) + "\n];\n"
    )
    out.append(
        "/// Registered `prefix:local` tags, sorted, with the element class each constructs.\n"
        "pub static TAGS: &[(&str, usize)] = &[\n"
        + "\n".join(f"    ({rs_str(t)}, {i})," for t, i in tags)
        + "\n];\n"
    )
    out += [m + "\n" for m in modules]
    return rustfmt("\n".join(out))


def rustfmt(src: str) -> str:
    proc = subprocess.run(
        ["rustfmt", "--edition", "2024", "--emit", "stdout"],
        check=False,
        input=src,
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    if proc.returncode != 0:
        raise GenError(f"rustfmt failed:\n{proc.stderr[:2000]}")
    return proc.stdout


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    try:
        src = generate()
    except GenError as e:
        print(f"gen_oxml: {e}", file=sys.stderr)
        return 2
    if args.check:
        current = OUT.read_text("utf-8") if OUT.exists() else ""
        if current != src:
            print(
                f"gen_oxml: {OUT.relative_to(REPO)} is stale; run scripts/gen_oxml.py",
                file=sys.stderr,
            )
            return 1
        return 0
    OUT.write_text(src, "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
