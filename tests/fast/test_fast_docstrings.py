"""The FAST docstrings: one row per public name in `contracts/fast-docstrings.json`, merged into
`contracts/docstrings.json`, and read from the table at import, with every signature and
descriptor of the native objects unchanged."""

from __future__ import annotations

import functools
import importlib
import inspect
import json
import pathlib
import shutil
import subprocess
import sys

import pytest
from rusty_pptx import fast

from tests.fast import support

REPO = support.REPO
sys.path.insert(0, str(REPO / "scripts"))

import fast_schema
import gen_docstrings

LEDGER = json.loads((REPO / fast_schema.LEDGER).read_text("utf-8"))
SOURCE = json.loads((REPO / fast_schema.FAST_DOCS).read_text("utf-8"))["docs"]
TABLE = json.loads((REPO / "contracts" / "docstrings.json").read_text("utf-8"))["docs"]
ROWS = sorted(SOURCE)


def resolve(row: str):
    names = row.split(".")[2:]
    module = importlib.import_module("rusty_pptx.fast")
    if names and names[0] in fast_schema.MIRRORS:
        module = importlib.import_module(f"rusty_pptx.fast.{names.pop(0)}")
    obj = module
    for name in names:
        obj = getattr(obj, name)
    return obj


def text_of(row: str) -> str:
    value = TABLE[row]
    return (
        value
        if isinstance(value, str)
        else value[1 if sys.version_info >= (3, 13) else 0]
    )


def test_the_rows_are_exactly_the_names_the_ledger_declares():
    assert set(SOURCE) == set(fast_schema.doc_ids(LEDGER))
    assert {r for r in TABLE if r.startswith("pptx.fast")} == set(SOURCE)
    classes = len(LEDGER["classes"])
    fields = sum(len(c["fields"]) for c in LEDGER["classes"])
    methods = sum(len(c["methods"]) for c in LEDGER["classes"])
    functions = len(LEDGER["functions"])
    assert len(SOURCE) == (
        1 + 1 + functions + classes + fields + methods + 2 * (2 + classes)
    )


@pytest.mark.parametrize("row", ROWS)
def test_each_row_is_the_docstring_of_its_name_on_this_interpreter(row):
    assert resolve(row).__doc__ == text_of(row)


def test_a_native_descriptor_and_function_keep_their_signature_and_behaviour():
    deck = fast.parse(support.DECK300)
    assert type(fast.Deck.slides).__name__ == "getset_descriptor"
    assert fast.Deck.slides.__get__(deck) is deck.slides
    with pytest.raises(AttributeError):
        deck.slides = ()
    assert fast.Deck.to_dict.__text_signature__ == "($self)"
    assert deck.to_dict()["schema_version"] == 1
    assert fast.Deck.to_json(deck) == deck.to_json()
    assert (
        str(inspect.signature(fast.parse)) == "(src, *, strict=False, effective=False)"
    )
    assert fast.parse.__module__ == "rusty_pptx.fast"
    assert fast.parse(support.DECK300) == deck
    assert type(fast.ChartData.to_csv).__name__ == "method_descriptor"


def test_the_mirror_functions_and_classes_read_the_table():
    from rusty_pptx.fast import msgspec as mirror_msgspec
    from rusty_pptx.fast import pydantic as mirror_pydantic

    for module in (mirror_pydantic, mirror_msgspec):
        assert module.from_native.__doc__ == text_of(
            f"pptx.fast.{module.__name__.rsplit('.', 1)[1]}.from_native"
        )
        assert module.from_native.__name__ == "from_native"
        assert module.Deck.__doc__ == text_of(
            f"pptx.fast.{module.__name__.rsplit('.', 1)[1]}.Deck"
        )


def scratch(tmp_path: pathlib.Path) -> pathlib.Path:
    for rel in (fast_schema.LEDGER, fast_schema.FAST_DOCS):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / rel, target)
    return tmp_path


def rewrite(root: pathlib.Path, edit) -> None:
    path = root / fast_schema.FAST_DOCS
    data = json.loads(path.read_text("utf-8"))
    edit(data["docs"])
    path.write_text(json.dumps(data), "utf-8")


