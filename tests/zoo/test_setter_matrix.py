import pytest

from tests.zoo import zoo


@pytest.mark.parametrize("case", zoo.setter_cases(), ids=lambda c: c.id)
def test_setter_matrix(case, differential):
    differential.check(case)


@pytest.mark.parametrize("case", zoo.parameter_cases(), ids=lambda c: c.id)
def test_parameter_matrix(case, differential):
    differential.check(case)


def test_unbounded_entries_exist():
    # These are the reviewed eager table allocations. For example, python-pptx 1.0.2
    # immediately raises ZeroDivisionError for the zero-dimension add_table case.
    expected = {
        (f"pptx.shapes.{member}(required)", label)
        for member in (
            "placeholder.TablePlaceholder.insert_table",
            "shapetree.SlideShapes.add_table",
        )
        for label in ("2**63", "10**30", "Length")
    }
    assert set(zoo.UNBOUNDED) == expected
    cases = {c.id: {label for label, _ in c.jobs} for c in zoo.parameter_cases()}
    for case_id, label in zoo.UNBOUNDED:
        assert case_id in cases, case_id
        assert label not in cases[case_id]
        assert label in {name for name, _ in zoo.matrix(None)}


def test_every_setter_and_method_row_has_a_target():
    missing = {
        row: owner
        for row, owner in zoo.untargeted_rows().items()
        if owner not in zoo.NO_INSTANCE
    }
    assert missing == {}
