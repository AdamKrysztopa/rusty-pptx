"""`contracts/fast.json` is what the Rust declarations say, and it drives the stubs.

The expected names and types come from `tests/fast/fields.py`, a statement of the schema that does
not read the ledger or the Rust source.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
import sys

import pytest
from rusty_pptx import _native, fast

from tests.fast import support
from tests.fast.fields import (
    BATCH,
    DIFF_FIELDS,
    DIFF_TYPES,
    EDIT_FIELDS,
    EDIT_FUNCTIONS,
    EDIT_TYPES,
    EXPORT_FIELDS,
    EXPORT_TYPES,
    FIELDS,
    FUNCTIONS,
    RESULT_CLASSES,
    TYPES,
)
from tests.fast.slide_fields import REPORT_TYPES, SLIDE_OPS

REPO = support.REPO
SCRIPT = REPO / "scripts" / "gen_fast_schema.py"
STUBS = REPO / "scripts" / "gen_stubs.py"
LEDGER = REPO / "contracts" / "fast.json"
SOURCES = (
    "crates/rusty-pptx-core/src/fast/model.rs",
    "crates/rusty-pptx-core/src/fast/json.rs",
    "crates/rusty-pptx-py/src/fast.rs",
    "contracts/fast.json",
    "contracts/fast-docstrings.json",
)

EXPECTED_FIELDS = {
    **FIELDS,
    **EXPORT_FIELDS,
    **DIFF_FIELDS,
    **EDIT_FIELDS,
    **{name: fields for name, (fields, _) in RESULT_CLASSES.items()},
    **{name: tuple(types) for name, types in REPORT_TYPES.items()},
}
EXPECTED_TYPES = {
    **TYPES,
    **EXPORT_TYPES,
    **DIFF_TYPES,
    **EDIT_TYPES,
    **{name: types for name, (_, types) in RESULT_CLASSES.items()},
    **REPORT_TYPES,
}


def ledger() -> dict:
    return json.loads(LEDGER.read_text("utf-8"))


def scratch(tmp_path: pathlib.Path) -> pathlib.Path:
    """A copy of the files the generator reads, with the outputs it checks."""
    root = tmp_path / "root"
    for rel in SOURCES:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / rel, root / rel)
    shutil.copytree(
        REPO / "crates/rusty-pptx-py/src/fast",
        root / "crates/rusty-pptx-py/src/fast",
        dirs_exist_ok=True,
    )
    shutil.copytree(
        REPO / "python/rusty_pptx/fast",
        root / "python/rusty_pptx/fast",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return root


def run(root: pathlib.Path, *args: str, script: pathlib.Path = SCRIPT):
    return subprocess.run(
        [sys.executable, str(script), "--root", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def edit(path: pathlib.Path, old: str, new: str) -> None:
    text = path.read_text("utf-8")
    assert text.count(old) == 1, (path.name, old)
    path.write_text(text.replace(old, new), "utf-8")


def git(root: pathlib.Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=True,
        env={
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
            "HOME": str(root),
            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        },
    )
    return done.stdout


def committed(root: pathlib.Path) -> None:
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")


def test_the_ledger_names_exactly_the_classes_and_fields_of_the_independent_table():
    classes = {c["name"]: c for c in ledger()["classes"]}
    assert set(classes) == set(EXPECTED_FIELDS)
    for name, cls in classes.items():
        assert tuple(f["name"] for f in cls["fields"]) == EXPECTED_FIELDS[name], name
        assert {f["name"]: f["type"] for f in cls["fields"]} == EXPECTED_TYPES[name], (
            name
        )


def test_the_ledger_covers_every_native_class_of_the_module():
    declared = {
        name
        for name, value in vars(fast).items()
        if isinstance(value, type)
        and value.__module__ == "rusty_pptx.fast"
        and name != "ParseError"
    }
    assert declared == {c["name"] for c in ledger()["classes"]}


def test_the_ledger_functions_are_the_module_functions():
    names = {f["name"] for f in ledger()["functions"]}
    assert names == {*FUNCTIONS, "diff", *EDIT_FUNCTIONS, *BATCH, *SLIDE_OPS}
    assert names <= set(fast.__all__)


def test_a_clean_tree_passes_the_check():
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "fast schema current" in done.stdout


def test_the_check_names_a_ledger_that_is_stale(tmp_path):
    root = scratch(tmp_path)
    assert run(root, "--check").returncode == 0
    edit(
        root / "contracts/fast.json",
        '"name": "level",\n     "type": "int"',
        '"name": "level",\n     "type": "str"',
    )
    stale = run(root, "--check")
    assert stale.returncode == 1
    assert "contracts/fast.json is stale" in stale.stderr


def test_the_check_names_a_missing_ledger(tmp_path):
    root = scratch(tmp_path)
    (root / "contracts/fast.json").unlink()
    missing = run(root, "--check")
    assert missing.returncode == 1
    assert "contracts/fast.json is missing" in missing.stderr


def test_a_model_field_the_binding_class_lacks_fails_the_check(tmp_path):
    root = scratch(tmp_path)
    edit(
        root / "crates/rusty-pptx-core/src/fast/model.rs",
        "pub struct RunModel {\n",
        "pub struct RunModel {\n    pub extra: i64,\n",
    )
    done = run(root, "--check")
    assert done.returncode == 1
    assert "Run" in done.stderr and "extra" in done.stderr


def test_a_binding_field_of_an_unknown_type_fails_the_check(tmp_path):
    root = scratch(tmp_path)
    edit(
        root / "crates/rusty-pptx-py/src/fast.rs",
        "        level: i64,\n        text: Py<PyString>,\n        runs: Py<PyTuple>,",
        "        level: i64,\n        text: Py<PyString>,\n        runs: Py<PyTuple>,\n        spare: Vec<String>,",
    )
    done = run(root, "--check")
    assert done.returncode == 1
    assert "Paragraph.spare" in done.stderr


def test_a_binding_class_a_rust_field_type_contradicts_fails_the_check(tmp_path):
    root = scratch(tmp_path)
    edit(
        root / "crates/rusty-pptx-py/src/fast.rs",
        "        level: i64,\n        text: Py<PyString>,",
        "        level: bool,\n        text: Py<PyString>,",
    )
    done = run(root, "--check")
    assert done.returncode == 1
    assert "Paragraph.level" in done.stderr


def test_the_obsolete_module_files_fail_the_check(tmp_path):
    root = scratch(tmp_path)
    (root / "python/rusty_pptx/fast.pyi").write_text("# old\n", "utf-8")
    done = run(root, "--check")
    assert done.returncode == 1
    assert "python/rusty_pptx/fast.pyi is obsolete" in done.stderr


def test_a_stale_stub_names_its_file(tmp_path):
    package = tmp_path / "package"
    shutil.copytree(
        REPO / "python" / "rusty_pptx",
        package,
        ignore=shutil.ignore_patterns("*.py", "*.pyc", "templates", "__pycache__"),
    )

    def check():
        return subprocess.run(
            [sys.executable, str(STUBS), "--check", "--package", str(package)],
            capture_output=True,
            text=True,
            check=False,
        )

    assert check().returncode == 0
    stub = package / "fast" / "__init__.pyi"
    original = stub.read_text("utf-8")
    stub.write_text(
        original.replace(
            "def slide_width(self) -> int | None", "def slide_width(self) -> int"
        )
    )
    wrong = check()
    assert wrong.returncode == 1 and "fast/__init__.pyi" in wrong.stderr
    stub.write_text(original)
    (package / "fast.pyi").write_text(original)
    obsolete = check()
    assert obsolete.returncode == 1 and "fast.pyi" in obsolete.stderr


def test_a_breaking_change_at_the_same_version_fails_even_when_the_outputs_are_regenerated(
    tmp_path,
):
    root = scratch(tmp_path)
    committed(root)
    edit(
        root / "crates/rusty-pptx-core/src/fast/model.rs",
        "pub struct RelModel {\n    pub r_id: String,\n    pub reltype: String,\n",
        "pub struct RelModel {\n    pub r_id: String,\n",
    )
    edit(
        root / "crates/rusty-pptx-py/src/fast.rs",
        "        r_id: Py<PyString>,\n        reltype: Py<PyString>,\n        target: Py<PyString>,",
        "        r_id: Py<PyString>,\n        target: Py<PyString>,",
    )
    assert run(root).returncode == 0
    assert run(root, "--check").returncode == 0
    broken = run(root, "--check", "--base", "HEAD")
    assert broken.returncode == 1
    assert "Relationship.reltype is gone" in broken.stderr
    assert "needs schema_version 2" in broken.stderr


def test_the_same_change_at_the_next_version_passes(tmp_path):
    root = scratch(tmp_path)
    committed(root)
    edit(
        root / "crates/rusty-pptx-core/src/fast/model.rs",
        "pub struct RelModel {\n    pub r_id: String,\n    pub reltype: String,\n",
        "pub struct RelModel {\n    pub r_id: String,\n",
    )
    edit(
        root / "crates/rusty-pptx-py/src/fast.rs",
        "        r_id: Py<PyString>,\n        reltype: Py<PyString>,\n        target: Py<PyString>,",
        "        r_id: Py<PyString>,\n        target: Py<PyString>,",
    )
    edit(
        root / "crates/rusty-pptx-core/src/fast/json.rs",
        "pub const SCHEMA_VERSION: i64 = 1;",
        "pub const SCHEMA_VERSION: i64 = 2;",
    )
    assert run(root).returncode == 0
    done = run(root, "--check", "--base", "HEAD")
    assert done.returncode == 0, done.stderr


def test_a_changed_field_type_needs_the_increment_too(tmp_path):
    root = scratch(tmp_path)
    committed(root)
    edit(
        root / "crates/rusty-pptx-core/src/fast/model.rs",
        "pub struct PlaceholderModel {\n    pub ty: &'static str,\n    pub idx: i64,",
        "pub struct PlaceholderModel {\n    pub ty: &'static str,\n    pub idx: Option<i64>,",
    )
    edit(
        root / "crates/rusty-pptx-py/src/fast.rs",
        "        r#type: Py<PyString>,\n        idx: i64,",
        "        r#type: Py<PyString>,\n        idx: Option<i64>,",
    )
    assert run(root).returncode == 0
    done = run(root, "--check", "--base", "HEAD")
    assert done.returncode == 1
    assert "Placeholder.idx changed" in done.stderr


def own_generator(root: pathlib.Path) -> pathlib.Path:
    """The generator inside `root`, for a test that edits its tables."""
    (root / "scripts").mkdir()
    for name in ("gen_fast_schema.py", "fast_schema.py"):
        shutil.copy(REPO / "scripts" / name, root / "scripts" / name)
    return root / "scripts" / "gen_fast_schema.py"


def bump_version(root: pathlib.Path) -> None:
    edit(
        root / "crates/rusty-pptx-core/src/fast/json.rs",
        "pub const SCHEMA_VERSION: i64 = 1;",
        "pub const SCHEMA_VERSION: i64 = 2;",
    )


@pytest.mark.parametrize("version", [1, 2])
def test_a_narrowed_alias_needs_the_increment(tmp_path, version):
    root = scratch(tmp_path)
    script = own_generator(root)
    committed(root)
    edit(
        root / "scripts" / "fast_schema.py",
        '"_Value": "str | int | float | None",',
        '"_Value": "str | int | None",',
    )
    if version == 2:
        bump_version(root)
    assert run(root, script=script).returncode == 0
    done = run(root, "--check", "--base", "HEAD", script=script)
    if version == 2:
        assert done.returncode == 0, done.stderr
    else:
        assert done.returncode == 1, done.stdout
        assert "ShapeChange.fields changed" in done.stderr
        assert "needs schema_version 2" in done.stderr


def test_an_unnecessary_increment_fails(tmp_path):
    root = scratch(tmp_path)
    committed(root)
    edit(
        root / "crates/rusty-pptx-core/src/fast/json.rs",
        "pub const SCHEMA_VERSION: i64 = 1;",
        "pub const SCHEMA_VERSION: i64 = 2;",
    )
    assert run(root).returncode == 0
    done = run(root, "--check", "--base", "HEAD")
    assert done.returncode == 1
    assert "nothing breaks" in done.stderr


def test_a_field_added_to_an_existing_class_keeps_the_version_only_with_a_restore_default(
    tmp_path,
):
    root = scratch(tmp_path)
    committed(root)
    model = root / "crates/rusty-pptx-core/src/fast/model.rs"
    edit(
        model,
        "pub struct PlaceholderModel {\n",
        "pub struct PlaceholderModel {\n    pub extra: bool,\n",
    )
    edit(
        root / "crates/rusty-pptx-py/src/fast.rs",
        "        r#type: Py<PyString>,\n        idx: i64,",
        "        r#type: Py<PyString>,\n        idx: i64,\n        extra: bool,",
    )
    assert run(root).returncode == 0
    done = run(root, "--check", "--base", "HEAD")
    assert done.returncode == 1
    assert (
        "Placeholder.extra is new on an existing class and has no restore default"
        in done.stderr
    )


def add_placeholder_field(root: pathlib.Path, default: str | None) -> None:
    """`Placeholder.extra: bool`, with the restore default `default` when one is given."""
    edit(
        root / "crates/rusty-pptx-core/src/fast/model.rs",
        "pub struct PlaceholderModel {\n",
        "pub struct PlaceholderModel {\n    pub extra: bool,\n",
    )
    edit(
        root / "crates/rusty-pptx-py/src/fast.rs",
        "        r#type: Py<PyString>,\n        idx: i64,",
        "        r#type: Py<PyString>,\n        idx: i64,\n        extra: bool,",
    )
    if default is not None:
        set_restore_defaults(root, f'{{("Placeholder", "extra"): {default}}}')


def set_restore_defaults(root: pathlib.Path, value: str, old: str = "{}") -> None:
    """Adds `value` to the generator's restore defaults, in place of the `old` it added before."""

    def lines(added: str) -> str:
        update = "" if added == "{}" else f"RESTORE_DEFAULTS.update({added})\n"
        return f"{update}\n\nclass SchemaError(Exception):\n"

    edit(root / "scripts" / "fast_schema.py", lines(old), lines(value))


