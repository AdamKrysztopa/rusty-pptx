"""Routed chart-kit regressions compared with python-pptx's public behavior."""

from fractions import Fraction
from importlib import import_module

import pytest


@pytest.mark.parametrize("value", [Fraction(1), Fraction(0), (), (1,), (1, 2)])
def test_font_boolean_matches_oracle(value):
    outcomes = []
    for root in ("pptx", "rusty_pptx"):
        prs = import_module(root).Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        font = (
            slide.shapes.add_textbox(0, 0, 10, 10)
            .text_frame.paragraphs[0]
            .add_run()
            .font
        )
        try:
            font.bold = value
            outcomes.append(("ok", font.bold))
        except Exception as exc:  # noqa: BLE001
            outcomes.append((type(exc).__name__, str(exc)))
    assert outcomes[0] == outcomes[1]


@pytest.mark.parametrize("index", [-1, 1])
def test_label_index_error_and_mutation_match_oracle(index):
    class Refusing(int):
        def __str__(self):
            raise RuntimeError("original string error")

    outcomes = []
    for root in ("pptx", "rusty_pptx"):
        oxml = import_module(root + ".oxml")
        nsdecls = import_module(root + ".oxml.ns").nsdecls
        series = oxml.parse_xml(
            f'<c:ser {nsdecls("c")}><c:idx val="0"/><c:order val="0"/></c:ser>'
        )
        try:
            series.get_or_add_dLbl(Refusing(index))
        except Exception as exc:  # noqa: BLE001
            outcomes.append((type(exc).__name__, str(exc), series.xml))
        else:
            outcomes.append(("no error", series.xml))
    assert outcomes[0] == outcomes[1]


def test_placeholder_iterations_do_not_rebind_module(monkeypatch):
    import sys

    from rusty_pptx import Presentation

    prs = Presentation()
    placeholders = prs.slides.add_slide(prs.slide_layouts[0]).placeholders
    iter(placeholders)
    monkeypatch.delitem(sys.modules, "rusty_pptx_placeholder_iterator", raising=False)
    before = sys.modules.copy()
    iter(placeholders)
    list(placeholders)
    assert sys.modules == before


def test_large_declared_categories_match_oracle():
    count = 1_000_001
    outcomes = []
    for root in ("pptx", "rusty_pptx"):
        category = import_module(root + ".chart.category")
        oxml = import_module(root + ".oxml")
        nsdecls = import_module(root + ".oxml.ns").nsdecls
        chart = oxml.parse_xml(
            f"<c:barChart {nsdecls('c')}><c:ser><c:cat><c:strRef><c:strCache>"
            f'<c:ptCount val="{count}"/><c:pt idx="0"><c:v>first</c:v></c:pt>'
            "</c:strCache></c:strRef></c:cat></c:ser></c:barChart>"
        )
        cats = category.Categories(chart)
        length = len(cats)
        indexed = (cats[0].idx, cats[0].label, cats[-1].idx, cats[-1].label)
        values = list(cats)
        listed = (len(values), values[0].label, values[-1].label)
        del values
        flat = cats.flattened_labels
        outcomes.append((length, indexed, listed, len(flat), flat[0], flat[-1]))
        del flat
    assert outcomes[0] == outcomes[1]


@pytest.mark.parametrize(
    "kind",
    [
        "layout_shapes",
        "master_shapes",
        "layout_placeholders",
        "master_placeholders",
        "notes_shapes",
        "notes_placeholders",
    ],
)
@pytest.mark.parametrize("keyword", ["shape_elm", "placeholder_elm"])
def test_shape_factory_keywords_match_oracle(kind, keyword):
    outcomes = []
    for root in ("pptx", "rusty_pptx"):
        prs = import_module(root).Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[0])
        collections = {
            "layout_shapes": prs.slide_layouts[0].shapes,
            "master_shapes": prs.slide_masters[0].shapes,
            "layout_placeholders": prs.slide_layouts[0].placeholders,
            "master_placeholders": prs.slide_masters[0].placeholders,
            "notes_shapes": slide.notes_slide.shapes,
            "notes_placeholders": slide.notes_slide.placeholders,
        }
        collection = collections[kind]
        try:
            result = collection._shape_factory(**{keyword: collection[0]._element})
            outcomes.append(("ok", type(result).__name__))
        except TypeError:
            outcomes.append(("TypeError",))
    assert outcomes[0] == outcomes[1]
