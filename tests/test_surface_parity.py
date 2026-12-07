"""Every closed ledger row's signature and descriptor kind match what the candidate exposes.

contracts/public.json records the upstream signature of each callable and the descriptor kind
of each property; a ledger nobody compares against is documentation (Image.from_blob reported
`(*args, **kwargs)` and read-only properties were `getset_descriptor` through a green gate).
A row with evidence is closed. `contracts/surface-waivers.txt` is empty and stays empty: the
kit (`crates/rusty-pptx-kit-macros`) generates each signature and descriptor from the ledger, so a
closed row that differs is a binding to fix.
"""

from __future__ import annotations

import enum
import importlib
import inspect
import json
import pathlib
import shutil
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

from contracts_gen.common import jsonable, short_hash
from contracts_gen.public import class_facts

WAIVERS = REPO / "contracts" / "surface-waivers.txt"
DOC_GAPS = REPO / "contracts" / "docstring-gaps.txt"
CLASS_GAPS = REPO / "contracts" / "class-gaps.txt"
CALLABLES = {"method", "classmethod", "staticmethod", "function"}
SKIP = {"self", "cls"}
# No closed row may differ: the binding kit generates each signature and descriptor from the ledger.
PERMITTED_WAIVERS: frozenset[str] = frozenset()


def resolve(path: str):
    parts = path.split(".")
    for stop in range(len(parts), 0, -1):
        try:
            obj = importlib.import_module(".".join(["rusty_pptx", *parts[1:stop]]))
        except ImportError:
            continue
        break
    else:
        raise LookupError(path)
    owner = None
    for part in parts[stop:]:
        owner, obj = obj, inspect.getattr_static(obj, part)
    return owner, parts[-1], obj


def _renamed(node):
    keys = ("type", "class", "enum")
    if isinstance(node, dict):
        return {
            k: v.replace("rusty_pptx", "pptx", 1)
            if k in keys and isinstance(v, str) and v.startswith("rusty_pptx")
            else _renamed(v)
            for k, v in node.items()
        }
    if isinstance(node, list):
        return [_renamed(v) for v in node]
    return node


def encode_default(value):
    """A default as contracts/public.json records it: the generator's own encoder, with the
    candidate's package name read as upstream's."""
    return _renamed(jsonable(value))


def signature_problem(row, owner, name, static):
    try:
        target = getattr(owner, name) if owner is not None else static
        got = inspect.signature(target)
    except (TypeError, ValueError) as error:
        return f"no signature ({error})"
    have = [
        (
            p.name,
            p.kind.name,
            None
            if p.default is inspect.Parameter.empty
            else ("default", encode_default(p.default)),
        )
        for p in got.parameters.values()
        if p.name not in SKIP
    ]
    want = [
        (p["name"], p["kind"], ("default", p["default"]) if "default" in p else None)
        for p in row["signature"]["params"]
        if p["name"] not in SKIP
    ]
    return None if have == want else f"signature {have} != {want}"


def descriptor_problem(row, static):
    writable = row["kind"] == "property-rw"
    if isinstance(static, property) and (static.fset is not None) == writable:
        return None
    return f"{row['kind']} is a {type(static).__name__}"


def surface_problems(rows):
    problems = {}
    for row in rows:
        if not row.get("evidence"):
            continue
        kind = row["kind"]
        if kind not in CALLABLES | {"property-ro", "property-rw"}:
            continue
        try:
            owner, name, static = resolve(row["id"])
        except (LookupError, AttributeError):
            problems[row["id"]] = "missing"
            continue
        if kind in CALLABLES and "signature" in row:
            problem = signature_problem(row, owner, name, static)
        elif kind not in CALLABLES:
            problem = descriptor_problem(row, static)
        else:
            problem = None
        if problem:
            problems[row["id"]] = problem
    return problems


def load_rows():
    return json.loads((REPO / "contracts" / "public.json").read_text("utf-8"))["rows"]