@pytest.mark.parametrize("default", ["None", "0", "()"])
def test_a_restore_default_the_field_type_rejects_is_refused(tmp_path, default):
    root = scratch(tmp_path)
    script = own_generator(root)
    add_placeholder_field(root, default)
    done = run(root, script=script)
    assert done.returncode == 1, done.stdout
    assert f"Placeholder.extra: restore default {default} is not a value of `bool`" in (
        done.stderr
    )


def test_a_float_zero_is_not_a_restore_default(tmp_path):
    root = scratch(tmp_path)
    script = own_generator(root)
    set_restore_defaults(root, '{("Shape", "rotation"): 0.0}')
    done = run(root, script=script)
    assert done.returncode == 1, done.stdout
    assert "Shape.rotation: restore default 0.0 is not a value of" in done.stderr


def test_a_usable_restore_default_keeps_the_version(tmp_path):
    root = scratch(tmp_path)
    script = own_generator(root)
    committed(root)
    add_placeholder_field(root, "False")
    assert run(root, script=script).returncode == 0
    done = run(root, "--check", "--base", "HEAD", script=script)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("version", [1, 2])
def test_a_field_with_no_default_needs_the_increment(tmp_path, version):
    root = scratch(tmp_path)
    script = own_generator(root)
    committed(root)
    add_placeholder_field(root, None)
    if version == 2:
        bump_version(root)
    assert run(root, script=script).returncode == 0
    done = run(root, "--check", "--base", "HEAD", script=script)
    assert done.returncode == (version == 1), done.stderr


