"""Every Python block of README.md and of the agent skill runs against small decks in an empty
directory, on the installed wheel; a README block also prints what its job should find there."""

from __future__ import annotations

import base64
import contextlib
import io
import pathlib
import re
import runpy

import pytest

pytestmark = pytest.mark.wheel

REPO = pathlib.Path(__file__).resolve().parent.parent
README = (REPO / "README.md").read_text("utf-8")
BLOCK = re.compile(r"<!-- example: (\w+) -->\n```python\n(.*?)\n```\n", re.DOTALL)
EXAMPLES = dict(BLOCK.findall(README))
SKILL = (REPO / "docs" / "agents" / "rusty-pptx" / "SKILL.md").read_text("utf-8")
RECIPES = re.findall(r"^```python\n(.*?)\n```$", SKILL, re.DOTALL | re.MULTILINE)
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/"
    "iZk9HQAAAABJRU5ErkJggg=="
)
# What each block must print: a block that runs and finds nothing is a broken example.
PRINTS = {
    "compatible": ["Quarterly budget"],
    "parse": ["0 ", "The budget is tight"],
    "extract_text": ["Quarterly budget", "Say the budget twice"],
    "export": ["Quarterly budget", "schema_version"],
    "search": ["0 0 ", "1 0 ", "budget"],
    "replace_text": ["3 (3, 0)"],
    "fill_template": ["5 2 1"],
    "slides": ["2 2 3"],
    "media": ["image/png", "2 "],
    "diff": ["0 0", "modified 'ght' -> 'ne'"],
}
JOBS = (
    "parse",
    "extract_text",
    "to_markdown",
    "to_json",
    "search",
    "replace_text",
    "fill_template",
    "select_slides",
    "split",
    "merge",
    "inventory",
    "extract_media",
    "diff",
)


def make_decks(directory: pathlib.Path) -> None:
    import rusty_pptx
    from rusty_pptx.chart.data import CategoryChartData
    from rusty_pptx.enum.chart import XL_CHART_TYPE
    from rusty_pptx.util import Inches

    box = (Inches(1), Inches(3), Inches(6), Inches(1))

    def deck(body: str):
        prs = rusty_pptx.Presentation()
        first = prs.slides.add_slide(prs.slide_layouts[1])
        first.shapes.title.text = "Quarterly budget"
        first.placeholders[1].text = body
        first.notes_slide.notes_text_frame.text = "Say the budget twice"
        second = prs.slides.add_slide(prs.slide_layouts[6])
        second.shapes.add_textbox(*box).text_frame.text = "Appendix"
        second.shapes.add_picture(io.BytesIO(PNG), Inches(1), Inches(1))
        return prs

    deck("The budget is tight").save(str(directory / "deck.pptx"))
    deck("The budget is fine").save(str(directory / "deck_v2.pptx"))

    other = rusty_pptx.Presentation()
    slide = other.slides.add_slide(other.slide_layouts[6])
    slide.shapes.add_textbox(*box).text_frame.text = "Another budget"
    other.save(str(directory / "other.pptx"))

    template = rusty_pptx.Presentation()
    shapes = template.slides.add_slide(template.slide_layouts[6]).shapes
    shapes.add_textbox(*box).text_frame.text = "{{title}}"
    table = shapes.add_table(2, 2, *box).table
    table.cell(0, 0).text = "Product"
    table.cell(0, 1).text = "Units"
    table.cell(1, 0).text = "{{#items}}\n{{product}}"
    table.cell(1, 1).text = "{{units}}"
    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("s", (1,))
    chart = shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *box, data)
    chart.name = "{{@sales}}"
    template.save(str(directory / "template.pptx"))


def run(code: str, directory: pathlib.Path) -> None:
    script = directory / "example.py"
    script.write_text(code, "utf-8")
    runpy.run_path(str(script), run_name="__main__")


def test_every_python_block_is_a_named_example():
    fences = re.findall(r"^```(?:python|py)\b", README, re.MULTILINE)
    assert len(fences) == len(BLOCK.findall(README)) == len(EXAMPLES)
    assert set(EXAMPLES) == set(PRINTS)


def test_every_main_fast_job_has_an_example():
    code = "\n".join(EXAMPLES.values())
    missing = [job for job in JOBS if f"fast.{job}(" not in code]
    assert not missing


@pytest.mark.parametrize("name", EXAMPLES)
def test_the_example_runs(name, tmp_path, monkeypatch):
    make_decks(tmp_path)
    monkeypatch.chdir(tmp_path)
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        run(EXAMPLES[name], tmp_path)
    text = printed.getvalue()
    missing = [expected for expected in PRINTS[name] if expected not in text]
    assert not missing, text


def test_the_skill_has_recipes():
    assert len(RECIPES) == 4


@pytest.mark.parametrize("number", range(len(RECIPES)))
def test_the_skill_recipe_runs(number, tmp_path, monkeypatch):
    make_decks(tmp_path)
    monkeypatch.chdir(tmp_path)
    run(RECIPES[number], tmp_path)
