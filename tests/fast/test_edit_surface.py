"""The edit API's names, signatures, stub and cold import."""

from __future__ import annotations

import ast
import inspect
import re
import subprocess
import sys

import pytest
from rusty_pptx import fast

from tests.fast.fields import EDIT_FIELDS, EDIT_FUNCTIONS, EDIT_TYPES, PARSE_SOURCE
from tests.fast.support import REPO

STUB = REPO / "python" / "rusty_pptx" / "fast" / "__init__.pyi"
DST = "str | PathLike[str]"


def stub_functions(text: str) -> dict[str, ast.FunctionDef]:
    module = ast.parse(text)
    return {n.name: n for n in module.body if isinstance(n, ast.FunctionDef)}


def stub_classes(text: str) -> dict[str, ast.ClassDef]:
    module = ast.parse(text)
    return {n.name: n for n in module.body if isinstance(n, ast.ClassDef)}


def test_the_runtime_signature_of_replace_text():
    signature = inspect.signature(fast.replace_text)
    assert list(signature.parameters) == [
        "src",
        "dst",
        "mapping",
        "regex",
        "match_case",
        "scope",
    ]
    kinds = {n: p.kind for n, p in signature.parameters.items()}
    positional = inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert [kinds[n] for n in ("src", "dst", "mapping")] == [positional] * 3
    for name in ("regex", "match_case", "scope"):
        assert kinds[name] is inspect.Parameter.KEYWORD_ONLY
    defaults = {n: p.default for n, p in signature.parameters.items()}
    assert (defaults["regex"], defaults["match_case"], defaults["scope"]) == (
        False,
        True,
        "all",
    )


def test_the_runtime_signature_of_set_core_properties():
    signature = inspect.signature(fast.set_core_properties)
    assert [(n, p.kind) for n, p in signature.parameters.items()] == [
        ("src", inspect.Parameter.POSITIONAL_OR_KEYWORD),
        ("dst", inspect.Parameter.POSITIONAL_OR_KEYWORD),
        ("props", inspect.Parameter.VAR_KEYWORD),
    ]


def test_the_functions_name_the_fast_module():
    for name in ("replace_text", "set_core_properties"):
        function = getattr(fast, name)
        assert (function.__module__, function.__name__) == ("rusty_pptx.fast", name)
        assert name in fast.__all__
    assert "ReplaceReport" in fast.__all__


def test_the_report_class_is_named_plainly_and_has_exactly_its_fields():
    cls = fast.ReplaceReport
    assert (cls.__name__, cls.__qualname__, cls.__module__) == (
        "ReplaceReport",
        "ReplaceReport",
        "rusty_pptx.fast",
    )
    fields = [n for n in vars(cls) if not n.startswith("_")]
    assert sorted(fields) == sorted(EDIT_FIELDS["ReplaceReport"])
    for field in fields:
        assert type(cls.__dict__[field]).__name__ in ("getset_descriptor", "property")


def signature_of(function: ast.FunctionDef) -> list[tuple]:
    """Every parameter as (kind, name, annotation, default), then the return annotation."""
    args = function.args
    out = []
    positional = [*args.posonlyargs, *args.args]
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    for index, (a, d) in enumerate(zip(positional, defaults)):
        kind = "posonly" if index < len(args.posonlyargs) else "positional"
        out.append((kind, a.arg, unparsed(a.annotation), unparsed(d)))
    if args.vararg is not None:
        out.append(("vararg", args.vararg.arg, unparsed(args.vararg.annotation), None))
    for a, d in zip(args.kwonlyargs, args.kw_defaults):
        out.append(("keyword", a.arg, unparsed(a.annotation), unparsed(d)))
    if args.kwarg is not None:
        out.append(("kwarg", args.kwarg.arg, unparsed(args.kwarg.annotation), None))
    out.append(("returns", unparsed(function.returns)))
    return out


def unparsed(node) -> str | None:
    return None if node is None else ast.unparse(node)


WANTED_FUNCTIONS = {
    "replace_text": [
        ("positional", "src", PARSE_SOURCE, None),
        ("positional", "dst", DST, None),
        ("positional", "mapping", "Mapping[str, str]", None),
        ("keyword", "regex", "bool", "..."),
        ("keyword", "match_case", "bool", "..."),
        ("keyword", "scope", "Literal['all', 'slides', 'notes']", "..."),
        ("returns", "ReplaceReport"),
    ],
    "set_core_properties": [
        ("positional", "src", PARSE_SOURCE, None),
        ("positional", "dst", DST, None),
        ("kwarg", "props", "object", None),
        ("returns", "None"),
    ],
    "fill_template": [
        ("positional", "template", PARSE_SOURCE, None),
        ("positional", "dst", DST, None),
        ("positional", "data", "Mapping[str, Any]", None),
        ("keyword", "missing", "Literal['error', 'keep', 'empty']", "..."),
        ("returns", "FillReport"),
    ],
}


CHECKED_CLASSES = ("ReplaceReport", "FillReport")


