import builtins
import copy
import io
import pathlib
import types

import pytest
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.oxml.xmlchemy import OxmlElement

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = pytest.importorskip("tomli")


REPO = pathlib.Path(__file__).resolve().parent.parent
with open(REPO / "contracts" / "recipes.toml", "rb") as f:
    RECIPES = tomllib.load(f)["recipe"]


def snippet_code(text):
    lines = []
    for line in text.strip("\n").splitlines():
        lines.append(line.removeprefix(">>> ").removeprefix("... "))
    return "\n".join(lines)


def run(code, namespace):
    exec(code, namespace)  # noqa: S102  recipes are snippets of python-pptx user code


def test_every_recalled_recipe_is_checked():
    for recipe in RECIPES:
        if recipe["source"] == "recalled":
            assert "check_assert" in recipe, recipe["id"]


@pytest.mark.parametrize("recipe", RECIPES, ids=[r["id"] for r in RECIPES])
def test_recipe_runs_on_python_pptx(recipe, tmp_path, monkeypatch, capsys):
    if "check_assert" not in recipe:
        pytest.skip("recipe has no executable check")
    monkeypatch.chdir(tmp_path)
    namespace = {
        "__builtins__": builtins,
        "Presentation": Presentation,
        "MSO_SHAPE": MSO_SHAPE,
        "OxmlElement": OxmlElement,
        "copy": copy,
        "io": io,
        "types": types,
        "corpus": lambda name: str(REPO / "tests" / "corpus" / "upstream" / name),
        "fixture": lambda name: str(REPO / "features" / "steps" / "test_files" / name),
    }
    run(recipe.get("check_setup", ""), namespace)
    expected = recipe.get("check_raises")
    if expected:
        name, _, match = expected.partition(":")
        with pytest.raises(getattr(builtins, name), match=match.strip() or None):
            run(snippet_code(recipe["snippet"]), namespace)
            run(recipe["check_assert"], namespace)
        return
    run(snippet_code(recipe["snippet"]), namespace)
    run(recipe["check_assert"], namespace)
