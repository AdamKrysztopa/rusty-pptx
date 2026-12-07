#!/usr/bin/env python3
"""Copy python-pptx 1.0.2's enum modules into python/rusty_pptx/enum and generate the Rust tables.

The Python modules are the pinned sdist's `src/pptx/enum/*.py` with only their import statements
rewritten from `pptx` to `rusty_pptx`. The Rust tables in
crates/rusty-pptx-core/src/enums/generated.rs come from the same enums, loaded from the installed
python-pptx after it is checked byte-equal to the sdist. `--check` regenerates in memory and
fails when a committed file differs.
"""

from __future__ import annotations

import argparse
import ast
import enum
import importlib
import pathlib
import re
import subprocess
import sys

from contracts_gen.common import REPO, upstream_source

PY_ENUM = REPO / "python" / "rusty_pptx" / "enum"
RUST = REPO / "crates" / "rusty-pptx-core" / "src" / "enums" / "generated.rs"
ROOT_IMPORT = re.compile(r"\b(from|import)(\s+)pptx\b")


class GenError(Exception):
    pass


def rewrite_imports(text: str) -> str:
    """`text` with every import of `pptx[...]` importing `rusty_pptx[...]` instead."""
    lines = text.splitlines(keepends=True)
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        elif isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        else:
            continue
        if not any(n == "pptx" or n.startswith("pptx.") for n in names):
            continue
        for i in range(node.lineno - 1, node.end_lineno):
            lines[i] = ROOT_IMPORT.sub(r"\1\2rusty_pptx", lines[i])
    return "".join(lines)


def camel(name: str) -> str:
    return "".join(part[:1].upper() + part[1:].lower() for part in name.split("_"))


def rust_str(value: str) -> str:
    out = []
    for ch in value:
        if ch in '"\\':
            out.append("\\" + ch)
        elif " " <= ch <= "~":
            out.append(ch)
        else:
            out.append(f"\\u{{{ord(ch):x}}}")
    return '"' + "".join(out) + '"'


def enum_classes(module) -> list[type]:
    return [
        obj
        for name, obj in vars(module).items()
        if isinstance(obj, type)
        and issubclass(obj, enum.Enum)
        and obj.__module__ == module.__name__
        and obj.__name__ == name
    ]


def unique_variants(cls: type) -> list[tuple[str, enum.Enum]]:
    out, seen = [], {}
    for member in cls:
        variant = camel(member.name)
        if variant in seen:
            raise GenError(
                f"{cls.__name__}: {member.name} and {seen[variant]} both map to {variant}"
            )
        seen[variant] = member.name
        out.append((variant, member))
    return out


def gen_int_enum(cls: type, module: str, xml: bool) -> list[str]:
    ty = camel(cls.__name__)
    variants = unique_variants(cls)
    for _, member in variants:
        if not -(2**31) <= member.value < 2**31:
            raise GenError(
                f"{cls.__name__}.{member.name} value {member.value} exceeds i32"
            )
    out = [
        f"/// `pptx.enum.{module}.{cls.__name__}`.",
        "#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]",
        "#[repr(u16)]",
        f"pub enum {ty} {{",
        *(f"    {v}," for v, _ in variants),
        "}",
        "",
        f"impl PptxEnum for {ty} {{",
        f"    const CLASS: EnumClass = EnumClass::{ty};",
        "    const MEMBERS: &'static [Self] = &[",
        *(f"        Self::{v}," for v, _ in variants),
        "    ];",
        "",
        "    fn index(self) -> usize {",
        "        self as usize",
        "    }",
        "",
        "    fn name(self) -> &'static str {",
        "        match self {",
        *(f'            Self::{v} => "{m.name}",' for v, m in variants),
        "        }",
        "    }",
        "}",
        "",
        f"impl IntEnum for {ty} {{",
        "    fn value(self) -> i32 {",
        "        match self {",
        *(f"            Self::{v} => {m.value}," for v, m in variants),
        "        }",
        "    }",
        "",
        "    fn from_value(value: i64) -> Option<Self> {",
        "        match value {",
        *(f"            {m.value} => Some(Self::{v})," for v, m in variants),
        "            _ => None,",
        "        }",
        "    }",
        "}",
    ]
    if xml:
        firsts, seen = [], set()
        for v, m in variants:
            if m.xml_value and m.xml_value not in seen:
                seen.add(m.xml_value)
                firsts.append((v, m.xml_value))
        mapped = [(v, m.xml_value) for v, m in variants if m.xml_value]
        out += [
            "",
            f"impl XmlEnum for {ty} {{",
            "    fn xml_value(self) -> Option<&'static str> {",
            "        match self {",
            *(f"            Self::{v} => Some({rust_str(x)})," for v, x in mapped),
        ]
        if len(mapped) < len(variants):
            out.append("            _ => None,")
        out += [
            "        }",
            "    }",
            "",
            "    fn from_xml(xml_value: &str) -> Option<Self> {",
            "        match xml_value {",
            *(f"            {rust_str(x)} => Some(Self::{v})," for v, x in firsts),
            "            _ => None,",
            "        }",
            "    }",
            "}",
        ]
    return out


