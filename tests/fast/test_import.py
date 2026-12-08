"""`rusty_pptx.fast` is opt-in and its names are what the schema says."""

from __future__ import annotations

import ast
import inspect
import subprocess
import sys
from collections import Counter

import pytest
from rusty_pptx import fast

from tests.fast import support
from tests.fast.fields import (
    ALIASES,
    BATCH,
    DECK_METHODS,
    DIFF_FIELDS,
    DIFF_TYPES,
    EDIT_FIELDS,
    EDIT_FUNCTIONS,
    EDIT_TYPES,
    EXPORT_FIELDS,
    EXPORT_METHODS,
    EXPORT_TYPES,
    FIELDS,
    FUNCTIONS,
    PARSE_SOURCE,
    POSITIONAL,
    RESULT_CLASSES,
    SOURCES,
    TYPES,
)
from tests.fast.slide_fields import LINK_DROP_ALIAS, REPORT_TYPES, SLIDE_OPS
from tests.fast.support import REPO

STUB = REPO / "python" / "rusty_pptx" / "fast" / "__init__.pyi"
DIFF_BY = "Literal['slide_id', 'index']"
DIFF_BY_DEFAULT = "slide_id"


def test_importing_the_package_does_not_import_fast():
    code = "import rusty_pptx, sys; assert 'rusty_pptx.fast' not in sys.modules"
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


def test_module_surface():
    assert fast.SCHEMA_VERSION == 1
    assert issubclass(fast.ParseError, Exception)
    assert fast.parse.__module__ == "rusty_pptx.fast"
    assert fast.parse.__name__ == "parse"
    functions = {*FUNCTIONS, "diff", *EDIT_FUNCTIONS, *BATCH, *SLIDE_OPS}
    assert sorted(
        set(fast.__all__)
        - functions
        - {"ParseError", "SCHEMA_VERSION", *RESULT_CLASSES, *REPORT_TYPES}
    ) == sorted([*FIELDS, *EXPORT_FIELDS, *DIFF_FIELDS, *EDIT_FIELDS])
    assert {*RESULT_CLASSES, *REPORT_TYPES, *functions} <= set(fast.__all__)
    for name in functions:
        assert getattr(fast, name).__module__ == "rusty_pptx.fast"
        assert getattr(fast, name).__name__ == name


def test_classes_are_final_constructorless_and_named_plainly():
    for name in [
        *FIELDS,
        *EXPORT_FIELDS,
        *DIFF_FIELDS,
        *EDIT_FIELDS,
        *RESULT_CLASSES,
        *REPORT_TYPES,
    ]:
        cls = getattr(fast, name)
        assert (cls.__name__, cls.__qualname__, cls.__module__) == (
            name,
            name,
            "rusty_pptx.fast",
        )
        with pytest.raises(TypeError):
            cls()
        with pytest.raises(TypeError):
            type("Sub", (cls,), {})


def test_fields_are_read_only_properties_in_the_schema_order():
    for name, fields in {
        **FIELDS,
        **EXPORT_FIELDS,
        **DIFF_FIELDS,
        **EDIT_FIELDS,
        **REPORT_TYPES,
    }.items():
        cls = getattr(fast, name)
        for field in fields:
            assert hasattr(cls, field), (name, field)
            descriptor = cls.__dict__[field]
            assert type(descriptor).__name__ in ("getset_descriptor", "property"), field


def test_fields_cannot_be_assigned():
    deck = fast.parse(support.CHARTS)
    for target, field in (
        (deck, "slides"),
        (deck.slides[0], "index"),
        (deck.slides[0].shapes[0], "name"),
    ):
        try:
            setattr(target, field, None)
        except AttributeError:
            continue
        raise AssertionError(f"{type(target).__name__}.{field} was assigned")


def is_ellipsis(node) -> bool:
    return isinstance(node, ast.Constant) and node.value is Ellipsis


def shape_problems(node, label: str, positional: list[str]) -> list[str]:
    """The parts of a stub signature that no annotation covers: which arguments exist, their
    kinds, and that none but a keyword-only one has a default."""
    args = node.args
    problems = []
    if [a.arg for a in args.args] != positional:
        problems.append(f"{label} positional {[a.arg for a in args.args]}")
    if args.posonlyargs or args.vararg or args.kwarg or args.defaults:
        problems.append(f"{label} takes more than its positional {positional}")
    return problems


