"""The names the slide operations add to `rusty_pptx.fast`: runtime shape, and a stub that
declares exactly them."""

from __future__ import annotations

import ast
import inspect

import pytest
from rusty_pptx import fast

from tests.fast.fields import ALIASES, BATCH, EDIT_FUNCTIONS, FUNCTIONS
from tests.fast.slide_fields import LINK_DROP_ALIAS, REPORT_TYPES, SLIDE_OPS
from tests.fast.support import REPO

STUB = REPO / "python" / "rusty_pptx" / "fast" / "__init__.pyi"


def op_problems(text: str) -> list[str]:
    module = ast.parse(text)
    problems = []
    declared = sorted(
        n.name
        for n in module.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    )
    if declared != sorted([*FUNCTIONS, "diff", *EDIT_FUNCTIONS, *BATCH, *SLIDE_OPS]):
        problems.append(f"module functions {declared}")
    aliases = [
        ast.unparse(n)
        for n in module.body
        if isinstance(n, ast.Assign)
        or (isinstance(n, ast.AnnAssign) and n.value is not None)
    ]
    shared = [f"{name}: TypeAlias = {value}" for name, value in ALIASES.items()]
    if aliases != [*shared, LINK_DROP_ALIAS]:
        problems.append(f"module aliases {aliases}")
    functions = {n.name: n for n in module.body if isinstance(n, ast.FunctionDef)}
    classes = {n.name: n for n in module.body if isinstance(n, ast.ClassDef)}
    for name, (params, returns) in SLIDE_OPS.items():
        node = functions.get(name)
        if node is None:
            problems.append(f"no {name}")
            continue
        args = node.args
        got = [
            (a.arg, None if a.annotation is None else ast.unparse(a.annotation))
            for a in args.args
        ]
        if got != list(params):
            problems.append(f"{name} parameters {got}")
        if (
            args.posonlyargs
            or args.kwonlyargs
            or args.vararg
            or args.kwarg
            or args.defaults
        ):
            problems.append(f"{name} takes more than its positional parameters")
        if node.returns is None or ast.unparse(node.returns) != returns:
            problems.append(f"{name} does not return {returns}")
    for name, fields in REPORT_TYPES.items():
        node = classes.get(name)
        if node is None:
            problems.append(f"no class {name}")
            continue
        if [ast.unparse(d) for d in node.decorator_list] != ["final"]:
            problems.append(f"{name} is not @final")
        members = [m for m in node.body if isinstance(m, ast.FunctionDef)]
        if [m.name for m in members] != list(fields):
            problems.append(f"{name} members {[m.name for m in members]}")
        for member in members:
            if [ast.unparse(d) for d in member.decorator_list] != ["property"]:
                problems.append(f"{name}.{member.name} is not a property")
            got = None if member.returns is None else ast.unparse(member.returns)
            if got != fields.get(member.name):
                problems.append(f"{name}.{member.name} -> {got}")
            if ast.unparse(member.args) != "self":
                problems.append(f"{name}.{member.name}({ast.unparse(member.args)})")
    return problems


def test_the_stub_declares_exactly_the_operations_and_reports():
    assert op_problems(STUB.read_text("utf-8")) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (
            "def split(src: str | PathLike[str], dest_dir",
            "def split(src: str, dest_dir",
        ),
        (
            "indices: Iterable[int]) -> SelectReport",
            "indices: list[int]) -> SelectReport",
        ),
        ("-> MergeReport: ...\n\n@final", "-> SplitReport: ...\n\n@final"),
        ("def masters_reused(self) -> int", "def masters_reused(self) -> str"),
        (
            "def slide_ids(self) -> tuple[int, ...]: ...\n    @property\n    def dropped_links",
            "def slide_ids(self) -> list[int]: ...\n    @property\n    def dropped_links",
        ),
        (
            "class SplitReport:\n    @property",
            "class SplitReport:\n    @property\n    def extra(self) -> int: ...\n    @property",
        ),
        ("@final\nclass MergeReport", "class MergeReport"),
        ("LinkDrop = tuple[int, str, str, str]", "LinkDrop = int"),
        (
            "def slide_ids(self) -> tuple[int, ...]: ...\n    @property\n    def dropped_links",
            "def slide_ids(self, *, kind: int) -> tuple[int, ...]: ...\n    @property\n    def dropped_links",
        ),
        ("def merge(sources:", "def extra() -> None: ...\ndef merge(sources:"),
        ("def merge(sources:", "async def extra() -> None: ...\ndef merge(sources:"),
        (
            "def slide_ids(self) -> tuple[int, ...]: ...\n    @property\n    def dropped_links",
            "def slide_ids(self, extra: int = ...) -> tuple[int, ...]: ...\n    @property\n    def dropped_links",
        ),
        (
            "def dst(self) -> str: ...\n    @property\n    def source_slide_counts",
            "def dst(self) -> bytes: ...\n    @property\n    def source_slide_counts",
        ),
    ],
)
def test_the_stub_check_sees_each_planted_difference(old, new):
    text = STUB.read_text("utf-8")
    assert text.count(old) == 1, old
    assert op_problems(text.replace(old, new, 1)) != []


@pytest.mark.parametrize("name", sorted(SLIDE_OPS))
def test_the_functions_are_named_plainly_and_take_the_stub_parameters(name):
    function = getattr(fast, name)
    assert (function.__module__, function.__name__) == ("rusty_pptx.fast", name)
    assert list(inspect.signature(function).parameters) == [
        p for p, _ in SLIDE_OPS[name][0]
    ]
    assert name in fast.__all__


@pytest.mark.parametrize("name", sorted(REPORT_TYPES))
def test_the_reports_are_final_constructorless_read_only_and_named_plainly(name):
    cls = getattr(fast, name)
    assert (cls.__name__, cls.__qualname__, cls.__module__) == (
        name,
        name,
        "rusty_pptx.fast",
    )
    assert name in fast.__all__
    with pytest.raises(TypeError):
        cls()
    with pytest.raises(TypeError):
        type("Sub", (cls,), {})
    for field in REPORT_TYPES[name]:
        assert type(cls.__dict__[field]).__name__ in (
            "getset_descriptor",
            "property",
        ), field