def class_problems(node: ast.ClassDef | None, name: str) -> list[str]:
    if node is None:
        return [f"no {name}"]
    problems = []
    if [ast.unparse(d) for d in node.decorator_list] != ["final"]:
        problems.append(f"{name} is not @final")
    members = [m for m in node.body if isinstance(m, ast.FunctionDef)]
    if len(members) != len(node.body):
        problems.append(f"{name} holds more than its properties")
    if [m.name for m in members] != list(EDIT_FIELDS[name]):
        problems.append(f"{name} members {[m.name for m in members]}")
    for member in members:
        wanted = EDIT_TYPES[name].get(member.name)
        if [ast.unparse(d) for d in member.decorator_list] != ["property"]:
            problems.append(f"{name}.{member.name} is not a property")
        if signature_of(member) != [
            ("positional", "self", None, None),
            ("returns", wanted),
        ]:
            problems.append(f"{name}.{member.name} signature {signature_of(member)}")
    return problems


def stub_problems(text: str) -> list[str]:
    problems = []
    functions = stub_functions(text)
    classes = stub_classes(text)
    for name, wanted in WANTED_FUNCTIONS.items():
        function = functions.get(name)
        if function is None:
            problems.append(f"no {name}")
        elif function.decorator_list:
            problems.append(f"{name} is decorated")
        elif signature_of(function) != wanted:
            problems.append(f"{name} signature {signature_of(function)}")
    for name in CHECKED_CLASSES:
        problems += class_problems(classes.get(name), name)
    return problems


def test_the_stub_declares_the_edit_api():
    assert stub_problems(STUB.read_text("utf-8")) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("    mapping: Mapping[str, str],", "    mapping: dict[str, str],"),
        ("    regex: bool = ...,", "    regex: int = ...,"),
        ('    scope: Literal["all", "slides", "notes"] = ...,', "    scope: str = ..."),
        (") -> ReplaceReport: ...", ") -> None: ..."),
        ("    **props: object,", "    **props: int,"),
        (
            "    def addresses_touched(self) -> tuple[tuple[int, int, str, tuple[int, ...]], ...]: ...",
            "    def addresses_touched(self) -> tuple[int, ...]: ...",
        ),
        (
            "def set_core_properties(\n    src: str | PathLike[str] | bytes | bytearray | memoryview | BinaryIO,",
            "def set_core_properties(\n    src: int,",
        ),
        (
            "    dst: str | PathLike[str],\n    **props",
            "    dst: str,\n    **props",
        ),
        ("    regex: bool = ...,", "    regex: bool,"),
        (
            '    scope: Literal["all", "slides", "notes"] = ...,',
            '    scope: Literal["all", "slides", "notes"] = None,',
        ),
        ("    *,\n    regex: bool", "    regex: bool"),
        (
            "class ReplaceReport:\n    @property\n    def replacements(self) -> int: ...",
            "class ReplaceReport:\n    def replacements(self) -> int: ...",
        ),
        (
            "    @property\n    def per_slide_counts(self)",
            "    @staticmethod\n    def per_slide_counts(self)",
        ),
        (
            "class ReplaceReport:\n    @property\n    def replacements(self) -> int: ...",
            "class ReplaceReport:\n    @property\n    def replacements(self, extra: int) -> int: ...",
        ),
    ],
)
def test_a_wrong_edit_annotation_in_the_stub_is_caught(old, new):
    text = STUB.read_text("utf-8")
    assert text.count(old) == 1, old
    assert stub_problems(text.replace(old, new, 1)) != []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("    data: Mapping[str, Any],", "    data: dict[str, Any],"),
        (
            '    missing: Literal["error", "keep", "empty"] = ...,',
            "    missing: str = ...,",
        ),
        (
            '    missing: Literal["error", "keep", "empty"] = ...,',
            '    missing: Literal["error", "keep", "empty"],',
        ),
        ("    *,\n    missing", "    missing"),
        (") -> FillReport:", ") -> None:"),
        (
            "def fill_template(\n    template: str | PathLike[str] | bytes | bytearray | memoryview | BinaryIO,",
            "def fill_template(\n    template: str,",
        ),
        (
            "    def missing_keys(self) -> tuple[str, ...]: ...",
            "    def missing_keys(self) -> list[str]: ...",
        ),
        (
            "    @property\n    def charts_updated(self) -> int: ...\n",
            "",
        ),
        ("@final\nclass FillReport:", "class FillReport:"),
    ],
)
def test_a_wrong_fill_annotation_in_the_stub_is_caught(old, new):
    text = STUB.read_text("utf-8")
    assert text.count(old) == 1, old
    assert stub_problems(text.replace(old, new, 1)) != []


@pytest.mark.parametrize(
    "start",
    [
        "def replace_text(",
        "def set_core_properties(",
        "def fill_template(",
        "@final\nclass ReplaceReport:",
        "@final\nclass FillReport:",
    ],
)
def test_a_deleted_edit_declaration_in_the_stub_is_caught(start):
    text = STUB.read_text("utf-8")
    assert text.count(start) == 1, start
    head, rest = text.split(start)
    following = re.search(r"^(def |@final)", rest.partition("\n")[2], re.MULTILINE)
    tail = rest.partition("\n")[2][following.start() :]
    assert stub_problems(head + tail) != []


def test_every_edit_function_and_report_class_is_checked_against_the_stub():
    assert set(WANTED_FUNCTIONS) == set(EDIT_FUNCTIONS)
    assert set(CHECKED_CLASSES) == set(EDIT_FIELDS)


def test_importing_the_edit_api_does_not_import_the_package_eagerly():
    code = (
        "import rusty_pptx, sys; assert 'rusty_pptx.fast' not in sys.modules\n"
        "from rusty_pptx import fast\n"
        "assert callable(fast.replace_text) and callable(fast.set_core_properties)\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
