"""The published pydantic and msgspec mirrors: `from_native` builds them from the native objects,
and the JSON wire decodes to the same tree."""

from __future__ import annotations

import ast
import datetime
import math
import os
import subprocess
import sys
import typing

# The mirrors annotate with `typing.Tuple`, which does not equal `tuple[...]`.
from typing import Literal, Tuple, Union  # noqa: UP035

import msgspec
import pydantic
import pytest
from rusty_pptx import _native, fast
from rusty_pptx.fast import msgspec as mirror_msgspec
from rusty_pptx.fast import pydantic as mirror_pydantic

from bench import fast_models
from tests.fast import support
from tests.fast.fields import (
    ALIASES,
    DIFF_TYPES,
    EDIT_TYPES,
    EXPORT_TYPES,
    RESULT_CLASSES,
)
from tests.fast.fields import TYPES as TREE_TYPES
from tests.fast.native_walk import (
    LEDGER,
    SCHEMA,
    children,
    is_fast,
    same_fields,
    same_scalar,
    state_of,
)
from tests.fast.slide_fields import LINK_DROP_ALIAS, REPORT_TYPES
from tests.fast.tree import to_tree

VERSION = fast.SCHEMA_VERSION
restore = _native._fast_restore
MIRRORS = {"pydantic": mirror_pydantic, "msgspec": mirror_msgspec}


@pytest.fixture(scope="module")
def mirrors():
    return fast_models.msgspec_models(), fast_models.pydantic_models()


def ids(paths):
    return [str(p.relative_to(support.REPO)) for p in paths]


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_both_mirrors_walk_to_the_same_tree(path, mirrors):
    structs, models = mirrors
    blob = _native._fast_parse_json(path)
    expected = to_tree(fast.parse(path))
    assert to_tree(msgspec.json.decode(blob, type=structs["Deck"])) == expected
    assert to_tree(models["Deck"].model_validate_json(blob)) == expected


def test_generated_deck_through_both_mirrors(generated, mirrors):
    structs, models = mirrors
    blob = _native._fast_parse_json(generated)
    expected = to_tree(fast.parse(generated))
    assert to_tree(msgspec.json.decode(blob, type=structs["Deck"])) == expected
    assert to_tree(models["Deck"].model_validate_json(blob)) == expected


def test_the_bench_factories_return_the_published_classes(mirrors):
    structs, models = mirrors
    assert set(structs) == set(models) == set(SCHEMA)
    for name in SCHEMA:
        assert structs[name] is getattr(mirror_msgspec, name)
        assert models[name] is getattr(mirror_pydantic, name)


def test_both_mirrors_are_frozen(mirrors):
    structs, models = mirrors
    blob = _native._fast_parse_json(support.DECK300)
    for deck in (
        msgspec.json.decode(blob, type=structs["Deck"]),
        models["Deck"].model_validate_json(blob),
    ):
        with pytest.raises((AttributeError, TypeError, pydantic.ValidationError)):
            deck.schema_version = 2


def test_a_field_of_the_wrong_type_is_refused_by_both(mirrors):
    structs, models = mirrors
    blob = _native._fast_parse_json(support.DECK300).replace(
        b'"schema_version":1', b'"schema_version":"x"', 1
    )
    assert b'"schema_version":"x"' in blob
    with pytest.raises(msgspec.ValidationError):
        msgspec.json.decode(blob, type=structs["Deck"])
    with pytest.raises(pydantic.ValidationError):
        models["Deck"].model_validate_json(blob)


def test_a_bullet_kind_no_deck_has_is_refused_by_both(mirrors):
    structs, models = mirrors
    blob = b'{"kind":"picture","char":null,"scheme":null,"start_at":null}'
    with pytest.raises(msgspec.ValidationError):
        msgspec.json.decode(blob, type=structs["Bullet"])
    with pytest.raises(pydantic.ValidationError):
        models["Bullet"].model_validate_json(blob)


# ----------------------------------------------------------------------------- from_native


def module_name(kind: str) -> str:
    return f"rusty_pptx.fast.{kind}"


def assert_mirrors(native, mirror, kind: str) -> None:
    """`mirror` is `native`, class by class and field by field, with the same raw values."""
    if isinstance(native, tuple):
        assert type(mirror) is tuple
        assert len(mirror) == len(native)
        for n, m in zip(native, mirror):
            assert_mirrors(n, m, kind)
        return
    if is_fast(native):
        assert type(mirror) is getattr(MIRRORS[kind], type(native).__name__)
        assert type(mirror).__module__ == module_name(kind)
        for field in SCHEMA[type(native).__name__]:
            assert_mirrors(getattr(native, field), getattr(mirror, field), kind)
        return
    assert same_scalar(native, mirror), (native, mirror)


