"""Every public member's `__doc__` is python-pptx's, from the generated table
(`contracts/docstrings.json`, `scripts/gen_docstrings.py`), and no binding comment is one.

`tests/test_surface_parity.py` compares the rows that have a docstring upstream through the ledger's
hashes; this file adds the rows that have none, the very text this interpreter shows for upstream
(no normalising), and the declaration modules' last line. The rows of DIV-221, whose slot wrapper
shows CPython's text, are listed by name in `SLOT_WRAPPER_DOCS`.
"""

from __future__ import annotations

import ast
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

from tests.test_surface_parity import SLOT_WRAPPER_DOCS, load_rows
from tests.test_t30d_classes import probe

PACKAGE = REPO / "python" / "rusty_pptx"


def docstring_table(upstream_only=False):
    path = REPO / "contracts" / "docstrings.json"
    docs = json.loads(path.read_text("utf-8"))["docs"]
    if upstream_only:
        return {
            row: doc for row, doc in docs.items() if not row.startswith("pptx.fast")
        }
    return docs


def differences(upstream, ours):
    """The rows whose `__doc__` is not upstream's very text, as `row: (upstream's, ours)`."""
    return {
        row: (upstream[row], ours[row])
        for row in upstream
        if ours[row] != upstream[row]
    }


def test_each_docstring_is_upstreams_text_on_this_interpreter():
    upstream, ours = probe("oracle", "docs"), probe("candidate", "docs")
    assert set(upstream) == set(ours) == set(docstring_table(upstream_only=True))
    assert differences(upstream, ours) == {
        row: (upstream[row], text) for row, text in SLOT_WRAPPER_DOCS.items()
    }


def test_div_221_a_slot_wrapper_shows_cpythons_text():
    upstream, ours = probe("oracle", "docs"), probe("candidate", "docs")
    assert len(SLOT_WRAPPER_DOCS) == 14
    for row, text in SLOT_WRAPPER_DOCS.items():
        assert ours[row] == text and upstream[row] != text, row


def test_the_table_has_every_row_with_a_docstring_fact():
    rows = {
        row["id"]
        for row in load_rows()
        if "doc_hash" in row and row["kind"] != "enum-member"
    }
    assert set(docstring_table(upstream_only=True)) == rows


def test_the_comparison_sees_indentation_a_changed_and_an_invented_docstring():
    upstream = {"a": "\n    text\n    ", "b": "text", "c": None}
    assert differences(upstream, dict(upstream)) == {}
    ours = {"a": "\ntext\n", "b": "other", "c": "invented"}
    assert differences(upstream, ours) == {
        row: (upstream[row], ours[row]) for row in upstream
    }


def native_docs():
    """`(name, __doc__)` of each class, member and function of the extension module that a kit
    macro or the kit itself documents (a slot wrapper's text is CPython's own)."""
    from rusty_pptx import _native

    for name, value in sorted(vars(_native).items()):
        if name.startswith("__") or not callable(value):
            continue
        yield name, value.__doc__
        if not isinstance(value, type):
            continue
        for member, raw in sorted(vars(value).items()):
            # `__dict__`, `__weakref__` and `__new__` are CPython's, with its own texts.
            if member in (
                "__dict__",
                "__doc__",
                "__module__",
                "__new__",
                "__weakref__",
            ):
                continue
            if type(raw).__name__ == "wrapper_descriptor":
                continue
            if isinstance(raw, (staticmethod, classmethod)):
                raw = raw.__func__
            if callable(raw) or hasattr(raw, "__get__"):
                yield f"{name}.{member}", raw.__doc__


def test_no_rust_comment_is_a_docstring():
    upstream = set()
    for stored in docstring_table().values():
        upstream.update(stored if isinstance(stored, list) else [stored])
    foreign = {
        name: doc
        for name, doc in native_docs()
        if doc is not None
        and doc not in upstream
        and not name.startswith("_test")
        and ".__hash__" not in name
    }
    assert foreign == {}


def declarations_without_the_call(package=PACKAGE):
    modules = {row["id"] for row in load_rows() if row["kind"] == "module"}
    copies = {
        line.split("#")[0].strip()
        for line in (REPO / "contracts" / "value-type-copies.txt")
        .read_text("utf-8")
        .splitlines()
    }
    # spec.py is upstream's own text (tests/test_t17_spec_copy.py)
    copies.add("spec.py")
    wrong = []
    for path in sorted(package.rglob("*.py")):
        rel = path.relative_to(package)
        parts = list(rel.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        if rel.as_posix() in copies or ".".join(["pptx", *parts]) not in modules:
            continue
        body = ast.parse(path.read_text("utf-8")).body
        if ast.unparse(body[-1]) != "_native._apply_docstrings(__name__)":
            wrong.append(rel.as_posix())
    return wrong


def test_each_declaration_module_ends_by_taking_its_docstrings(tmp_path):
    assert declarations_without_the_call() == []
    (tmp_path / "slide.py").write_text("X = 1\n", "utf-8")
    assert declarations_without_the_call(tmp_path) == ["slide.py"]


def test_the_docstring_table_is_current():
    import gen_docstrings

    committed = (REPO / "contracts" / "docstrings.json").read_text("utf-8")
    if sys.version_info >= (3, 13):
        assert gen_docstrings.generate() == committed