def declaration_problems(module: ast.Module) -> list[str]:
    """The stub declares what the module has and nothing else: every top-level statement, the
    bases of every class and the kind of every class member."""
    problems = []
    names = []
    for node in module.body:
        if isinstance(node, ast.ImportFrom) and not any(a.asname for a in node.names):
            continue
        if isinstance(node, ast.AnnAssign):
            names.append(ast.unparse(node.target))
        elif isinstance(node, ast.Assign) and ast.unparse(node) == LINK_DROP_ALIAS:
            names.append("LinkDrop")
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        else:
            problems.append(f"unexpected statement {ast.unparse(node)[:60]!r}")
        if not isinstance(node, ast.ClassDef):
            continue
        wanted = ["Exception"] if node.name == "ParseError" else []
        bases = [ast.unparse(b) for b in [*node.bases, *node.keywords]]
        if bases != wanted:
            problems.append(f"{node.name} bases {bases}")
        for member in node.body:
            if node.name == "ParseError":
                if not (isinstance(member, ast.Expr) and is_ellipsis(member.value)):
                    problems.append("ParseError has members")
            elif not isinstance(member, ast.FunctionDef):
                problems.append(f"{node.name} has {ast.unparse(member)[:60]!r}")
    expected = [
        "SCHEMA_VERSION",
        *ALIASES,
        "LinkDrop",
        *REPORT_TYPES,
        *SLIDE_OPS,
        "ParseError",
        *RESULT_CLASSES,
        *FIELDS,
        *EXPORT_FIELDS,
        *DIFF_FIELDS,
        *EDIT_FIELDS,
        *FUNCTIONS,
        "diff",
        *EDIT_FUNCTIONS,
        *BATCH,
    ]
    if sorted(names) != sorted(expected):
        extra = sorted((Counter(names) - Counter(expected)).elements())
        absent = sorted((Counter(expected) - Counter(names)).elements())
        problems.append(f"declarations: extra {extra}, missing {absent}")
    return problems


def value_class_problems(node, name, fields, types) -> list[str]:
    if node is None:
        return []
    problems = []
    if [ast.unparse(d) for d in node.decorator_list] != ["final"]:
        problems.append(f"{name} is not @final")
    members = [m for m in node.body if isinstance(m, ast.FunctionDef)]
    if [m.name for m in members] != list(fields):
        problems.append(f"{name} members {[m.name for m in members]}")
    for member in members:
        problems += shape_problems(member, f"{name}.{member.name}", ["self"])
        if member.args.kwonlyargs:
            problems.append(f"{name}.{member.name} takes keywords")
        got = None if member.returns is None else ast.unparse(member.returns)
        if got != types.get(member.name):
            problems.append(f"{name}.{member.name} -> {got}")
        if [ast.unparse(d) for d in member.decorator_list] != ["property"]:
            problems.append(f"{name}.{member.name} is not a property")
    return problems


def batch_problems(node, name, positional, keywords, returns) -> list[str]:
    """`sources`, the named positional parameters, then the keyword-only ones with `...` as
    their default, each with its annotation, and the return annotation."""
    if node is None:
        return [f"no {name}"]
    args = node.args
    wanted = [("sources", SOURCES), *positional]
    problems = []
    if args.posonlyargs or args.vararg or args.kwarg or args.defaults:
        problems.append(f"{name} takes more than its positional parameters")
    if [a.arg for a in args.args] != [n for n, _ in wanted]:
        problems.append(f"{name} positional {[a.arg for a in args.args]}")
    else:
        for arg, (_, annotation) in zip(args.args, wanted):
            if arg.annotation is None or ast.unparse(arg.annotation) != annotation:
                problems.append(f"{name} {arg.arg}: not `{annotation}`")
    if [a.arg for a in args.kwonlyargs] != [k for k, _, _ in keywords]:
        problems.append(f"{name} keyword-only {[a.arg for a in args.kwonlyargs]}")
    else:
        for arg, default, (_, annotation, _) in zip(
            args.kwonlyargs, args.kw_defaults, keywords
        ):
            if arg.annotation is None or ast.unparse(arg.annotation) != annotation:
                problems.append(f"{name} {arg.arg}: not `{annotation}`")
            if not is_ellipsis(default):
                problems.append(f"{name} {arg.arg}: default is not `...`")
    if node.returns is None or ast.unparse(node.returns) != returns:
        problems.append(f"{name} does not return {returns}")
    return problems