def rebuild(mirror):
    """The native object a mirror stands for, restored through the private restorer."""
    if isinstance(mirror, tuple):
        return tuple(rebuild(item) for item in mirror)
    name = type(mirror).__name__
    if name in SCHEMA and type(mirror).__module__.startswith("rusty_pptx.fast."):
        return restore(
            VERSION,
            name,
            {f: rebuild(getattr(mirror, f)) for f in SCHEMA[name]},
        )
    return mirror


@pytest.mark.parametrize("kind", sorted(MIRRORS))
def test_from_native_mirrors_every_object_of_the_corpus(corpus_roots, kind):
    convert = MIRRORS[kind].from_native
    seen = set()
    for root in corpus_roots:
        mirror = convert(root)
        assert_mirrors(root, mirror, kind)
        seen.update(type(o).__name__ for o in children((mirror,), module_name(kind)))
        assert same_fields(rebuild(mirror), root)
        assert rebuild(mirror) == root
    assert seen == set(SCHEMA)
    assert len(seen) == len(LEDGER["classes"]) == 39


def sample_core_properties(revision):
    return restore(
        VERSION,
        "CoreProperties",
        {
            "title": "t",
            "subject": "",
            "author": "",
            "keywords": "",
            "comments": "",
            "category": "",
            "last_modified_by": "",
            "content_status": "",
            "identifier": "",
            "language": "",
            "version": "",
            "revision": revision,
            "created": None,
            "modified": None,
            "last_printed": None,
        },
    )


@pytest.mark.parametrize("kind", sorted(MIRRORS))
def test_from_native_keeps_signed_zero_and_non_finite_floats(kind):
    series = restore(
        VERSION,
        "Series",
        {
            "slide_index": 0,
            "slide_id": 1,
            "path": (0,),
            "name": "n",
            "index": 0,
            "values": (-0.0, float("nan"), float("inf"), -float("inf"), None),
            "x_values": (0.0,),
            "bubble_sizes": None,
        },
    )
    mirror = MIRRORS[kind].from_native(series)
    zero, nan, inf, ninf, none = mirror.values
    assert math.copysign(1, zero) == -1.0
    assert math.isnan(nan)
    assert (inf, ninf, none) == (float("inf"), -float("inf"), None)
    assert math.copysign(1, mirror.x_values[0]) == 1.0
    assert same_fields(rebuild(mirror), series)


@pytest.mark.parametrize("kind", sorted(MIRRORS))
@pytest.mark.parametrize("digits", [50, 5000])
def test_from_native_keeps_a_revision_past_the_decimal_json_limit(kind, digits):
    revision = 10**digits + 7
    props = sample_core_properties(revision)
    mirror = MIRRORS[kind].from_native(props)
    assert mirror.revision == revision
    assert type(mirror.revision) is int
    assert rebuild(mirror).revision == revision


@pytest.mark.parametrize("kind", sorted(MIRRORS))
def test_from_native_refuses_what_is_not_a_native_object(kind, corpus_roots):
    convert = MIRRORS[kind].from_native
    deck = next(r for r in corpus_roots if type(r).__name__ == "Deck")
    for bad in (1, "x", None, deck.slides, {"a": 1}, MIRRORS[kind].Deck):
        with pytest.raises(TypeError, match="from_native"):
            convert(bad)


@pytest.mark.parametrize("kind", sorted(MIRRORS))
def test_from_native_is_a_native_function_of_the_mirror_module(kind):
    convert = MIRRORS[kind].from_native
    assert convert.__name__ == "from_native"
    assert convert.__module__ == module_name(kind)
    assert "from_native" in MIRRORS[kind].__all__
    assert sorted(set(MIRRORS[kind].__all__) - {"from_native"}) == sorted(SCHEMA)


def test_the_mirror_classes_are_frozen_and_hold_the_native_children(corpus_roots):
    deck = next(r for r in corpus_roots if type(r).__name__ == "Deck" and r.slides)
    for kind, module in MIRRORS.items():
        mirror = module.from_native(deck)
        assert isinstance(mirror, module.Deck)
        assert isinstance(mirror.slides[0], module.Slide)
        with pytest.raises((AttributeError, TypeError, pydantic.ValidationError)):
            mirror.slide_width = 3
        assert state_of(deck)["schema_version"] == mirror.schema_version == 1, kind


# `tests/fast/fields.py` states the types without reading the ledger or the generator.
EXPECTED = {
    **TREE_TYPES,
    **EXPORT_TYPES,
    **DIFF_TYPES,
    **EDIT_TYPES,
    **{name: types for name, (_, types) in RESULT_CLASSES.items()},
    **REPORT_TYPES,
}
STUB_ALIASES = {**ALIASES, **dict([LINK_DROP_ALIAS.split(" = ")])}


