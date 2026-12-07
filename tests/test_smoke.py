import importlib
import importlib.metadata
import pathlib

import pytest

from tests.lanes import expected_hook_names
from tests.oracle.harness import source_hash

pytestmark = pytest.mark.wheel

REPO_PYTHON_DIR = pathlib.Path(__file__).resolve().parent.parent / "python"


def test_version_and_origin():
    rusty_pptx = importlib.import_module("rusty_pptx")
    assert rusty_pptx.__version__ == importlib.metadata.version("rusty-pptx")
    assert rusty_pptx.__version__ == rusty_pptx._native.__version__

    native_file = pathlib.Path(rusty_pptx._native.__file__).resolve()
    assert not native_file.is_relative_to(REPO_PYTHON_DIR), native_file
    assert "site-packages" in native_file.parts, native_file


def test_release_build_has_no_test_hooks():
    native = importlib.import_module("rusty_pptx._native")
    assert native.__test_hooks__ is False
    assert sorted(expected_hook_names() & set(dir(native))) == []
    assert [n for n in dir(native) if n.endswith("_for_test")] == []


def test_installed_wheel_was_built_from_this_checkout():
    native = importlib.import_module("rusty_pptx._native")
    assert native.__source_hash__ == source_hash(), (
        "stale wheel: rebuild it from this checkout"
    )


def test_fast_parses_the_packaged_template():
    fast = importlib.import_module("rusty_pptx.fast")
    api = importlib.import_module("rusty_pptx.api")
    deck = fast.parse(api._default_pptx_path())
    assert deck.schema_version == 1
    assert deck.parts
    assert fast.parse.__module__ == "rusty_pptx.fast"
