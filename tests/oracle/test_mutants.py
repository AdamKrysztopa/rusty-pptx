from __future__ import annotations

import pytest

from oracle.canon import compare, diagnose
from oracle.mutants import CORPUS, MC_NS, MUTANTS, POSITIVES, SLIDE1, member, replace

EXPECTED = {
    "swapped_image_same_xml": {"rel target differs"},
    "broken_sharing": {"member extra", "rel target differs"},
    "changed_external_url": {"external URL differs"},
    "duplicate_rel": {"duplicate rId"},
    "dangling_rel": {"rel target dangling"},
    "extra_unreachable_member": {"member extra"},
    "dropped_space_run": {"text differs"},
    "lost_ignorable_binding": {"namespace binding lost"},
    "dropped_comment": {"comment missing"},
    "changed_opaque_xml": {"opaque bytes differ"},
    "changed_workbook_formula": {"workbook formula differs"},
    "rewritten_passthrough_workbook": {"opaque bytes differ"},
    "altered_chart_range": {"text differs"},
    "coordinated_rename": {
        "member missing",
        "member extra",
        "rel missing",
        "rel extra",
        "attribute differs",
    },
}
STRICT_ONLY = {"coordinated_rename"}


def test_registry_is_the_briefed_set():
    assert set(MUTANTS) == set(EXPECTED)
    assert set(POSITIVES) == {
        "attribute_reorder",
        "prefix_rename",
        "declaration_placement",
        "default_vs_override",
        "member_order",
    }


@pytest.mark.parametrize("name", sorted({**MUTANTS, **POSITIVES}))
def test_built_from_a_real_corpus_deck(name):
    mutant = {**MUTANTS, **POSITIVES}[name]
    assert (CORPUS / mutant.deck).is_file()


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_each_mutant_fails(name):
    mutant = MUTANTS[name]
    base, mutated = mutant.pair()
    assert base != mutated
    assert compare(base, base, generated_workbooks=mutant.generated) == []
    diffs = compare(base, mutated, generated_workbooks=mutant.generated)
    assert {d.category for d in diffs} == EXPECTED[name], [str(d) for d in diffs]
    assert compare(mutated, base, generated_workbooks=mutant.generated)


def test_passthrough_workbook_rewrite_is_fact_equal():
    base, mutated = MUTANTS["rewritten_passthrough_workbook"].pair()
    embedded = frozenset({"ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"})
    assert compare(base, mutated, generated_workbooks=embedded) == []


@pytest.mark.parametrize("name", sorted(set(EXPECTED) - STRICT_ONLY))
def test_mutant_is_a_different_graph(name):
    mutant = MUTANTS[name]
    base, mutated = mutant.pair()
    verdict = diagnose(base, mutated, generated_workbooks=mutant.generated)
    assert verdict.startswith("different graph: ")


def test_coordinated_rename_is_same_graph():
    base, mutated = MUTANTS["coordinated_rename"].pair()
    verdict = diagnose(base, mutated)
    assert verdict.startswith("same graph, different names: "), verdict
    assert "ppt/slides/slide1.xml -> ppt/slides/slide9.xml" in verdict
    assert "ppt/presentation.xml rId2 -> rId99" in verdict


@pytest.mark.parametrize("name", sorted(POSITIVES))
def test_positive_case_compares_equal(name):
    base, mutated = POSITIVES[name].pair()
    assert base != mutated
    assert [str(d) for d in compare(base, mutated)] == []
    assert diagnose(base, mutated) == "same graph, different names: no renames"


@pytest.mark.parametrize(
    "attribute", ["PreserveAttributes", "PreserveElements", "ProcessContent"]
)
def test_prefix_rename_rewrites_markup_compatibility_qname_lists(attribute):
    mutant = POSITIVES["prefix_rename"]
    base, _ = mutant.pair()
    xml = member(base, SLIDE1)
    position = xml.index(b"<p:sld") + len(b"<p:sld")
    root = xml[:position]
    with_attribute = root + f' xmlns:mc="{MC_NS}" mc:{attribute}="a:* p:sp a"'.encode()
    deck = replace(base, SLIDE1, root, with_attribute)
    renamed = mutant.build(deck)

    assert f'mc:{attribute}="dml:* pml:sp a"'.encode() in member(renamed, SLIDE1)
    assert not compare(deck, renamed)


@pytest.mark.parametrize(
    "attribute", ["PreserveAttributes", "PreserveElements", "ProcessContent"]
)
def test_compare_detects_lost_markup_compatibility_qname_binding(attribute):
    deck, _ = POSITIVES["prefix_rename"].pair()
    xml = member(deck, SLIDE1)
    position = xml.index(b"<p:sld") + len(b"<p:sld")
    root = xml[:position]
    bound = (
        root
        + f' xmlns:mc="{MC_NS}" xmlns:q="urn:widget" mc:{attribute}="q:widget"'.encode()
    )
    with_binding = replace(deck, SLIDE1, root, bound)
    without_binding = replace(with_binding, SLIDE1, b' xmlns:q="urn:widget"', b"")
    assert {diff.category for diff in compare(with_binding, without_binding)} == {
        "namespace binding lost"
    }