def gen_prog_id(cls: type, module: str) -> list[str]:
    ty = camel(cls.__name__)
    variants = unique_variants(cls)

    def accessor(name: str, rtype: str, attr: str, render) -> list[str]:
        return [
            f"    pub fn {name}(self) -> {rtype} {{",
            "        match self {",
            *(
                f"            Self::{v} => {render(getattr(m, attr))},"
                for v, m in variants
            ),
            "        }",
            "    }",
        ]

    return [
        f"/// `pptx.enum.{module}.{cls.__name__}`: string-valued, with embedding metadata.",
        "#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]",
        "#[repr(u16)]",
        f"pub enum {ty} {{",
        *(f"    {v}," for v, _ in variants),
        "}",
        "",
        f"impl PptxEnum for {ty} {{",
        f"    const CLASS: EnumClass = EnumClass::{ty};",
        "    const MEMBERS: &'static [Self] = &[",
        *(f"        Self::{v}," for v, _ in variants),
        "    ];",
        "",
        "    fn index(self) -> usize {",
        "        self as usize",
        "    }",
        "",
        "    fn name(self) -> &'static str {",
        "        match self {",
        *(f'            Self::{v} => "{m.name}",' for v, m in variants),
        "        }",
        "    }",
        "}",
        "",
        f"impl {ty} {{",
        *accessor("value", "&'static str", "value", rust_str),
        "",
        "    pub fn from_value(value: &str) -> Option<Self> {",
        "        match value {",
        *(f"            {rust_str(m.value)} => Some(Self::{v})," for v, m in variants),
        "            _ => None,",
        "        }",
        "    }",
        "",
        *accessor("prog_id", "&'static str", "progId", rust_str),
        "",
        *accessor("icon_filename", "&'static str", "icon_filename", rust_str),
        "",
        *accessor("width", "i64", "width", str),
        "",
        *accessor("height", "i64", "height", str),
        "}",
    ]