@pytest.mark.parametrize("version", [1, 2])
def test_a_withdrawn_restore_default_needs_the_increment(tmp_path, version):
    # The base has the field with a default, so version 1 pickles without it exist.
    root = scratch(tmp_path)
    script = own_generator(root)
    add_placeholder_field(root, "False")
    assert run(root, script=script).returncode == 0
    committed(root)
    set_restore_defaults(root, "{}", old='{("Placeholder", "extra"): False}')
    if version == 2:
        bump_version(root)
    assert run(root, script=script).returncode == 0
    done = run(root, "--check", "--base", "HEAD", script=script)
    if version == 2:
        assert done.returncode == 0, done.stderr
    else:
        assert done.returncode == 1, done.stdout
        assert "Placeholder.extra lost or changed its restore default" in done.stderr
        assert "needs schema_version 2" in done.stderr


def test_a_removed_class_needs_the_increment(tmp_path):
    root = scratch(tmp_path)
    committed(root)
    text = json.loads((root / "contracts/fast.json").read_text("utf-8"))
    base = json.loads((root / "contracts/fast.json").read_text("utf-8"))
    text["classes"] = [c for c in text["classes"] if c["name"] != "SlideRef"]
    sys.path.insert(0, str(REPO / "scripts"))
    import fast_schema

    problems = fast_schema.compare(base, text)
    assert any("class SlideRef is gone" in p for p in problems)
    text["schema_version"] = 2
    assert fast_schema.compare(base, text) == []


