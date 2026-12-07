#!/usr/bin/env python3
"""An early lint for a binding that rolls its own copy of what the binding kit
(crates/rusty-pptx-py/src/kit) provides. It is NOT the guarantee; it is the fast, readable first
failure, and a spelling it misses is not a hole. The guarantee is in the types and the compiler:

1. a class or a function reaches the extension module only through `kit::register`,
   `kit::register_function` and `kit::register_function_as`, bounded on sealed traits that only
   `#[kit::pyclass]`, `#[kit::pymethods]` and `#[kit::pyfunction]` implement; the raw ways in
   (`PyModuleMethods::add_class`, `add_function`, `add_wrapped`, `add_submodule`, `add`,
   `wrap_pyfunction!`) are clippy `disallowed-methods` (crates/rusty-pptx-py/clippy.toml), allowed
   in `kit/register.rs` alone; the core's `PyInt` is a `disallowed-types`;
2. `tests/kit/test_registry.py` walks the built module and fails on an export the kit did not
   register;
3. pyo3's `multiple-pymethods` is off, so a second raw `#[pymethods]` block on a kit class does not
   compile; `NoRefs` is sealed, so a hand impl does not compile;
   `tests/test_compile_fail.py` plants each of these and expects the error.

There is no waiver list: the kit is the one way to build these, or the kit is what changes.

What this script reads, in every Rust file but the kit's own files and the one test fixture `kit_hooks.rs` (another file under
`kit/`, a nested `kit_hooks.rs`, or any other hook module is checked like any binding). The fixture
is listed with the kit's own files because it is compiled only with `--features test-hooks` and holds
the kit's deliberate native re-entry slot (`__next__`, `Reentry`) that tests the machinery production
bindings must delegate to; it makes no class or function that ships:

* the identifiers `pyclass`, `pymethods` and `pyfunction` anywhere but written exactly
  `kit::pyclass`, `kit::pymethods`, `kit::pyfunction` (or `crate::kit::..`): after raw identifiers
  and the space around `::`, `#` and `[` are gone, a module alias, a path or an attribute under
  `cfg_attr` all name them, and `toolkit::pyclass` is not `kit::pyclass`;
* an alias of the kit (`use .. as kit`), a hand `fn __traverse__` / `__clear__` / `__next__` or a
  `name = "__next__"`-style rename onto one of them, `text_signature`, the `generator already
  executing` text, `Py_EnterRecursiveCall` / `Py_LeaveRecursiveCall`, a `__signature__` by hand, Python
  built from source (`PyModule::from_code`, `Python::run` / `eval`, `"exec"` / `"compile"`: only
  `kit/source.rs` makes any), and a `thread_local!` in a file that also names `RecursionError` (a counter of its own);
* `add_class`, `add_function`, `add_wrapped`, `add_submodule`, `wrap_pyfunction` and a class put on
  a module with `.add` / `.setattr` and `get_type`;
* the core's `PyInt` by path, import, alias or variant, `impl ..NoRefs for`, the `Sealed`
  supertraits, a clippy `allow` of the `disallowed_*` lints, of a lint group or of `warnings`;
* a literal-named argument binder call (`bind_required("Class.method", ["a"], ..)`) for a member
  the ledger has a row for (`kit::bind!`), and `#[gc(skip)]` on a field that names a Python object.

Python, under python/rusty_pptx, read as a syntax tree: a `__signature__` or `__init__` assignment
or `setattr`, `inspect.signature` however imported, and `Class.attr = property(..)`,
`setattr(Class, name, property(..))` or `attr = property(..)` in the class body for an attribute the
ledger records as a property (a mixin-form class has them as `#[kit::mixin]` getters), at any depth; a file that does not parse is a fault.
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
RUST = REPO / "crates" / "rusty-pptx-py" / "src"
PYTHON = REPO / "python" / "rusty_pptx"
LEDGERS = (
    REPO / "contracts" / "public.json",
    REPO / "contracts" / "private-signatures.json",
)

PYTHON_TYPE = re.compile(
    r"\b(Py<|PyAny|PyObject|Bound<|PyIterator|PySet|PyDict|PyList|PyTuple)"
)
BINDER_CALL = re.compile(
    r"\bbind_(?:required|with_defaults|static_with_defaults|static|class)\(\s*\"(?P<name>[A-Za-z_][\w.]*)\""
)
KIT_FILES = frozenset(
    {
        "kit/args.rs",
        "kit/gc.rs",
        "kit/iter.rs",
        "kit/mixin.rs",
        "kit/mod.rs",
        "kit/pins.rs",
        "kit/recursion.rs",
        "kit/register.rs",
        "kit/ret.rs",
        "kit/source.rs",
        "kit/surface.rs",
        "kit/text.rs",
        "kit/typename.rs",
        "kit_hooks.rs",
    }
)


def ledger_rows() -> dict[str, str]:
    rows: dict[str, str] = {}
    for path in LEDGERS:
        if path.exists():
            for row in json.loads(path.read_text("utf-8"))["rows"]:
                rows[row["id"]] = row["kind"]
    return rows


def strip_comments(text: str) -> str:
    text = re.sub(
        r"/\*.*?\*/", lambda m: "\n" * m[0].count("\n"), text, flags=re.DOTALL
    )
    return re.sub(r"//[^\n]*", "", text)


def normalize(text: str) -> str:
    """The source without the spellings that hide a name: raw identifiers, and space inside a path
    or between `#` and `[`."""
    text = re.sub(r"\br#(?=\w)", "", text)
    text = re.sub(r"\s*::\s*", "::", text)
    return re.sub(r"#\s*(!?)\s*\[", r"#\1[", text)


def note(
    found: list[str], rel: pathlib.Path, text: str, offset: int, what: str
) -> None:
    line = text.count("\n", 0, offset) + 1
    found.append(f"{rel}:{line}: {what}")


def named_outside_the_kit(word: str, use: str) -> tuple[str, str, bool]:
    """The identifier alone, so that a module alias, a path, a `use .. as`, a raw identifier or an
    attribute under `cfg_attr` all mention it; only exactly `kit::<word>` is the kit's."""
    return (
        rf"(?<![\w-]){word}(?![\w-]|::)",
        f"raw #[{word}] (qualified, aliased or imported under another name): use {use}",
        True,
    )