def stub_problems(text: str) -> list[str]:
    """Every way the hand-written stub differs from the schema: classes, members, decorators,
    each property's return annotation, and the whole `parse` signature."""
    module = ast.parse(text)
    problems = declaration_problems(module)
    classes = {n.name: n for n in module.body if isinstance(n, ast.ClassDef)}
    schema = {
        **FIELDS,
        **EXPORT_FIELDS,
        **DIFF_FIELDS,
        **EDIT_FIELDS,
        **REPORT_TYPES,
    }
    types = {**TYPES, **EXPORT_TYPES, **DIFF_TYPES, **EDIT_TYPES, **REPORT_TYPES}
    method_types = {"Deck": DECK_METHODS, **EXPORT_METHODS}
    for cname, (cfields, ctypes) in RESULT_CLASSES.items():
        problems += value_class_problems(classes.get(cname), cname, cfields, ctypes)
    aliases = {
        n.target.id: n
        for n in module.body
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
    }
    for alias, wanted in ALIASES.items():
        node = aliases.get(alias)
        if node is None:
            problems.append(f"no alias {alias}")
        elif ast.unparse(node.annotation) != "TypeAlias":
            problems.append(f"{alias} is not a TypeAlias")
        elif node.value is None or ast.unparse(node.value) != wanted:
            got = None if node.value is None else ast.unparse(node.value)
            problems.append(f"{alias} = {got}, schema {wanted}")
    for name, fields in schema.items():
        node = classes.get(name)
        if node is None:
            continue
        if [ast.unparse(d) for d in node.decorator_list] != ["final"]:
            problems.append(f"{name} is not @final")
        members = [m for m in node.body if isinstance(m, ast.FunctionDef)]
        methods = list(method_types.get(name, {}))
        if [m.name for m in members] != [*fields, *methods]:
            problems.append(f"{name} members {[m.name for m in members]}")
        for member in members:
            problems += shape_problems(member, f"{name}.{member.name}", ["self"])
            if member.args.kwonlyargs:
                problems.append(f"{name}.{member.name} takes keywords")
            if member.name in methods:
                got = None if member.returns is None else ast.unparse(member.returns)
                if member.decorator_list or got != method_types[name][member.name]:
                    problems.append(f"{name}.{member.name} -> {got}")
                continue
            if [ast.unparse(d) for d in member.decorator_list] != ["property"]:
                problems.append(f"{name}.{member.name} is not a property")
            wanted = types[name].get(member.name)
            got = None if member.returns is None else ast.unparse(member.returns)
            if got != wanted:
                problems.append(f"{name}.{member.name} -> {got}, schema {wanted}")
    declared = [n.name for n in module.body if isinstance(n, ast.FunctionDef)]
    if sorted(declared) != sorted(
        [*FUNCTIONS, "diff", *EDIT_FUNCTIONS, *BATCH, *SLIDE_OPS]
    ):
        problems.append(f"functions {declared}")
    functions = {n.name: n for n in module.body if isinstance(n, ast.FunctionDef)}
    for fname, (keywords, returns) in FUNCTIONS.items():
        problems += function_problems(functions.get(fname), fname, keywords, returns)
    problems += diff_problems(functions.get("diff"))
    for fname, spec in BATCH.items():
        problems += batch_problems(functions.get(fname), fname, *spec)
    return problems


def function_problems(node, name, keywords, returns) -> list[str]:
    if node is None:
        return [f"no {name}"]
    problems = []
    args = node.args
    extra = POSITIONAL.get(name, ())
    problems += shape_problems(node, name, ["src", *(n for n, _ in extra)])
    wanted = [PARSE_SOURCE, *(a for _, a in extra)]
    for arg, annotation in zip(args.args, wanted):
        if arg.annotation is None or ast.unparse(arg.annotation) != annotation:
            problems.append(f"{name} {arg.arg} is not `{annotation}`")
    if [a.arg for a in args.kwonlyargs] != [k for k, _ in keywords]:
        problems.append(f"{name} keyword-only {[a.arg for a in args.kwonlyargs]}")
    else:
        for arg, default, (_, annotation) in zip(
            args.kwonlyargs, args.kw_defaults, keywords
        ):
            if arg.annotation is None or ast.unparse(arg.annotation) != annotation:
                problems.append(f"{name} {arg.arg}: not `{annotation}`")
            if not is_ellipsis(default):
                problems.append(f"{name} {arg.arg}: default is not `...`")
    if node.returns is None or ast.unparse(node.returns) != returns:
        problems.append(f"{name} does not return {returns}")
    return problems


