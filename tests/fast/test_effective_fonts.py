"""`fast.parse(effective=True)` resolves a run's size and Latin typeface from its paragraph's
`a:pPr/a:defRPr` the way python-pptx's `Font` reads them, and changes nothing else."""

from __future__ import annotations

import collections
import copy
import functools
import json
import pathlib

import pytest
from rusty_pptx import fast

from tests.fast import noncanonical, support
from tests.fast.test_fast_chart_data import ORACLE_FP7, ids

FONT_FIELDS = ("size", "font_name")


@functools.cache
def oracle_fonts(path: pathlib.Path) -> dict:
    return support.run_oracle(path, ORACLE_FP7, mode="fonts")


def tree(path, **options):
    return json.loads(json.dumps(support.candidate_tree(fast.parse(path, **options))))


def runs_of(deck_tree) -> dict:
    """`(where, slide_index, path)` -> `(size, font_name)` for every run of a shape, table cell
    or notes slide, in the places the oracle walks."""
    found = {}

    def frame(text_frame, where):
        for paragraph in text_frame["paragraphs"]:
            for run in paragraph["runs"]:
                key = (where, run["slide_index"], tuple(run["path"]))
                assert key not in found, key
                found[key] = (run["size"], run["font_name"])

    def shape(node):
        if node["text_frame"] is not None:
            frame(node["text_frame"], "slide")
        if node["table"] is not None:
            for row in node["table"]["rows"]:
                for cell in row["cells"]:
                    if cell["text_frame"] is not None:
                        frame(cell["text_frame"], "slide")
        for child in node["shapes"]:
            shape(child)

    for slide in deck_tree["slides"]:
        for node in slide["shapes"]:
            shape(node)
        notes = slide["notes"]
        if notes is not None and notes["text_frame"] is not None:
            frame(notes["text_frame"], "notes")
    return found


def expected_runs(path) -> dict:
    return {
        (r["where"], r["slide_index"], tuple(r["path"])): (r["size"], r["font_name"])
        for r in oracle_fonts(path)["runs"]
    }


def without_fonts(deck_tree):
    clean = copy.deepcopy(deck_tree)
    for node in support.walk(clean):
        if node.get("_") == "Run":
            for field in FONT_FIELDS:
                node.pop(field)
    return clean


@pytest.fixture(scope="module")
def inputs(fp7_fonts, generated):
    return [*support.inputs(), fp7_fonts, generated]


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_effective_runs_equal_the_oracle(path):
    assert runs_of(tree(path, effective=True)) == expected_runs(path)


def test_effective_runs_of_the_generated_fonts_deck_equal_the_oracle(
    fp7_fonts, generated
):
    for path in (fp7_fonts, generated):
        assert runs_of(tree(path, effective=True)) == expected_runs(path)


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_the_oracle_font_walk_does_not_mutate_the_package(path):
    assert oracle_fonts(path)["changed_parts"] == []


def test_the_oracle_font_walk_of_the_generated_deck_does_not_mutate_the_package(
    fp7_fonts,
):
    assert oracle_fonts(fp7_fonts)["changed_parts"] == []


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_the_oracle_font_walk_renames_no_part(path):
    assert oracle_fonts(path)["renamed_parts"] == []


def test_the_oracle_font_walk_of_a_slide_with_a_custom_part_name_renames_nothing(
    fp7_fonts_renamed,
):
    result = oracle_fonts(fp7_fonts_renamed)
    assert result["changed_parts"] == []
    assert result["renamed_parts"] == []
    assert runs_of(tree(fp7_fonts_renamed, effective=True)) == expected_runs(
        fp7_fonts_renamed
    )


def test_a_font_walk_that_reads_prs_slides_is_caught_as_a_rename(
    fp7_fonts_renamed, tmp_path
):
    script = noncanonical.reading_slides(
        ORACLE_FP7,
        tmp_path / "oracle_fp7.py",
        "    before = snapshot(prs)\n    out = []\n",
    )
    (tmp_path / "oracle_tree.py").write_bytes(
        (support.REPO / "tests" / "fast" / "oracle_tree.py").read_bytes()
    )
    result = support.run_oracle(fp7_fonts_renamed, script, mode="fonts")
    assert result["changed_parts"] == [], "the rename moved to `changed_parts`"
    assert result["renamed_parts"] == [noncanonical.ORACLE_RENAMED]


def test_the_default_flag_changes_nothing(inputs):
    for path in inputs:
        assert tree(path) == tree(path, effective=False), path.name
        assert tree(path) == tree(path, strict=False, effective=False), path.name


def test_only_run_size_and_typeface_differ_between_the_modes(inputs):
    different = 0
    for path in inputs:
        plain, effective = tree(path), tree(path, effective=True)
        assert without_fonts(plain) == without_fonts(effective), path.name
        before, after = runs_of(plain), runs_of(effective)
        assert before.keys() == after.keys()
        different += sum(before[k] != after[k] for k in before)
    assert different >= 8