class Unaliased(ast.NodeTransformer):
    def visit_Name(self, node):
        if node.id not in STUB_ALIASES:
            return node
        return self.visit(ast.parse(STUB_ALIASES[node.id], mode="eval").body)


def stated(text: str) -> ast.expr:
    return Unaliased().visit(ast.parse(text, mode="eval").body)


def as_typing(node, module):
    """The runtime annotation of the stated type `node`, with the mirror classes of `module`."""
    if isinstance(node, ast.Constant):
        return type(None)
    if isinstance(node, ast.Name):
        scalars = {"int": int, "bool": bool, "float": float, "str": str}
        scalars["datetime"] = datetime.datetime
        return scalars.get(node.id) or getattr(module, node.id)
    if isinstance(node, ast.BinOp):
        return Union[as_typing(node.left, module), as_typing(node.right, module)]
    items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    if node.value.id == "Literal":
        return Literal[tuple(e.value for e in items)]
    if len(items) == 2 and getattr(items[1], "value", None) is Ellipsis:
        return Tuple[as_typing(items[0], module), ...]  # noqa: UP006
    return Tuple[tuple(as_typing(i, module) for i in items)]  # noqa: UP006


def stub_tree(kind: str) -> ast.Module:
    path = support.REPO / "python/rusty_pptx/fast" / f"{kind}.pyi"
    return ast.parse(path.read_text("utf-8"))


@pytest.mark.parametrize("kind", sorted(MIRRORS))
def test_the_mirror_stub_states_every_field_and_its_type(kind):
    stub = {
        node.name: [
            (item.target.id, ast.dump(item.annotation))
            for item in node.body
            if isinstance(item, ast.AnnAssign) and item.target.id != "model_config"
        ]
        for node in stub_tree(kind).body
        if isinstance(node, ast.ClassDef)
    }
    assert set(stub) == set(EXPECTED) == set(SCHEMA)
    for name, fields in stub.items():
        wanted = [(f, ast.dump(stated(EXPECTED[name][f]))) for f in SCHEMA[name]]
        assert fields == wanted, name


@pytest.mark.parametrize("kind", sorted(MIRRORS))
def test_the_mirror_stub_overloads_from_native_once_for_each_class(kind):
    tree = stub_tree(kind)
    assert "from rusty_pptx import fast as _fast" in map(ast.unparse, tree.body)
    found = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            assert node.name == "from_native"
            assert [ast.unparse(d) for d in node.decorator_list] == ["overload"]
            (value,) = node.args.args
            found.append(
                (value.arg, ast.unparse(value.annotation), ast.unparse(node.returns))
            )
    assert sorted(found) == sorted(("value", f"_fast.{n}", n) for n in EXPECTED)


@pytest.mark.parametrize("kind", sorted(MIRRORS))
def test_the_mirror_classes_are_annotated_with_the_stated_types(kind):
    module = MIRRORS[kind]
    for name, types in EXPECTED.items():
        cls = getattr(module, name)
        if kind == "pydantic":
            found = [(f, i.annotation) for f, i in cls.model_fields.items()]
        else:
            hints = typing.get_type_hints(cls)
            found = [(f, hints[f]) for f in cls.__struct_fields__]
        wanted = [(f, as_typing(stated(types[f]), module)) for f in SCHEMA[name]]
        assert found == wanted, name


DEEP = """
import sys
from rusty_pptx import _native, fast
from rusty_pptx.fast import {kind} as mirror
from tests.fast.native_walk import SCHEMA

deck = fast.parse(sys.argv[1])
cur = next(shape for slide in deck.slides for shape in slide.shapes)
fields = {{f: getattr(cur, f) for f in SCHEMA["Shape"]}}
for _ in range(int(sys.argv[2])):
    cur = _native._fast_restore(1, "Shape", {{**fields, "shapes": (cur,)}})
out = mirror.from_native(cur)
depth = 0
while out.shapes:
    out, depth = out.shapes[0], depth + 1
print(depth)
"""


@pytest.mark.parametrize("kind", sorted(MIRRORS))
def test_from_native_converts_a_chain_far_deeper_than_any_parse_with_no_native_recursion(
    kind,
):
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            DEEP.format(kind=kind),
            str(support.DECK300),
            "100000",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
        env={**os.environ, "PYTHONPATH": str(support.REPO)},
    )
    assert done.returncode == 0, done.stderr[-400:]
    assert done.stdout.split() == ["100000"]
