"""The comparison is not blind: a changed field, a dropped slide or two swapped runs fail it, and
a walker that touches `run.font` is caught by the snapshot."""

from __future__ import annotations

import re

import pytest
from rusty_pptx import fast

from tests.fast import support
from tests.fast.fields import FIELDS


@pytest.fixture(scope="module")
def decks(generated):
    paths = [generated, support.CHARTS]
    return [(p, support.candidate_tree(fast.parse(p))) for p in paths]


def first_in(tree, name, field=None, accept=lambda value: True):
    for node in support.walk(tree):
        if node.get("_") == name and (field is None or accept(node[field])):
            return node
    return None


def mutate(value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + 1
    if isinstance(value, str):
        return value + "x"
    if value is None:
        return 0
    if isinstance(value, list):
        return value[:-1] if value else [{"r_id": "zzz", "partname": "/zzz"}]
    if isinstance(value, dict):
        return {**value, "planted": 1}
    raise AssertionError(type(value))


def retype(value):
    """The same value in the neighbouring type: `True` as `1`, `3` as `3.0`, `2.0` as `2`."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return float(value)
    return int(value)


def is_number(value):
    return isinstance(value, (bool, int, float))


def plant(name, field, change, accept=lambda value: True):
    def apply(tree):
        node = first_in(tree, name, field, accept)
        node[field] = change(node[field])

    return apply


def where(decks, name, field, accept=lambda value: True):
    for path, tree in decks:
        if first_in(tree, name, field, accept) is not None:
            return path
    raise AssertionError(f"no {name}.{field} in the planted inputs")


def compared_fields():
    for name in sorted(set(FIELDS) - {"Diagnostic"}):
        for field in FIELDS[name]:
            if (name, field) != ("Deck", "diagnostics"):
                yield name, field


@pytest.mark.parametrize(("name", "field"), list(compared_fields()))
def test_every_field_of_every_class_is_compared(decks, name, field):
    path = where(decks, name, field)
    change = plant(name, field, mutate)
    with pytest.raises(AssertionError):
        support.differential(path, plant_candidate=change)
    with pytest.raises(AssertionError):
        support.differential(path, plant_expected=change)


NUMBER_FIELDS = {
    ("Deck", "slide_width"),
    ("Deck", "slide_height"),
    ("Deck", "schema_version"),
    ("CoreProperties", "revision"),
    ("Slide", "index"),
    ("Slide", "slide_id"),
    ("Shape", "shape_id"),
    ("Shape", "left"),
    ("Shape", "rotation"),
    ("Placeholder", "idx"),
    ("Paragraph", "level"),
    ("Run", "bold"),
    ("Run", "size"),
    ("Row", "height"),
    ("Cell", "is_merge_origin"),
    ("Cell", "span_width"),
    ("Categories", "depth"),
    ("Series", "index"),
    ("Relationship", "is_external"),
}


def test_a_scalar_in_the_neighbouring_type_is_not_equal(decks):
    tried = set()
    for name, field in compared_fields():
        try:
            path = where(decks, name, field, is_number)
        except AssertionError:
            continue
        change = plant(name, field, retype, is_number)
        with pytest.raises(AssertionError):
            support.differential(path, plant_candidate=change)
        with pytest.raises(AssertionError):
            support.differential(path, plant_expected=change)
        tried.add((name, field))
    assert NUMBER_FIELDS <= tried, sorted(NUMBER_FIELDS - tried)


NUMBER_LISTS = (
    ("Series", "values"),
    ("Series", "x_values"),
    ("Series", "bubble_sizes"),
    ("Table", "column_widths"),
)


@pytest.mark.parametrize(("name", "field"), NUMBER_LISTS)
def test_a_number_in_a_list_in_the_neighbouring_type_is_not_equal(decks, name, field):
    def holds_number(value):
        return value is not None and any(is_number(v) for v in value)

    def change(values):
        at = next(i for i, v in enumerate(values) if is_number(v))
        return [*values[:at], retype(values[at]), *values[at + 1 :]]

    path = where(decks, name, field, holds_number)
    plant_it = plant(name, field, change, holds_number)
    with pytest.raises(AssertionError):
        support.differential(path, plant_candidate=plant_it)
    with pytest.raises(AssertionError):
        support.differential(path, plant_expected=plant_it)


def test_the_comparison_names_the_deck_width_as_an_int(decks):
    path = where(decks, "Deck", "slide_width")
    with pytest.raises(AssertionError):
        support.differential(path, plant_candidate=plant("Deck", "slide_width", float))


def test_dropping_a_slide_or_swapping_two_runs_fails_the_comparison(decks):
    path = decks[0][0]
    with pytest.raises(AssertionError):
        support.differential(path, plant_candidate=lambda t: t["slides"].pop())

    def swap(t):
        for node in support.walk(t):
            if node.get("_") == "Paragraph" and len(node["runs"]) >= 2:
                node["runs"][0], node["runs"][1] = node["runs"][1], node["runs"][0]
                return
        raise AssertionError("no paragraph with two runs")

    with pytest.raises(AssertionError):
        support.differential(path, plant_candidate=swap)


def test_the_comparison_is_not_blind_to_the_oracle_side(generated):
    support.differential(generated)

    def rename(tree):
        tree["slides"][0]["shapes"][0]["name"] += "x"

    with pytest.raises(AssertionError):
        support.differential(generated, plant_expected=rename)


def planted_walker(tmp_path):
    source = (support.REPO / "tests" / "fast" / "oracle_tree.py").read_text("utf-8")
    anchor = "        rPr = r.rPr\n"
    assert source.count(anchor) == 1
    planted = source.replace(anchor, "        run.font.bold\n" + anchor)
    path = tmp_path / "oracle_tree.py"
    path.write_text(planted, "utf-8")
    return path


def test_the_real_walker_leaves_every_part_untouched(generated):
    result = support.run_oracle(generated)
    assert result["changed_parts"] == []
    assert result["renamed_parts"] == []


def test_a_walker_that_touches_run_font_is_caught_by_the_snapshot(generated, tmp_path):
    result = support.run_oracle(generated, script=planted_walker(tmp_path))
    assert result["changed_parts"], "run.font did not change any part"


def coreless_deck(source, tmp_path):
    """`source` without its package relationship to the core properties part."""
    import re

    def drop(data):
        out = re.sub(rb"<Relationship\b[^>]*core-properties[^>]*/>", b"", data)
        assert out != data
        return out

    path = tmp_path / "coreless.pptx"
    path.write_bytes(support.rewrite(source, {"_rels/.rels": drop}))
    return path


def reading_walker(tmp_path, statement):
    source = (support.REPO / "tests" / "fast" / "oracle_tree.py").read_text("utf-8")
    anchor = "    before = snapshot(prs)\n"
    assert source.count(anchor) == 1
    path = tmp_path / "oracle_tree.py"
    path.write_text(source.replace(anchor, anchor + statement), "utf-8")
    return path


def test_the_real_walker_leaves_a_coreless_deck_untouched(generated, tmp_path):
    result = support.run_oracle(coreless_deck(generated, tmp_path))
    assert result["tree"]["core_properties"] is None
    assert result["changed_parts"] == []


def test_a_read_that_adds_a_part_and_a_relationship_is_caught(generated, tmp_path):
    deck = coreless_deck(generated, tmp_path)
    script = reading_walker(tmp_path, "    prs.core_properties\n")
    result = support.run_oracle(deck, script=script)
    assert result["changed_parts"], "the added core properties part was not reported"


def test_a_read_that_rewrites_presentation_xml_of_a_zero_slide_deck_is_caught(tmp_path):
    zero = tmp_path / "zero.pptx"
    zero.write_bytes(
        support.rewrite(
            support.CHARTS,
            {
                "ppt/presentation.xml": lambda data: re.sub(
                    rb"<p:sldIdLst>.*?</p:sldIdLst>", b"", data, flags=re.DOTALL
                )
            },
        )
    )
    assert support.run_oracle(zero)["changed_parts"] == []
    script = reading_walker(tmp_path, "    prs.slides\n")
    result = support.run_oracle(zero, script=script)
    assert result["changed_parts"], "prs.slides on a zero-slide deck was not reported"


def emptied(tree):
    """`tree` with every present `x_values` and `bubble_sizes` replaced by an empty list."""
    tree = support.deepcopy(tree)
    for node in support.walk(tree):
        if node.get("_") == "Series":
            for field in ("x_values", "bubble_sizes"):
                if node[field] is not None:
                    node[field] = []
    return tree


def test_empty_chart_caches_do_not_satisfy_the_non_vacuity_gate(decks):
    total: dict[str, int] = {}
    for _, tree in decks:
        support.merge(total, support.counts(emptied(tree)))
    assert support.missing(total), total