def waived():
    lines = WAIVERS.read_text("utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def test_closed_rows_expose_the_recorded_signature_and_descriptor():
    problems = surface_problems(load_rows())
    new = {k: v for k, v in problems.items() if k not in waived()}
    assert not new, "closed rows differ from contracts/public.json:\n  " + "\n  ".join(
        f"{k}: {v}" for k, v in sorted(new.items())
    )


def test_no_waiver_is_added_beyond_the_pinned_ids():
    extra = sorted(waived() - PERMITTED_WAIVERS)
    assert not extra, (
        "contracts/surface-waivers.txt may only shrink; fix the binding instead of waiving:\n  "
        + "\n  ".join(extra)
    )


def test_a_waiver_is_removed_once_its_row_matches():
    stale = sorted(waived() - set(surface_problems(load_rows())))
    assert not stale, "delete from contracts/surface-waivers.txt:\n  " + "\n  ".join(
        stale
    )


# DIV-221: a public `__len__` or `__iter__` of a native collection is CPython's slot wrapper, whose
# `__doc__` cannot be set; it shows CPython's text, listed here by row.
_LEN, _ITER = "Return len(self).", "Implement iter(self)."
SLOT_WRAPPER_DOCS = {
    "pptx.shapes.autoshape.AdjustmentCollection.__len__": _LEN,
    "pptx.shapes.shapetree.SlidePlaceholders.__len__": _LEN,
    "pptx.shapes.shapetree._BaseShapes.__iter__": _ITER,
    "pptx.shapes.shapetree._BaseShapes.__len__": _LEN,
    "pptx.slide.SlideLayouts.__iter__": _ITER,
    "pptx.slide.SlideLayouts.__len__": _LEN,
    "pptx.slide.SlideMasters.__iter__": _ITER,
    "pptx.slide.SlideMasters.__len__": _LEN,
    "pptx.slide.Slides.__iter__": _ITER,
    "pptx.slide.Slides.__len__": _LEN,
    "pptx.table._CellCollection.__iter__": _ITER,
    "pptx.table._CellCollection.__len__": _LEN,
    "pptx.table._ColumnCollection.__len__": _LEN,
    "pptx.table._RowCollection.__len__": _LEN,
}


def doc_of(row):
    if row["kind"] == "module":
        name = ".".join(["rusty_pptx", *row["id"].split(".")[1:]])
        return importlib.import_module(name).__doc__
    _, _, static = resolve(row["id"])
    if isinstance(static, (staticmethod, classmethod)):
        static = static.__func__
    return static.__doc__


def doc_problems(rows):
    problems = {}
    for row in rows:
        if not row.get("doc_hash"):
            continue
        try:
            text = doc_of(row)
        except (ImportError, LookupError, AttributeError):
            problems[row["id"]] = "missing"
            continue
        got = short_hash(text)
        if row["id"] in SLOT_WRAPPER_DOCS:
            if text != SLOT_WRAPPER_DOCS[row["id"]]:
                problems[row["id"]] = "not the slot wrapper's text"
            continue
        if got != row["doc_hash"]:
            problems[row["id"]] = "no docstring" if got is None else "other text"
    return problems


def listed_gaps(path=DOC_GAPS):
    lines = path.read_text("utf-8").splitlines()
    pairs = (ln.split(": ", 1) for ln in lines if ln and not ln.startswith("#"))
    return {row: problem for row, problem in pairs}


def gap_changes(problems, listed):
    new = sorted(f"{k}: {v}" for k, v in problems.items() if listed.get(k) != v)
    stale = sorted(k for k in listed if k not in problems)
    return new, stale


def test_docstrings_match_the_ledger():
    new, stale = gap_changes(doc_problems(load_rows()), listed_gaps())
    assert not new, f"{len(new)} docstring(s) differ:\n  " + "\n  ".join(new)
    assert not stale, "delete from contracts/docstring-gaps.txt:\n  " + "\n  ".join(
        stale
    )


@pytest.mark.parametrize("path", [DOC_GAPS, CLASS_GAPS], ids=lambda path: path.name)
def test_no_gap_is_permitted(path):
    # Every gap is closed: a row listed again would let its regression pass.
    assert listed_gaps(path) == {}


@pytest.mark.parametrize("path", [DOC_GAPS, CLASS_GAPS], ids=lambda path: path.name)
def test_a_listed_gap_fails(path, tmp_path):
    planted = tmp_path / path.name
    planted.write_text(path.read_text("utf-8") + "pptx.planted: missing\n", "utf-8")
    with pytest.raises(AssertionError):
        test_no_gap_is_permitted(planted)


def test_the_gap_check_sees_a_new_a_changed_and_a_closed_gap():
    listed = {"a": "other text", "b": "no docstring"}
    assert gap_changes(dict(listed), listed) == ([], [])
    assert gap_changes({**listed, "c": "missing"}, listed) == (["c: missing"], [])
    assert gap_changes({"a": "no docstring", "b": "no docstring"}, listed) == (
        ["a: no docstring"],
        [],
    )
    assert gap_changes({"a": "other text"}, listed) == ([], ["b"])


def test_the_check_sees_a_missing_and_an_altered_docstring():
    row = next(r for r in load_rows() if r["id"] == "pptx.util")
    assert doc_problems([row]) == {}
    assert doc_problems([dict(row, doc_hash="0" * 16)]) == {"pptx.util": "other text"}
    gone = dict(row, id="pptx.util.no_such_name", kind="function")
    assert doc_problems([gone]) == {"pptx.util.no_such_name": "missing"}


def upstream_name(value):
    if isinstance(value, list):
        return [upstream_name(v) for v in value]
    if value.startswith("rusty_pptx."):
        return "pptx." + value.removeprefix("rusty_pptx.")
    return value


def class_difference(row, cls) -> str | None:
    """The class facts of the ledger row (qualified name, bases, MRO, equality, hash, protocol
    members, ABCs, metaclass) that `cls` does not have."""
    facts = {k: upstream_name(v) for k, v in class_facts(cls).items()}
    # The binding defines `__repr__` to word object's own text under the upstream module name
    # (`test_a_native_repr_is_object_s_text_under_the_upstream_name`).
    if "__repr__" not in row["protocols"]:
        facts["protocols"] = [p for p in facts["protocols"] if p != "__repr__"]
    if row["id"].startswith("pptx.types."):  # DIV-220
        row = json.loads(json.dumps(row).replace("typing_extensions.", "typing."))
    if sys.version_info < (3, 11):  # the ledger's `EnumType` is this `EnumMeta`
        row = dict(row, metaclass=row["metaclass"].replace("EnumType", "EnumMeta"))
    differs = [k for k, v in facts.items() if row[k] != v]
    if upstream_name(f"{cls.__module__}.{cls.__qualname__}") != row["id"]:
        differs.append("qualified name")
    return ", ".join(sorted(differs)) or None


def class_problems(rows):
    problems = {}
    for row in rows:
        if row["kind"] != "class":
            continue
        try:
            problem = class_difference(row, resolve(row["id"])[2])
        except (LookupError, AttributeError):
            problem = "missing"
        if problem:
            problems[row["id"]] = problem
    return problems


def test_classes_match_the_ledger():
    new, stale = gap_changes(class_problems(load_rows()), listed_gaps(CLASS_GAPS))
    assert not new, f"{len(new)} class(es) differ:\n  " + "\n  ".join(new)
    assert not stale, "delete from contracts/class-gaps.txt:\n  " + "\n  ".join(stale)


def test_the_class_check_sees_another_base_hash_and_name():
    row = next(r for r in load_rows() if r["id"] == "pptx.util.Length")
    cls = resolve(row["id"])[2]
    assert class_difference(row, cls) is None
    assert class_difference(dict(row, hash="unhashable"), cls) == "hash"
    assert class_difference(dict(row, id="pptx.util.Other"), cls) == "qualified name"

    class Length(cls):
        pass

    assert "mro" in class_difference(row, Length)


def test_a_native_repr_is_object_s_text_under_the_upstream_name(tmp_path):
    import rusty_pptx

    from tests.zoo import zoo

    corpus = REPO / "tests" / "corpus" / "upstream"

    class Candidate:
        name, root = "rusty_pptx", rusty_pptx

        def fixture(self, name):
            return shutil.copy(corpus / name, tmp_path / pathlib.Path(name).name)

        def fixture_bytes(self, name):
            return (corpus / name).read_bytes()

    added = {
        row["id"]
        for row in load_rows()
        if row["kind"] == "class"
        and "__repr__" not in row["protocols"]
        and "__repr__" in class_facts(resolve(row["id"])[2])["protocols"]
    }
    seen, wrong = 0, []
    for class_id, obj in zoo.instances(Candidate()):
        if class_id not in added:
            continue
        seen += 1
        cls = type(obj)
        name = upstream_name(f"{cls.__module__}.{cls.__qualname__}")
        if repr(obj).lower() != f"<{name} object at 0x{id(obj):x}>".lower():
            wrong.append(f"{class_id}: {obj!r}")
    assert seen > 70 and wrong == []


def test_package_namespace_matches_upstream():
    import pptx
    import rusty_pptx

    names = (
        "autoshape",
        "base",
        "connector",
        "graphfrm",
        "group",
        "picture",
        "placeholder",
        "shapetree",
    )
    assert [n for n in names if hasattr(rusty_pptx, n)] == [
        n for n in names if hasattr(pptx, n)
    ]


def test_the_check_sees_a_wrong_signature_and_a_wrong_descriptor():
    class Native:
        def method(self, *args, **kwargs): ...

        @property
        def readonly(self):
            return 1

    row = {
        "kind": "method",
        "signature": {
            "params": [
                {"name": "self", "kind": "POSITIONAL_OR_KEYWORD"},
                {"name": "x", "kind": "POSITIONAL_OR_KEYWORD"},
            ]
        },
    }
    assert signature_problem(row, Native, "method", None).startswith("signature")
    writable = {"kind": "property-rw"}
    assert descriptor_problem(writable, Native.__dict__["readonly"]) is not None
    assert (
        descriptor_problem({"kind": "property-ro"}, Native.__dict__["readonly"]) is None
    )


def test_the_check_compares_default_values_not_only_their_presence():
    class Native:
        def method(self, flag="WRONG_DEFAULT"): ...

    param = {"name": "flag", "kind": "POSITIONAL_OR_KEYWORD", "default": False}
    row = {"kind": "method", "signature": {"params": [param]}}
    assert "WRONG_DEFAULT" in signature_problem(row, Native, "method", None)
    param["default"] = "WRONG_DEFAULT"
    assert signature_problem(row, Native, "method", None) is None


def test_no_waiver_file_entry_exists():
    assert not waived(), "contracts/surface-waivers.txt must stay empty"


class _Color(enum.Enum):
    RED = 1


class _Length(int):
    pass


_Length.__module__ = "rusty_pptx.util"


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        "text",
        7,
        2**70,
        1.0,
        float("inf"),
        (1, 2.0),
        [1, "a"],
        frozenset({1, 2}),
        {3},
        b"blob",
        {"k": 1.0},
        int,
        _Color.RED,
    ],
    ids=repr,
)
def test_encode_default_agrees_with_the_ledger_encoder_on_every_encoding(value):
    assert encode_default(value) == jsonable(value)


def test_encode_default_reads_the_candidates_package_name_as_upstreams():
    assert encode_default(_Length(5)) == {"type": "pptx.util._Length", "int": 5}
    assert encode_default((_Length(5),)) == {
        "tuple": [{"type": "pptx.util._Length", "int": 5}]
    }