def exactly_the_kit(text: str, start: int) -> bool:
    """The identifier at `start` is written `kit::<identifier>`, the `kit` being a whole word that
    no other path segment ends in (`toolkit::`, `a::kit::` are not it; `crate::kit::` is)."""
    before = text[:start]
    return bool(re.search(r"(?:(?<![\w:])|(?<![\w])crate::)kit::$", before))


RUST_RULES = [
    named_outside_the_kit("pyclass", "#[kit::pyclass]"),
    named_outside_the_kit("pymethods", "#[kit::pymethods]"),
    named_outside_the_kit("pyfunction", "#[kit::pyfunction]"),
    (
        r"#!?\[[^\]]*?\b(?:allow|expect)\s*\([^\]]*?\b(?:warnings|clippy::(?:all|style|restriction|pedantic|nursery))\b",
        "clippy allow of a lint group or of warnings: the kit's lints stay on",
        False,
    ),
    (
        r"disallowed_(?:types|methods|macros)",
        "clippy allow of the kit's disallowed_* lints outside the kit",
        False,
    ),
    (
        r"\bSealed\b",
        "the seal of NoRefs named outside the kit: #[derive(NoRefs)] checks the fields",
        False,
    ),
    (
        r"\bfn __(?:traverse|clear)__\b",
        "hand-written __traverse__/__clear__: kit::pyclass generates them",
        False,
    ),
    (
        r"\bfn __next__\b",
        "hand-written __next__: implement kit::iter::Body",
        False,
    ),
    (
        r"\bname\s*=\s*\"__(?:traverse|clear|next)__\"",
        "a function renamed onto the __traverse__/__clear__/__next__ slot: the kit generates them",
        False,
    ),
    (
        r"\btext_signature\b",
        "text_signature: the kit generates it from the ledger",
        False,
    ),
    (
        r"generator already executing",
        "a copy of the generator reentry rule: kit::iter owns it",
        False,
    ),
    (
        r"\bPy_(?:Enter|Leave)RecursiveCall\b",
        "Py_EnterRecursiveCall outside kit::recursion (Reentry, CUnits, RecursionScope)",
        False,
    ),
    (
        r"\b__signature__\b",
        "a __signature__ by hand (a getter on a hand descriptor class): the kit generates signatures from the ledger",
        False,
    ),
    (
        r"\bfrom_code\b|\bPython::(?:run|eval)\b|\.(?:run|eval)\(\s*(?:c\"|&?\w+\s*,\s*(?:Some|None)\b)|\"(?:exec|compile)\"",
        "Python built from source outside kit::source: a function is a #[kit::mixin] member, a probe module or an expression is made by kit::source",
        False,
    ),
    (
        r"\b(?:add_class|add_function|add_wrapped|add_submodule|wrap_pyfunction)\b",
        "a module is filled through kit::register, kit::register_function(_as) and kit::constant",
        False,
    ),
    (
        r"\buse\b[^;]*\bas\s+kit\b",
        "an alias named kit: the kit is crate::kit",
        False,
    ),
    (
        r"\.(?:add|setattr)\([^;]*?\b(?:get_type|type_object)(?:_bound)?\s*::\s*<",
        "a class put on a module by hand: use kit::register",
        False,
    ),
    (
        (
            r"rusty_pptx_core::py::(?:\{[^}]*\bPyInt\b|PyInt\b|\*)|\bpy::PyInt\b"
            r"|\bPyInt::(?:Small|Big|Huge|from_decimal|from_f64_trunc)\b"
        ),
        "the core's PyInt outside kit::text: an int becomes text, or a core int, only through CPython",
        False,
    ),
    (
        r"\bNoRefs\s+as\b",
        "NoRefs imported under another name: #[derive(NoRefs)] checks the fields",
        False,
    ),
    (
        r"\bimpl\b[^{;]*\bNoRefs\s+for\b",
        "impl NoRefs by hand: #[derive(NoRefs)] checks the fields",
        False,
    ),
]