def test_an_added_class_keeps_the_version():
    sys.path.insert(0, str(REPO / "scripts"))
    import fast_schema

    base = ledger()
    current = json.loads(json.dumps(base))
    current["classes"].append(
        {"name": "Extra", "fields": [{"name": "x", "type": "int"}], "methods": []}
    )
    assert fast_schema.compare(base, current) == []


def test_a_base_without_a_ledger_permits_the_first_version_only(tmp_path):
    root = scratch(tmp_path)
    (root / "README").write_text("x\n")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "README")
    git(root, "commit", "-q", "-m", "base")
    assert run(root, "--check", "--base", "HEAD").returncode == 0
    edit(
        root / "crates/rusty-pptx-core/src/fast/json.rs",
        "pub const SCHEMA_VERSION: i64 = 1;",
        "pub const SCHEMA_VERSION: i64 = 2;",
    )
    assert run(root).returncode == 0
    done = run(root, "--check", "--base", "HEAD")
    assert done.returncode == 1
    assert "first one is schema_version 1" in done.stderr


def test_an_unresolved_base_is_an_error(tmp_path):
    root = scratch(tmp_path)
    committed(root)
    done = run(root, "--check", "--base", "no-such-ref")
    assert done.returncode == 1
    assert "not a commit of this repository" in done.stderr


