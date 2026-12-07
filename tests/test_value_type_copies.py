"""The value types under python/rusty_pptx listed in contracts/value-type-copies.txt are verbatim
copies of the pinned python-pptx sdist, with only `pptx` imports rewritten to `rusty_pptx`.

A whole-module copy must equal the rewritten upstream module. A patched copy names, beside its
path, the one import it takes from another module. A partial copy (a module that will
also hold thin declarations) must keep upstream's module docstring, and every top-level class or
function holding a `def` must equal upstream's definition of the same name.
"""

from __future__ import annotations

import ast
import pathlib
import re
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
PACKAGE = REPO / "python" / "rusty_pptx"
sys.path.insert(0, str(REPO / "scripts"))

from contracts_gen.common import upstream_source
from gen_enums import rewrite_imports

PARTIAL = {"dml/color.py", "chart/category.py", "oxml/ns.py", "oxml/xmlchemy.py"}
PATCH = re.compile(r"^(\S+)\s+# patch: (\w+) -> (\w+) \(DIV-\d{3}\)$")


def listed() -> list[str]:
    lines = (
        (REPO / "contracts" / "value-type-copies.txt").read_text("utf-8").splitlines()
    )
    return [line.split("#")[0].strip() for line in lines if line.split("#")[0].strip()]


def patched() -> dict[str, tuple[str, str]]:
    lines = (
        (REPO / "contracts" / "value-type-copies.txt").read_text("utf-8").splitlines()
    )
    found = (PATCH.match(line) for line in lines)
    return {m[1]: (m[2], m[3]) for m in found if m}


def patch_problem(ours: str, theirs: str, old: str, new: str) -> str | None:
    """Why `ours` is not `theirs` with `from <old> import` read from `<new>`, on one line."""
    want = theirs.splitlines(keepends=True)
    hits = [i for i, line in enumerate(want) if line.startswith(f"from {old} import ")]
    if len(hits) != 1:
        return f"upstream imports from {old} on {len(hits)} lines"
    want[hits[0]] = want[hits[0]].replace(f"from {old} ", f"from {new} ", 1)
    return None if ours == "".join(want) else "differs beyond its declared patch"


@pytest.fixture(scope="module")
def upstream():
    with upstream_source() as src:
        yield {rel: (src / "pptx" / rel).read_text("utf-8") for rel in listed()}


def holds_def(node: ast.AST) -> bool:
    return any(
        isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) for n in ast.walk(node)
    )


def definitions(text: str) -> dict[str, str]:
    tree = ast.parse(text)
    return {
        node.name: ast.get_source_segment(text, node)
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef))
        and holds_def(node)
        and not node.decorator_list
    }


def test_listed_copies_cover_the_value_types():
    assert set(listed()) == {
        "util.py",
        "exc.py",
        "enum/__init__.py",
        "enum/action.py",
        "enum/base.py",
        "enum/chart.py",
        "enum/dml.py",
        "enum/lang.py",
        "enum/shapes.py",
        "enum/text.py",
        "opc/packuri.py",
        "opc/shared.py",
        "dml/color.py",
        "chart/category.py",
        "oxml/ns.py",
        "oxml/xmlchemy.py",
        "oxml/simpletypes.py",
        "opc/constants.py",
        "opc/spec.py",
        "types.py",
    }
    assert patched() == {"types.py": ("typing_extensions", "typing")}


@pytest.mark.parametrize("rel", sorted(set(listed()) - PARTIAL - set(patched())))
def test_whole_module_copy_is_verbatim(rel, upstream):
    assert (PACKAGE / rel).read_text("utf-8") == rewrite_imports(upstream[rel])


@pytest.mark.parametrize("rel", sorted(patched()))
def test_patched_copy_differs_only_by_its_declared_patch(rel, upstream):
    ours = (PACKAGE / rel).read_text("utf-8")
    theirs = rewrite_imports(upstream[rel])
    assert patch_problem(ours, theirs, *patched()[rel]) is None


def test_the_patched_copy_check_sees_every_other_difference():
    theirs = "from a import X\nfrom b import Y\n\nclass C(X):\n    pass\n"
    good = theirs.replace("from a ", "from c ")
    assert patch_problem(good, theirs, "a", "c") is None
    for bad in (
        theirs,
        good.replace("pass", "..."),
        good.replace("from b ", "from c "),
        good + "\n",
    ):
        assert patch_problem(bad, theirs, "a", "c") is not None
    assert patch_problem(good, theirs, "nothing", "c") is not None


def top_level_assignments(text: str) -> dict[str, str]:
    tree = ast.parse(text)
    out: dict[str, str] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            out[node.targets[0].id] = ast.get_source_segment(text, node)
    return out


@pytest.mark.parametrize("rel", sorted(PARTIAL))
def test_partial_copy_keeps_upstream_definitions(rel, upstream):
    import check_declarations

    ours = (PACKAGE / rel).read_text("utf-8")
    theirs = rewrite_imports(upstream[rel])
    assert ast.get_docstring(ast.parse(ours)) == ast.get_docstring(ast.parse(theirs))
    want = definitions(theirs)
    got = definitions(ours)
    assert got, f"{rel} holds no copied definition"
    for name, source in got.items():
        assert source == want.get(name), f"{rel}: {name} differs from upstream"
    want_assigns = top_level_assignments(theirs)
    got_assigns = top_level_assignments(ours)
    for name, source in got_assigns.items():
        if name in want_assigns:
            assert source == want_assigns[name], (
                f"{rel}: assignment {name} differs from upstream"
            )
    whole, partials = check_declarations.parse_allowlist(
        REPO / "contracts" / "value-type-copies.txt"
    )
    assert set(partials) == PARTIAL
    assert set(partials[rel]) == set(got)
    assert check_declarations.violations(PACKAGE, whole, partials) == []


def test_enum_copies_are_current():
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "gen_enums.py"), "--check"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr


def test_an_explicit_file_list_still_honours_the_ruff_excludes():
    paths = [str(PACKAGE / name) for name in listed() if (PACKAGE / name).is_file()]
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--select",
            "ALL",
            "--no-cache",
            *paths,
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout
    assert "No Python files found" in done.stderr, done.stderr


def test_python_nsmap_matches_native_table():
    from rusty_pptx.oxml.ns import _nsmap, nsuri, pfxmap, qn

    ns_rs = (REPO / "crates" / "rusty-pptx-core" / "src" / "xml" / "ns.rs").read_text(
        "utf-8"
    )
    block = ns_rs.split("pub const NSMAP: &[(&str, &str)] = &[", 1)[1].split("];", 1)[0]
    native_items = re.findall(r'\(\s*"([^"]+)",\s*"([^"]+)",?\s*\)', block)
    assert native_items, (
        "failed to parse NSMAP from crates/rusty-pptx-core/src/xml/ns.rs"
    )
    assert list(_nsmap.items()) == native_items
    assert pfxmap == {uri: pfx for pfx, uri in _nsmap.items()}
    for pfx, uri in _nsmap.items():
        assert nsuri(pfx) == uri
        assert qn(f"{pfx}:probe") == f"{{{uri}}}probe"