def generate_rust(modules: list[str]) -> str:
    base = importlib.import_module("pptx.enum.base")
    blocks, classes = [], []
    for module in modules:
        mod = importlib.import_module(f"pptx.enum.{module}")
        for cls in enum_classes(mod):
            classes.append((module, cls))
            if issubclass(cls, base.BaseXmlEnum):
                blocks.append(gen_int_enum(cls, module, xml=True))
            elif issubclass(cls, base.BaseEnum):
                blocks.append(gen_int_enum(cls, module, xml=False))
            elif all(isinstance(m.value, str) for m in cls) and hasattr(cls, "progId"):
                blocks.append(gen_prog_id(cls, module))
            else:
                raise GenError(f"no Rust model for enum {module}.{cls.__name__}")
    names = [camel(cls.__name__) for _, cls in classes]
    if len(set(names)) != len(names):
        raise GenError(f"enum class names collide in Rust: {names}")
    head = [
        "// @generated by scripts/gen_enums.py from python-pptx 1.0.2 src/pptx/enum; do not edit.",
        "",
        "use super::{IntEnum, PptxEnum, XmlEnum};",
        "",
        "/// Every enum class of `pptx.enum`, in module then definition order.",
        "#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]",
        "pub enum EnumClass {",
        *(f"    {n}," for n in names),
        "}",
        "",
        "impl EnumClass {",
        f"    pub const ALL: [EnumClass; {len(names)}] = [",
        *(f"        EnumClass::{n}," for n in names),
        "    ];",
        "",
        "    /// Submodule of `pptx.enum` defining the class.",
        "    pub const fn module(self) -> &'static str {",
        "        match self {",
        *(f'            EnumClass::{camel(c.__name__)} => "{m}",' for m, c in classes),
        "        }",
        "    }",
        "",
        "    pub const fn name(self) -> &'static str {",
        "        match self {",
        *(
            f'            EnumClass::{camel(c.__name__)} => "{c.__name__}",'
            for _, c in classes
        ),
        "        }",
        "    }",
        "",
        "    /// Number of canonical members (aliases excluded), the length of `MEMBERS`.",
        "    pub const fn member_count(self) -> usize {",
        "        match self {",
        *(
            f"            EnumClass::{camel(c.__name__)} => {len(list(c))},"
            for _, c in classes
        ),
        "        }",
        "    }",
        "}",
    ]
    body = []
    for block in blocks:
        body += ["", *block]
    return rustfmt("\n".join(head + body + dispatch_macro(classes, base)) + "\n")


def dispatch_macro(classes: list[tuple[str, type]], base) -> list[str]:
    arms = []
    for _, cls in classes:
        ty = camel(cls.__name__)
        if issubclass(cls, base.BaseXmlEnum):
            arm = "$xml"
        elif issubclass(cls, base.BaseEnum):
            arm = "$int"
        else:
            arm = "$prog"
        arms.append(
            f"            $crate::enums::EnumClass::{ty} => {{ type $T = $crate::enums::{ty}; {arm} }}"
        )
    return [
        "",
        "/// `match` on an `EnumClass` with `$T` bound to its Rust type in the arm for its kind:",
        "/// `xml` for `BaseXmlEnum` classes, `int` for `BaseEnum` classes, `prog_id` for `PROG_ID`.",
        "#[macro_export]",
        "macro_rules! match_enum_class {",
        "    ($class:expr, $T:ident, xml => $xml:expr, int => $int:expr, prog_id => $prog:expr $(,)?) => {",
        "        match $class {",
        *(a + "," for a in arms),
        "        }",
        "    };",
        "}",
    ]


def rustfmt(text: str) -> str:
    """`text` as `cargo fmt` leaves it, so formatting the workspace causes no drift."""
    done = subprocess.run(
        ["rustfmt", "--edition", "2024", "--emit", "stdout"],
        check=False,
        input=text,
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    if done.returncode != 0:
        raise GenError(f"rustfmt failed on the generated tables:\n{done.stderr}")
    return done.stdout


def outputs() -> dict[pathlib.Path, str]:
    files = {}
    with upstream_source() as src:
        enum_dir = src / "pptx" / "enum"
        sources = sorted(enum_dir.glob("*.py"))
        for source in sources:
            files[PY_ENUM / source.name] = rewrite_imports(source.read_text("utf-8"))
        modules = [p.stem for p in sources if p.stem not in ("__init__", "base")]
        files[RUST] = generate_rust(modules)
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="fail on drift, write nothing")
    args = ap.parse_args(argv)
    try:
        files = outputs()
    except GenError as exc:
        print(f"gen_enums: {exc}", file=sys.stderr)
        return 1
    stale = [
        p for p, text in files.items() if not p.exists() or p.read_text("utf-8") != text
    ]
    if args.check:
        for path in stale:
            print(f"stale: {path.relative_to(REPO)}", file=sys.stderr)
        if stale:
            print("run `uv run python scripts/gen_enums.py`", file=sys.stderr)
        return 1 if stale else 0
    for path in stale:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(files[path], "utf-8")
        print(f"wrote {path.relative_to(REPO)}")
    if not stale:
        print("up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
