"""The recipe snippets the T29 scenarios run are the ones in `contracts/recipes.toml`."""

import pathlib
import re

import pytest

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = pytest.importorskip("tomli")

REPO = pathlib.Path(__file__).resolve().parent.parent
SCENARIO = REPO / "tests" / "oracle" / "scenarios" / "test_slide_recipes.py"

OWNED = {
    "delete_slide": "DELETE",
    "reorder_slide": "REORDER",
    "duplicate_slide": "DUPLICATE",
    "duplicate_slide_1_0": "DUPLICATE_1_0",
    "shape_hyperlink": "SHAPE_HYPERLINK",
    "notes_text": "NOTES_TEXT",
}


def recipes():
    with open(REPO / "contracts" / "recipes.toml", "rb") as f:
        return {r["id"]: r for r in tomllib.load(f)["recipe"]}


def scenario_snippets():
    text = SCENARIO.read_text("utf-8")
    found = {}
    for name in OWNED.values():
        match = re.search(rf'^{name} = """(.*?)"""$', text, re.DOTALL | re.MULTILINE)
        assert match, name
        found[name] = match.group(1)
    return found


def lines(text):
    return [
        line.removeprefix(">>> ").removeprefix("... ").rstrip()
        for line in text.strip("\n").splitlines()
    ]


@pytest.mark.parametrize("recipe_id", sorted(OWNED))
def test_the_scenario_runs_the_recipe_as_written(recipe_id):
    recipe = recipes()[recipe_id]
    assert recipe["owner"] == "T29"
    assert lines(scenario_snippets()[OWNED[recipe_id]]) == lines(recipe["snippet"])


def test_every_recipe_t29_owns_is_run_by_a_scenario():
    owned = {rid for rid, r in recipes().items() if r["owner"] == "T29"}
    assert owned == set(OWNED)