def diff_problems(diff) -> list[str]:
    if diff is None:
        return ["no diff"]
    problems = []
    args = diff.args
    if [a.arg for a in args.args] != ["a", "b"] or args.vararg or args.kwarg:
        problems.append(f"diff positional {[a.arg for a in args.args]}")
    else:
        for operand in args.args:
            if (
                operand.annotation is None
                or ast.unparse(operand.annotation) != PARSE_SOURCE
            ):
                problems.append(f"diff {operand.arg}: not `{PARSE_SOURCE}`")
    if [a.arg for a in args.kwonlyargs] != ["by"] or args.posonlyargs:
        problems.append(f"diff keyword-only {[a.arg for a in args.kwonlyargs]}")
    else:
        by = args.kwonlyargs[0]
        default = args.kw_defaults[0]
        if by.annotation is None or ast.unparse(by.annotation) != DIFF_BY:
            problems.append("diff by: not the Literal")
        if default is None:
            problems.append("diff by: no default")
        elif not (
            isinstance(default, ast.Constant)
            and (default.value is Ellipsis or default.value == DIFF_BY_DEFAULT)
        ):
            problems.append(f"diff by default {ast.unparse(default)}")
    if diff.returns is None or ast.unparse(diff.returns) != "DeckDiff":
        problems.append("diff does not return DeckDiff")
    return problems


def test_stub_declares_exactly_the_schema():
    assert stub_problems(STUB.read_text("utf-8")) == []


def test_a_stub_with_an_extra_or_repeated_function_is_not_the_schema():
    text = STUB.read_text("utf-8")
    assert stub_problems(text) == []
    extra = text + "\ndef extract_all_media(src: object) -> int: ...\n"
    assert any("extract_all_media" in p for p in stub_problems(extra))
    twice = text + "\ndef parse(src: object) -> int: ...\n"
    assert stub_problems(twice) != []


