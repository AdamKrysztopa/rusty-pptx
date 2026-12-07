"""`fast.parse` of every input equals the tree python-pptx 1.0.2 reports for it."""

from __future__ import annotations

import pytest
from rusty_pptx import fast

from tests.fast import support
from tests.fast.fields import DIAGNOSTIC_CODES, FIELDS


def ids(paths):
    return [str(p.relative_to(support.REPO)) for p in paths]


def all_inputs(generated):
    return [*support.inputs(), generated]


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_tree_equals_the_oracle(path):
    support.differential(path)


def test_generated_deck_equals_the_oracle(generated):
    support.differential(generated)


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_oracle_walk_does_not_mutate_the_package(path):
    result = support.oracle(path)
    assert result["changed_parts"] == []
    assert result["renamed_parts"] == []


def test_inherited_placeholder_geometry_matches_python_pptx(generated):
    import zipfile

    with zipfile.ZipFile(generated) as z:
        slide = z.read("ppt/slides/slide1.xml").decode()
    assert "<a:xfrm>" not in slide.split("</p:sp>")[0]
    deck = fast.parse(generated)
    title = deck.slides[0].shapes[0]
    assert title.placeholder is not None
    assert None not in (title.left, title.top, title.width, title.height)
    expected = support.normal(support.run_oracle(generated)["tree"])
    assert (
        support.candidate_tree(deck)["slides"][0]["shapes"][0]["left"]
        == (expected["slides"][0]["shapes"][0]["left"])
    )


def test_every_quantity_is_present_somewhere(generated):
    total: dict[str, int] = {}
    for path in all_inputs(generated):
        tree = support.candidate_tree(fast.parse(path))
        support.merge(total, support.counts(tree))
    assert support.missing(total) == [], total


def test_diagnostics_of_the_charts_deck_are_closed_codes_with_addresses():
    deck = fast.parse(support.CHARTS)
    assert {d.code for d in deck.diagnostics} == {"chart-unknown-plot"}
    for d in deck.diagnostics:
        assert d.code in DIAGNOSTIC_CODES
        assert d.slide_index is not None and d.partname is not None


def test_string_x_caches_are_none_with_a_diagnostic(generated):
    deck = fast.parse(generated)
    found = [d for d in deck.diagnostics if d.code == "chart-x-not-numeric"]
    assert len(found) == 2
    assert all(d.slide_index is not None and d.path is not None for d in found)
    strings = [
        s
        for slide in deck.slides
        for shape in slide.shapes
        if shape.chart is not None
        for plot in shape.chart.plots
        for s in plot.series
        if s.name == "Strings"
    ]
    assert [s.x_values for s in strings] == [None, None]
    assert [s.values for s in strings] == [(10.0, 20.0), (10.0, 20.0)]


def test_stub_and_runtime_fields_agree():
    for name, fields in FIELDS.items():
        cls = getattr(fast, name)
        assert [f for f in fields if not hasattr(cls, f)] == [], name


def test_generated_deck_path_resolves_to_the_same_object(generated):
    deck = fast.parse(generated)

    def check(shape, slide):
        assert shape.slide_index == slide.index and shape.slide_id == slide.slide_id
        node = slide.shapes
        for step in shape.path[:-1]:
            node = node[step].shapes
        assert node[shape.path[-1]] is shape
        for child in shape.shapes:
            check(child, slide)

    for slide in deck.slides:
        for shape in slide.shapes:
            check(shape, slide)
            if shape.table is not None:
                for r, row in enumerate(shape.table.rows):
                    for c, cell in enumerate(row.cells):
                        assert cell.path == (*shape.path, r, c)
            if shape.text_frame is not None:
                for p, paragraph in enumerate(shape.text_frame.paragraphs):
                    assert paragraph.path == (*shape.path, p)
                    for r, run in enumerate(paragraph.runs):
                        assert run.path == (*shape.path, p, r)