def counts(path) -> collections.Counter:
    plain = runs_of(tree(path))
    effective = runs_of(tree(path, effective=True))
    total: collections.Counter = collections.Counter()
    for key, (size, name) in effective.items():
        own_size, own_name = plain[key]
        total["runs"] += 1
        total["size inherited"] += own_size is None and size is not None
        total["name inherited"] += own_name is None and name is not None
        total["only size inherited"] += (
            own_size is None and size is not None and own_name == name
        )
        total["only name inherited"] += (
            own_name is None and name is not None and own_size == size
        )
        total["explicit size kept"] += own_size is not None and size == own_size
        total["explicit name kept"] += own_name is not None and name == own_name
        total["size unresolved"] += size is None
        total["name unresolved"] += name is None
        total["notes runs inherited"] += key[0] == "notes" and (size, name) != (
            own_size,
            own_name,
        )
        total["theme token kept"] += bool(name) and name.startswith("+")
    return total


def test_every_quantity_is_present_in_the_compared_inputs(inputs):
    total: collections.Counter = collections.Counter()
    for path in inputs:
        total.update(counts(path))
    wanted = [
        "size inherited",
        "name inherited",
        "only size inherited",
        "only name inherited",
        "explicit size kept",
        "explicit name kept",
        "size unresolved",
        "name unresolved",
        "notes runs inherited",
        "theme token kept",
    ]
    assert [key for key in wanted if not total[key]] == [], total


def inherited_in(deck_tree, container):
    """Runs below a shape of the given kind or in a table, from a tree."""
    found = 0
    for slide in deck_tree["slides"]:
        for node in slide["shapes"]:
            if container(node):
                found += 1
    return found


def test_a_placeholder_and_a_table_cell_inherit(fp7_fonts):
    plain, effective = tree(fp7_fonts), tree(fp7_fonts, effective=True)
    holder_before = plain["slides"][0]["shapes"][1]["text_frame"]["paragraphs"][0][
        "runs"
    ][0]
    holder_after = effective["slides"][0]["shapes"][1]["text_frame"]["paragraphs"][0][
        "runs"
    ][0]
    assert plain["slides"][0]["shapes"][1]["placeholder"] is not None
    assert (holder_before["size"], holder_before["font_name"]) == (None, None)
    assert (holder_after["size"], holder_after["font_name"]) == (292100, "Example")
    table = next(s for s in effective["slides"][0]["shapes"] if s["table"] is not None)
    cell = table["table"]["rows"][0]["cells"][0]["text_frame"]["paragraphs"][0]["runs"][
        0
    ]
    assert (cell["size"], cell["font_name"]) == (152400, "Cell")


def test_geometry_and_string_x_are_unchanged_in_both_modes(generated, fp7_fonts):
    for path in (generated, fp7_fonts):
        plain, effective = tree(path), tree(path, effective=True)
        geometry = lambda t: [
            (n["left"], n["top"], n["width"], n["height"])
            for n in support.walk(t)
            if n.get("_") == "Shape"
        ]
        assert geometry(plain) == geometry(effective)
        assert any(None not in g for g in geometry(plain))
    expected = support.normal(support.run_oracle(generated)["tree"])
    for options in ({}, {"effective": True}):
        deck = fast.parse(generated, **options)
        found = [
            s
            for slide in deck.slides
            for shape in slide.shapes
            if shape.chart is not None
            for plot in shape.chart.plots
            for s in plot.series
            if s.name == "Strings"
        ]
        assert [s.x_values for s in found] == [None, None]
        assert [d.code for d in deck.diagnostics].count("chart-x-not-numeric") == 2
        assert (
            support.normal(support.candidate_tree(deck))["slides"][0]["shapes"][0][
                "left"
            ]
            == (expected["slides"][0]["shapes"][0]["left"])
        )
        with pytest.raises(fast.ParseError):
            fast.parse(generated, strict=True, **options)


def test_a_planted_inherited_value_fails_the_comparison(fp7_fonts):
    path = fp7_fonts
    assert runs_of(tree(path, effective=True)) == expected_runs(path)
    for field in (0, 1):
        planted = runs_of(tree(path, effective=True))
        key = next(k for k, v in planted.items() if v[field] is not None)
        size, name = planted[key]
        planted[key] = (size + 1, name) if field == 0 else (size, name + "x")
        assert planted != expected_runs(path)
        other = expected_runs(path)
        other[key] = planted[key]
        assert runs_of(tree(path, effective=True)) != other
    plain = runs_of(tree(path))
    assert plain != expected_runs(path)


def test_the_snapshot_catches_run_font_and_paragraph_font_on_a_disposable_deck(
    fp7_fonts,
):
    report = support.run_oracle(fp7_fonts, ORACLE_FP7, mode="mutation")
    assert set(report) == {
        "run.font",
        "paragraph.font without pPr",
        "paragraph.font without defRPr",
    }
    for label, outcome in report.items():
        assert outcome["touched"], label
        assert outcome["changes"], label
    assert oracle_fonts(fp7_fonts)["changed_parts"] == []


def test_every_source_form_takes_the_flag(fp7_fonts):
    data = fp7_fonts.read_bytes()
    reference = runs_of(tree(fp7_fonts, effective=True))
    for source in (str(fp7_fonts), data, bytearray(data), memoryview(data)):
        assert (
            runs_of(support.candidate_tree(fast.parse(source, effective=True)))
            == reference
        )
    with open(fp7_fonts, "rb") as handle:
        assert (
            runs_of(support.candidate_tree(fast.parse(handle, effective=True)))
            == reference
        )
    with pytest.raises(TypeError):
        fast.parse(fp7_fonts, True)