def test_every_entry_point_that_emits_a_deck_says_version_one():
    json_text = (REPO / "crates/rusty-pptx-core/src/fast/json.rs").read_text("utf-8")
    constant = int(
        re.search(r"pub const SCHEMA_VERSION: i64 = (\d+);", json_text).group(1)
    )
    deck = fast.parse(support.DECK300)
    assert (
        constant
        == ledger()["schema_version"]
        == fast.SCHEMA_VERSION
        == _native._FAST_SCHEMA_VERSION
        == deck.schema_version
        == _native._fast_open(support.DECK300).header().schema_version
        == json.loads(deck.to_json())["schema_version"]
        == json.loads(_native._fast_parse_json(support.DECK300))["schema_version"]
        == json.loads(fast.to_json(support.DECK300))["schema_version"]
        == 1
    )


@pytest.mark.parametrize("name", sorted(EXPECTED_FIELDS))
def test_the_runtime_class_has_the_ledger_fields_as_read_only_properties(name):
    cls = getattr(fast, name)
    fields = EXPECTED_FIELDS[name]
    public = [m for m in vars(cls) if not m.startswith("_")]
    extra = {"Deck": ["to_dict", "to_json"], "ChartData": ["to_csv"]}.get(name, [])
    assert sorted(public) == sorted([*fields, *extra])


def test_the_check_names_a_missing_and_an_orphan_docstring_row(tmp_path):
    root = scratch(tmp_path)
    committed(root)
    assert run(root, "--check").returncode == 0
    path = root / "contracts/fast-docstrings.json"
    data = json.loads(path.read_text("utf-8"))
    del data["docs"]["pptx.fast.Deck.slides"]
    data["docs"]["pptx.fast.Gone"] = "x"
    path.write_text(json.dumps(data, indent=1) + "\n", "utf-8")
    done = run(root, "--check")
    assert done.returncode == 1
    assert "contracts/fast-docstrings.json is stale" in done.stderr


def test_the_generator_keeps_written_texts_and_fills_a_new_row(tmp_path):
    root = scratch(tmp_path)
    path = root / "contracts/fast-docstrings.json"
    data = json.loads(path.read_text("utf-8"))
    data["docs"]["pptx.fast.parse"] = "Written."
    del data["docs"]["pptx.fast.Deck.slides"]
    data["docs"]["pptx.fast.Gone"] = "x"
    path.write_text(json.dumps(data), "utf-8")
    assert run(root).returncode == 0
    docs = json.loads(path.read_text("utf-8"))["docs"]
    assert docs["pptx.fast.parse"] == "Written."
    assert docs["pptx.fast.Deck.slides"].startswith("TODO(docs)")
    assert "pptx.fast.Gone" not in docs


def test_the_base_ref_can_come_from_the_environment(tmp_path, monkeypatch):
    root = scratch(tmp_path)
    committed(root)
    monkeypatch.setenv("FAST_SCHEMA_BASE", "HEAD")
    assert run(root, "--check").returncode == 0
    path = root / "contracts/fast.json"
    base = json.loads(path.read_text("utf-8"))
    base["classes"][0]["fields"].append({"name": "gone", "type": "int"})
    path.write_text(json.dumps(base, indent=1) + "\n", "utf-8")
    git(root, "commit", "-q", "-am", "a base with one field more")
    git(root, "checkout", "-q", "HEAD~1", "--", "contracts/fast.json")
    done = run(root, "--check")
    assert done.returncode == 1
    assert "gone" in done.stderr