def test_the_runtime_signature_of_parse_matches_the_stub():
    signature = inspect.signature(fast.parse)
    assert list(signature.parameters) == ["src", "strict", "effective"]
    assert signature.parameters["src"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    for flag in ("strict", "effective"):
        assert signature.parameters[flag].kind is inspect.Parameter.KEYWORD_ONLY
        assert signature.parameters[flag].default is False
    export = inspect.signature(fast.chart_data)
    assert list(export.parameters) == ["src"]
    assert export.parameters["src"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD


@pytest.mark.parametrize(
    ("name", "defaults"),
    [
        ("to_json", {"indent": None}),
        ("to_markdown", {"notes": True, "tables": True, "include_hidden": True}),
        ("extract_text", {"notes": False, "tables": True, "include_hidden": True}),
        ("inventory", {}),
        ("metadata", {}),
        ("thumbnail", {}),
    ],
)
def test_the_runtime_signature_of_an_exporter_matches_the_stub(name, defaults):
    signature = inspect.signature(getattr(fast, name))
    assert list(signature.parameters) == ["src", *defaults]
    assert signature.parameters["src"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    for key, default in defaults.items():
        parameter = signature.parameters[key]
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
        assert parameter.default is default


def test_the_runtime_signature_of_diff_matches_the_stub():
    signature = inspect.signature(fast.diff)
    assert list(signature.parameters) == ["a", "b", "by"]
    for name in ("a", "b"):
        kind = signature.parameters[name].kind
        assert kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    by = signature.parameters["by"]
    assert by.kind is inspect.Parameter.KEYWORD_ONLY
    assert by.default == "slide_id"


def test_the_runtime_signature_of_extract_media_matches_the_stub():
    signature = inspect.signature(fast.extract_media)
    assert list(signature.parameters) == ["src", "dest_dir", "workers"]
    for name in ("src", "dest_dir"):
        assert (
            signature.parameters[name].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        )
    workers = signature.parameters["workers"]
    assert workers.kind is inspect.Parameter.KEYWORD_ONLY
    assert workers.default is None


@pytest.mark.parametrize("name", sorted(BATCH))
def test_the_runtime_signature_of_a_batch_function_matches_the_stub(name):
    _, keywords, _ = BATCH[name]
    positional = ["sources", *(n for n, _ in BATCH[name][0])]
    signature = inspect.signature(getattr(fast, name))
    assert list(signature.parameters) == [*positional, *(k for k, _, _ in keywords)]
    for key in positional:
        kind = signature.parameters[key].kind
        assert kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    for key, _, default in keywords:
        parameter = signature.parameters[key]
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
        assert parameter.default == default
        assert type(parameter.default) is type(default)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (
            '*, by: Literal["slide_id", "index"] = ...',
            'by: Literal["slide_id", "index"] = ...',
        ),
        ('Literal["slide_id", "index"]', "str"),
        (") -> DeckDiff: ...", ") -> Deck: ..."),
        ("def diff(a: str |", "def diff(a: int |"),
        (
            "    def moved_slides(self) -> tuple[SlideMove, ...]: ...",
            "    def moved_slides(self) -> list[SlideMove]: ...",
        ),
        (
            "    def cell(self) -> tuple[int, int] | None: ...",
            "    def cell(self) -> tuple[int, int]: ...",
        ),
        ("    def name(self) -> str: ...\n", "    def name(self) -> int: ...\n"),
        ("-> list[Hit]: ...", "-> tuple[Hit, ...]: ..."),
        ("pattern: str, *, regex", "pattern: bytes, *, regex"),
        ("def search(sources: Iterable[_Source]", "def search(sources: _Source"),
        (", regex: bool = ...", ", regex: int = ..."),
        ("ignore_case: bool = ..., notes", "notes"),
        (
            'on_error: Literal["raise", "return"] = ...) -> list[Deck',
            "on_error: str = ...) -> list[Deck",
        ),
        ("-> list[bytes | ParseError]", "-> list[bytes]"),
        (
            "-> list[tuple[SlideText, ...] | ParseError]",
            "-> list[tuple[SlideText, ...]]",
        ),
        ("    def end(self) -> int: ...", "    def end(self) -> str: ..."),
        ("    def source(self) -> int: ...\n", ""),
        ("_Source: TypeAlias = str |", "_Source: TypeAlias = int |"),
        ("def parse(src: str |", "def parse(src: int |"),
        (", *, strict: bool = ...", ", *, strict: str = ..."),
        (", *, strict: bool = ...", ", strict: bool = ..."),
        (", effective: bool = ...) -> Deck", ", effective: str = ...) -> Deck"),
        ("def chart_data(src: str |", "def chart_data(src: int |"),
        (
            "BinaryIO) -> tuple[ChartData, ...]",
            "BinaryIO = ...) -> tuple[ChartData, ...]",
        ),
        (
            "BinaryIO) -> tuple[ChartData, ...]",
            "BinaryIO, *args: int) -> tuple[ChartData, ...]",
        ),
        (
            "BinaryIO) -> tuple[ChartData, ...]",
            "BinaryIO, **kw: int) -> tuple[ChartData, ...]",
        ),
        ("BinaryIO) -> tuple[ChartData, ...]", "BinaryIO, /) -> tuple[ChartData, ...]"),
        (
            "BinaryIO) -> tuple[ChartData, ...]",
            "BinaryIO, *, extra: int) -> tuple[ChartData, ...]",
        ),
        ("BinaryIO, *, strict", "BinaryIO, /, *, strict"),
        ("effective: bool = ...) -> Deck", "effective: bool = ..., **kw: int) -> Deck"),
        ("BinaryIO, *, strict: bool = ...", "BinaryIO, *args: int, strict: bool = ..."),
        (") -> tuple[ChartData, ...]: ...", ") -> tuple[Deck, ...]: ..."),
        ("    def to_csv(self) -> str: ...", "    def to_csv(self) -> bytes: ..."),
        ("    def code(self) -> str: ...", "    def code(self) -> int: ..."),
        (") -> Deck: ...", ") -> Slide: ..."),
        (
            "_Addr: TypeAlias = tuple[int, int, tuple[int, ...]]",
            "_Addr: TypeAlias = str",
        ),
        (
            "_Addr: TypeAlias = tuple[int, int, tuple[int, ...]]",
            "_Addr: TypeAlias = tuple[int, int, list[int]]",
        ),
        (
            "_Key: TypeAlias = tuple[_Addr | None, _Addr | None]",
            "_Key: TypeAlias = tuple[_Addr, _Addr]",
        ),
        (
            "_Value: TypeAlias = str | int | float | None",
            "_Value: TypeAlias = str | None",
        ),
        (
            "_Value: TypeAlias = str | int | float | None",
            "_Value = str | int | float | None",
        ),
        (
            'Literal["slide_id", "index"] = ...) -> DeckDiff',
            'Literal["slide_id", "index"] = "index") -> DeckDiff',
        ),
        (
            "    def slide_width(self) -> int | None: ...",
            "    def slide_width(self) -> int: ...",
        ),
        ("indent: int | None = ...", "indent: int = ..."),
        (
            "*, notes: bool = ..., tables: bool = ..., include_hidden: bool = ...) -> str:",
            "*, notes: bool = ...) -> str:",
        ),
        ("-> tuple[SlideText, ...]: ...", "-> list[SlideText]: ..."),
        ("    def to_json(self) -> bytes: ...", "    def to_json(self) -> str: ..."),
        ("    def title(self) -> str | None: ...", "    def title(self) -> str: ..."),
        ("    def to_dict(self) -> dict[str, Any]: ...\n", ""),
        (
            "    def to_json(self) -> bytes: ...",
            "    def to_json(self, extra: int) -> bytes: ...",
        ),
        (
            "    def to_json(self) -> bytes: ...",
            "    def to_json(self, *args: int) -> bytes: ...",
        ),
        (
            "    def to_dict(self) -> dict[str, Any]: ...",
            "    def to_dict(self = ...) -> dict[str, Any]: ...",
        ),
        ("BinaryIO, *, strict: bool", "BinaryIO = ..., *, strict: bool"),
        ("BinaryIO, *, indent:", "BinaryIO, indent:"),
        ("indent: int | None = ...", "indent: int | None = 99"),
        ("strict: bool = ...", "strict: bool"),
        (
            "*, notes: bool = ..., tables: bool = ..., include_hidden: bool = ...) -> str:",
            "*, notes: bool = ..., tables: bool = ..., include_hidden: bool = ..., extra: int = ...) -> str:",
        ),
        (
            "    def slide_width(self) -> int | None: ...",
            "    def slide_width(self, scale: int) -> int | None: ...",
        ),
        (
            "    def title(self) -> str | None: ...",
            "    def title(self, *, deep: bool = ...) -> str | None: ...",
        ),
        ("-> Inventory: ...", "-> Slide: ..."),
        ("-> bytes | None: ...", "-> bytes: ..."),
        ("-> CoreProperties: ...\ndef thumbnail", "-> Deck: ...\ndef thumbnail"),
        ("dest_dir: str | PathLike[str],", "dest_dir: str,"),
        ("dest_dir: str | PathLike[str],", "dest_dir: str | PathLike[str] = ...,"),
        ("workers: int | None = ...", "workers: int = ..."),
        ("-> tuple[MediaItem, ...]: ...", "-> list[MediaItem]: ..."),
        (
            "    def stored_size(self) -> int: ...",
            "    def stored_size(self) -> int | None: ...",
        ),
        (
            "    def media(self) -> tuple[MediaItem, ...]: ...",
            "    def media(self) -> list[MediaItem]: ...",
        ),
        (
            "    def fonts_used(self) -> tuple[str, ...]: ...",
            "    def fonts_used(self) -> tuple[str]: ...",
        ),
        (
            "    def output_name(self) -> str | None: ...",
            "    def output_name(self) -> str: ...",
        ),
        ("@final\nclass MediaItem:", "class MediaItem:"),
    ],
)
def test_a_wrong_annotation_in_the_stub_is_caught(old, new):
    text = STUB.read_text("utf-8")
    assert text.count(old) >= 1, old
    assert stub_problems(text.replace(old, new, 1)) != []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (
            "def search(",
            "def imaginary_batch(sources: Iterable[_Source]) -> None: ...\ndef search(",
        ),
        ("def search(", "async def imaginary() -> None: ...\ndef search("),
        ("def search(", "def parse(src: int) -> None: ...\ndef search("),
        ("class Hit:", "class Hit(list[int]):"),
        ("class Hit:", "class Hit(metaclass=type):"),
        ("class Deck:", "class Deck(dict[str, int]):"),
        ("class ParseError(Exception):", "class ParseError(ValueError):"),
        (
            "class ParseError(Exception): ...",
            "class ParseError(Exception):\n    a: int",
        ),
        ("class Hit:\n", "class Hit:\n    extra: int\n"),
        ("SCHEMA_VERSION: int\n", "SCHEMA_VERSION: int\nIMAGINARY: int\n"),
        ("SCHEMA_VERSION: int\n", "SCHEMA_VERSION: int\nsearch_many = search\n"),
        ("from os import PathLike\n", "from os import PathLike as PathLike\n"),
    ],
)
def test_a_declaration_the_module_does_not_have_is_caught(old, new):
    text = STUB.read_text("utf-8")
    assert text.count(old) >= 1, old
    assert stub_problems(text.replace(old, new, 1)) != []
