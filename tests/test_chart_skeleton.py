"""The chart skeleton: every chart class imports from its upstream path with python-pptx's bases,
`__init__` signature, hashability and instance state, and a deck's chart frames reach a `ChartPart`.
Every expectation is read from python-pptx at test time."""

from __future__ import annotations

import copy
import inspect

import pptx
import pytest
import rusty_pptx

from tests.chart_shells import (
    CLASSES,
    FILES,
    IDS,
    MODULES,
    SKIPPED,
    build,
    chart_context,
    elements,
    expected_state,
    mro_names,
    resolve,
    state_names,
)
from tests.churn_child import Content


def test_layout_covers_every_module():
    assert {m for m, _ in CLASSES} == set(MODULES)
    assert len(CLASSES) >= 44


@pytest.mark.parametrize(("module", "name"), CLASSES, ids=IDS)
def test_class_imports_from_its_upstream_path(module, name):
    assert inspect.isclass(resolve(rusty_pptx, module, name))


@pytest.mark.parametrize(("module", "name"), CLASSES, ids=IDS)
def test_bases_signature_and_hash_equal_upstream(module, name):
    oracle = resolve(pptx, module, name)
    ours = resolve(rusty_pptx, module, name)
    assert mro_names(ours) == mro_names(oracle)
    assert str(inspect.signature(ours.__init__)) == str(
        inspect.signature(oracle.__init__)
    )
    assert (ours.__hash__ is None) == (oracle.__hash__ is None)


@pytest.mark.parametrize(
    ("module", "name"),
    [c for c in CLASSES if c not in SKIPPED],
    ids=[f"{m}.{n}" for m, n in CLASSES if (m, n) not in SKIPPED],
)
def test_instance_state_equals_upstream(module, name):
    states = []
    for lib in (pptx, rusty_pptx):
        _prs, part = chart_context(lib)
        obj = build(lib, module, name, elements(lib), part)
        states.append((state_names(obj), type(obj)))
    assert states[1][0] == expected_state(states[0][0], states[1][1])


@pytest.mark.parametrize("path", FILES, ids=[p.name for p in FILES])
def test_chart_frames_have_chart_parts(path):
    seen = []
    for lib in (pptx, rusty_pptx):
        prs = lib.Presentation(str(path))
        rows = []
        for slide in prs.slides:
            for shape in slide.shapes:
                if type(shape).__name__ == "GraphicFrame" and shape.has_chart:
                    part = shape.chart_part
                    rows.append(
                        (type(part).__name__, str(part.partname), part.content_type)
                    )
        seen.append(rows)
    assert seen[1] == seen[0]
    assert seen[0]
    assert all(kind == "ChartPart" for kind, _, _ in seen[0])


@pytest.mark.parametrize("lib", [pptx, rusty_pptx], ids=["pptx", "rusty_pptx"])
def test_frame_reads_are_stable(lib):
    prs, _part = chart_context(lib)
    frame = next(
        shape
        for slide in prs.slides
        for shape in slide.shapes
        if type(shape).__name__ == "GraphicFrame" and shape.has_chart
    )
    assert frame.chart is frame.chart
    assert frame.chart_part is frame.chart_part
    assert frame.chart_part.chart is frame.chart
    assert frame.chart_part.chart_workbook is frame.chart_part.chart_workbook
    assert frame.chart._workbook is frame.chart_part.chart_workbook


@pytest.mark.parametrize("lib", ["pptx", "rusty_pptx"])
def test_a_shallow_copy_of_a_new_chart_part_keeps_its_workbook(lib):
    content = Content(lib)
    prs = content.pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    part = content.chart(slide).chart_part
    copied = copy.copy(part)
    assert copied.chart_workbook is part.chart_workbook


@pytest.mark.parametrize("lib", [pptx, rusty_pptx], ids=["pptx", "rusty_pptx"])
def test_copying_a_loaded_chart_part_before_workbook_access_keeps_it_lazy(lib):
    prs = lib.Presentation(str(FILES[0]))
    part = next(
        shape.chart_part
        for slide in prs.slides
        for shape in slide.shapes
        if shape.has_chart
    )
    copied = copy.copy(part)
    assert copied.chart_workbook is not part.chart_workbook
