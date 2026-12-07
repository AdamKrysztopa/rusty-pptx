"""The test support layer imports and runs on every interpreter the abi3 wheel supports (3.9+)."""

import ast
import importlib
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
SUPPORT_SOURCES = sorted(
    [
        REPO / "conftest.py",
        REPO / "tests" / "lanes.py",
        *(REPO / "tests" / "oracle").glob("*.py"),
    ]
)


@pytest.mark.parametrize(
    "path", [p for p in SUPPORT_SOURCES if p.is_file()], ids=lambda p: p.name
)
def test_support_source_parses_with_the_39_grammar(path):
    ast.parse(path.read_text("utf-8"), str(path), feature_version=(3, 9))


@pytest.mark.parametrize("module", ["tests.lanes", "tests.oracle.plugin"])
def test_conftest_plugins_import(module):
    importlib.import_module(module)


class _Marked(complex):
    @property
    def real(self):
        return 99.0


def test_value_bases_read_a_subclass_instance_by_its_base_slots():
    from tests.oracle.outcome import _VALUE_BASES

    extract = {name: fn for _, name, fn in _VALUE_BASES}["complex"]
    assert extract(_Marked(1, 2)) == complex(1, 2)
    assert type(extract(_Marked(1, 2))) is complex