def test_a_missing_row_is_refused(tmp_path):
    root = scratch(tmp_path)
    rewrite(root, lambda docs: docs.pop("pptx.fast.Deck.slides"))
    with pytest.raises(SystemExit, match=r"missing rows \['pptx.fast.Deck.slides'\]"):
        gen_docstrings.fast_rows(root)


def test_an_orphan_row_is_refused(tmp_path):
    root = scratch(tmp_path)
    rewrite(root, lambda docs: docs.update({"pptx.fast.Gone": "x"}))
    with pytest.raises(SystemExit, match=r"orphan rows \['pptx.fast.Gone'\]"):
        gen_docstrings.fast_rows(root)


@pytest.mark.parametrize("bad", ["", None, 3, ["a", "b"]])
def test_a_row_that_is_not_text_is_refused(tmp_path, bad):
    root = scratch(tmp_path)
    rewrite(root, lambda docs: docs.update({"pptx.fast.parse": bad}))
    with pytest.raises(SystemExit, match="non-empty string"):
        gen_docstrings.fast_rows(root)


@functools.cache
def oracle_version() -> tuple[int, int]:
    done = subprocess.run(
        [support.oracle_python(), "-c", "import sys;print(*sys.version_info[:2])"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    major, minor = done.stdout.split()
    return int(major), int(minor)


def on_the_generator(code: str, *args: str) -> str:
    """`code` run by the 3.13 interpreter the generator needs, with `scripts/` importable."""
    if oracle_version() < (3, 13):
        pytest.skip("the generator needs 3.13; CI's 3.9 job builds the oracle with 3.9")
    setup = (
        "import json, pathlib, sys;"
        f"sys.path.insert(0, {str(REPO / 'scripts')!r});import gen_docstrings;"
    )
    done = subprocess.run(
        [support.oracle_python(), "-c", setup + code, *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr[-600:]
    return done.stdout


def test_an_indented_text_is_stored_as_both_forms_the_interpreters_show(tmp_path):
    root = scratch(tmp_path)
    text = "Summary.\n\n    Detail on the next lines.\n    More detail.\n    "
    rewrite(root, lambda docs: docs.update({"pptx.fast.parse": text}))
    rows = json.loads(
        on_the_generator(
            "print(json.dumps(gen_docstrings.fast_rows(pathlib.Path(sys.argv[1]))))",
            str(root),
        )
    )
    raw, stored = rows["pptx.fast.parse"]
    assert raw == text
    assert stored == "Summary.\n\nDetail on the next lines.\nMore detail.\n"
    assert rows["pptx.fast.Deck"] == SOURCE["pptx.fast.Deck"]


def test_a_new_ledger_name_gets_the_placeholder_and_a_written_text_stays(tmp_path):
    root = scratch(tmp_path)
    rewrite(root, lambda docs: docs.update({"pptx.fast.parse": "Written."}))
    ledger = json.loads((root / fast_schema.LEDGER).read_text("utf-8"))
    ledger["classes"][0]["fields"].append({"name": "extra", "type": "int"})
    docs = json.loads(fast_schema.render_docs(ledger, root))["docs"]
    name = f"pptx.fast.{ledger['classes'][0]['name']}.extra"
    assert docs[name] == fast_schema.PLACEHOLDER
    assert docs["pptx.fast.parse"] == "Written."
    assert set(docs) == set(fast_schema.doc_ids(ledger))


def check_table(path: pathlib.Path) -> str:
    return on_the_generator(
        "print(gen_docstrings.main(['--check', '--out', sys.argv[1]]))", str(path)
    ).strip()


def test_the_check_names_the_stale_docstring_table(tmp_path):
    out = tmp_path / "docstrings.json"
    shutil.copy(REPO / "contracts" / "docstrings.json", out)
    assert check_table(out) == "0"
    text = out.read_text("utf-8")
    data = json.loads(text)
    assert gen_docstrings.dump_json(data) == text
    del data["docs"]["pptx.fast.Deck.slides"]
    out.write_text(gen_docstrings.dump_json(data), "utf-8")
    assert check_table(out) == "1"