# `re.compile(pattern)` makes a pattern object from a string it is given; it builds no Python code.
# The builtin `compile(source, filename, mode)` does, and takes a tuple of more than one element.
PLAIN_RE_COMPILE = re.compile(
    r'import\("re"\)(?:\s*(?:\?|\.ok\(\)))*\s*\.call_method1\("compile",\s*\(\s*[^(),]*,?\s*\)\s*\)'
)


def rust_violations(src: pathlib.Path, rows: dict[str, str]) -> list[str]:
    found: list[str] = []
    suffixes = {".".join(i.rsplit(".", 2)[-2:]) for i in rows if i.count(".") >= 2}
    for path in sorted(src.rglob("*.rs")):
        rel = path.relative_to(src)
        if rel.as_posix() in KIT_FILES:
            continue
        text = normalize(strip_comments(path.read_text("utf-8")))
        text = PLAIN_RE_COMPILE.sub(lambda m: " " * len(m[0]), text)
        for pattern, message, kit_ok in RUST_RULES:
            for match in re.finditer(pattern, text):
                if kit_ok and exactly_the_kit(text, match.start()):
                    continue
                note(found, rel, text, match.start(), message)
        if re.search(r"\bthread_local!", text) and (
            counter := re.search(r"\bPyRecursionError\b|\bRecursionError\b", text)
        ):
            note(
                found,
                rel,
                text,
                counter.start(),
                "a recursion counter of its own (thread_local! beside RecursionError): use kit::recursion",
            )
        for match in BINDER_CALL.finditer(text):
            qualified = match["name"]
            tail = ".".join(qualified.rsplit(".", 2)[-2:])
            if tail in suffixes:
                note(
                    found,
                    rel,
                    text,
                    match.start(),
                    f"binder call for ledger row {qualified}: use kit::bind!",
                )
        for match in re.finditer(
            r"#\[gc\(skip\)\]\s*(?:pub(?:\([a-z]+\))? )?\w+\s*:\s*([^,\n]+)", text
        ):
            if PYTHON_TYPE.search(match[1]):
                note(
                    found,
                    rel,
                    text,
                    match.start(),
                    f"#[gc(skip)] on a field that names a Python object: {match[1].strip()}",
                )
    return found


def dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{dotted(node.value)}.{node.attr}"
    return ""


def is_property(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Call) and dotted(node.func) in (
        "property",
        "builtins.property",
    )


def python_violations(package: pathlib.Path, rows: dict[str, str]) -> list[str]:
    found: list[str] = []
    properties = {
        ".".join(i.rsplit(".", 2)[-2:])
        for i, kind in rows.items()
        if kind in ("property-ro", "property-rw") and i.count(".") >= 2
    }
    for path in sorted(package.rglob("*.py")):
        rel = path.relative_to(package.parent.parent)
        try:
            tree = ast.parse(path.read_text("utf-8"), str(path))
        except SyntaxError as error:
            found.append(f"{rel}:{error.lineno or 0}: does not parse: {error.msg}")
            continue
        for node in ast.walk(tree):
            where = f"{rel}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.ClassDef):
                for statement in node.body:
                    if not isinstance(statement, ast.Assign) or not is_property(
                        statement.value
                    ):
                        continue
                    for target in statement.targets:
                        if (
                            isinstance(target, ast.Name)
                            and f"{node.name}.{target.id}" in properties
                        ):
                            found.append(
                                f"{rel}:{statement.lineno}: {node.name}.{target.id} is a property in the ledger; #[getter] of a pyclass or #[kit::mixin] makes it one"
                            )
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                for target in targets:
                    if not isinstance(target, ast.Attribute):
                        continue
                    owner = dotted(target.value)
                    if target.attr == "__init__":
                        found.append(
                            f"{where}: __init__ is exposed by #[kit::pymethods]"
                        )
                    elif target.attr == "__signature__":
                        found.append(
                            f"{where}: a signature is generated from the ledger"
                        )
                    elif (
                        is_property(getattr(node, "value", None))
                        and f"{owner}.{target.attr}" in properties
                    ):
                        found.append(
                            f"{where}: {owner}.{target.attr} is a property in the ledger; #[getter] makes it one"
                        )
            elif isinstance(node, ast.Call):
                name = dotted(node.func)
                if name in ("setattr", "builtins.setattr") and len(node.args) == 3:
                    owner = dotted(node.args[0])
                    attr = node.args[1]
                    literal = attr.value if isinstance(attr, ast.Constant) else None
                    if literal == "__init__":
                        found.append(
                            f"{where}: __init__ is exposed by #[kit::pymethods]"
                        )
                    elif literal == "__signature__":
                        found.append(
                            f"{where}: a signature is generated from the ledger"
                        )
                    elif is_property(node.args[2]) and (
                        literal is None or f"{owner}.{literal}" in properties
                    ):
                        found.append(
                            f"{where}: a property set by hand on {owner or 'a class'}; #[getter] makes it one"
                        )
                elif name.rsplit(".", 1)[-1] == "signature":
                    found.append(f"{where}: a signature is generated from the ledger")
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module == "inspect"
                and any(alias.name == "signature" for alias in node.names)
            ) or (
                isinstance(node, ast.Attribute)
                and node.attr == "__signature__"
                and not isinstance(getattr(node, "ctx", None), ast.Store)
            ):
                found.append(f"{where}: a signature is generated from the ledger")
    return found


def violations(
    src: pathlib.Path = RUST,
    package: pathlib.Path = PYTHON,
    rows: dict[str, str] | None = None,
) -> list[str]:
    rows = ledger_rows() if rows is None else rows
    return rust_violations(src, rows) + python_violations(package, rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--src", type=pathlib.Path, default=RUST)
    ap.add_argument("--package", type=pathlib.Path, default=PYTHON)
    args = ap.parse_args(argv)
    found = violations(args.src, args.package)
    for line in found:
        print(line, file=sys.stderr)
    if found:
        print(
            f"{len(found)} hand-rolled equivalent(s) of the binding kit; use crate::kit "
            "(there is no waiver list)",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
