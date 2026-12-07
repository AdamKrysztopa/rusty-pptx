#!/usr/bin/env python3
"""Fail on any function definition in the thin declaration modules under python/rusty_pptx.

Declarations may hold only imports, class statements, base lists and attribute
assignments, and no lambda or `<ABC>.register(...)`: a stand-in inherits the real ABC. Verbatim copies of upstream value types are listed in
contracts/value-type-copies.txt (one path relative to the package, `#` comments allowed).
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
PACKAGE = REPO / "python" / "rusty_pptx"
ALLOWLIST = REPO / "contracts" / "value-type-copies.txt"
PARTIAL_RE = re.compile(r"^(\S+)\s+#\s*partial:\s*(.+)$")


def parse_allowlist(path: pathlib.Path) -> tuple[set[str], dict[str, set[str]]]:
    """Return (whole_file_copies, {partial_rel: {copied_top_level_names}})."""
    if not path.exists():
        return set(), {}
    whole: set[str] = set()
    partials: dict[str, set[str]] = {}
    for raw in path.read_text("utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = PARTIAL_RE.match(stripped)
        if match:
            names = {n.strip() for n in match.group(2).split(",") if n.strip()}
            partials[match.group(1)] = names
            continue
        rel = stripped.split("#")[0].strip()
        if rel:
            whole.add(rel)
    return whole, partials


def allowed(path: pathlib.Path) -> set[str]:
    whole, partials = parse_allowlist(path)
    return whole | set(partials)


def _walk_nodes(
    package: pathlib.Path,
    source: pathlib.Path,
    roots: list[ast.AST],
    copied_names: set[str],
) -> list[str]:
    found: list[str] = []
    for root in roots:
        for node in ast.walk(root):
            where = f"{source.relative_to(package.parent.parent)}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append(f"{where}: def {node.name}")
            elif isinstance(node, ast.Lambda):
                found.append(f"{where}: lambda")
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "register"
            ):
                found.append(f"{where}: register()")
            elif (
                copied_names
                and isinstance(node, ast.Name)
                and isinstance(node.ctx, (ast.Store, ast.Del))
                and node.id in copied_names
            ):
                found.append(f"{where}: rebinding of copied {node.id}")
            elif (
                copied_names
                and isinstance(node, ast.alias)
                and (node.asname or node.name.split(".")[0]) in copied_names
            ):
                found.append(f"{where}: import binds copied {node.asname or node.name}")
            elif (
                copied_names
                and isinstance(node, ast.ExceptHandler)
                and node.name in copied_names
            ):
                found.append(f"{where}: except binds copied {node.name}")
            elif copied_names and isinstance(
                node, (ast.Assign, ast.AnnAssign, ast.AugAssign)
            ):
                targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                for target in targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id in copied_names
                    ):
                        found.append(
                            f"{where}: mutation of copied {target.value.id}.{target.attr}"
                        )
    return found


def violations(
    package: pathlib.Path,
    allowlist: set[str],
    partials: dict[str, set[str]] | None = None,
) -> list[str]:
    partials = partials or {}
    found: list[str] = []
    for source in sorted(package.rglob("*.py")):
        rel = source.relative_to(package).as_posix()
        if rel in allowlist and rel not in partials:
            continue
        tree = ast.parse(source.read_text("utf-8"), filename=str(source))
        if rel in partials:
            copied = partials[rel]
            for name in sorted(copied):
                defined = [
                    stmt
                    for stmt in tree.body
                    if isinstance(
                        stmt, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                    )
                    and stmt.name == name
                ]
                if len(defined) != 1:
                    found.append(
                        f"{rel}: copied {name} is defined {len(defined)} times, not once"
                    )
            roots = [
                stmt
                for stmt in tree.body
                if not (
                    isinstance(
                        stmt, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                    )
                    and stmt.name in copied
                )
            ]
            found.extend(_walk_nodes(package, source, roots, copied))
        else:
            found.extend(_walk_nodes(package, source, [tree], set()))
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--package", type=pathlib.Path, default=PACKAGE)
    ap.add_argument("--allowlist", type=pathlib.Path, default=ALLOWLIST)
    args = ap.parse_args(argv)
    whole, partials = parse_allowlist(args.allowlist)
    found = violations(args.package, whole, partials)
    for line in found:
        print(line, file=sys.stderr)
    if found:
        print(
            f"{len(found)} def, lambda or register() in declaration modules; native code owns "
            "behaviour and a stand-in inherits its ABC (`class X(_native._X, numbers.Rational)`), "
            "or list a verbatim value-type copy in contracts/value-type-copies.txt",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
