"""Table cell iteration exposes the generator used by python-pptx."""

import inspect
import sys
from importlib import import_module

import pytest


def test_table_iter_cells_is_a_generator_and_yields_cells():
    from rusty_pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    table = slide.shapes.add_table(1, 2, 0, 0, 100, 100).table
    table.cell(0, 0).text = "first"
    table.cell(0, 1).text = "second"
    cells = table.iter_cells()
    assert inspect.isgenerator(cells)
    assert [cell.text for cell in cells] == ["first", "second"]


def test_table_iter_cells_frame_source():
    def observe(library):
        prs = import_module(library).Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        table = slide.shapes.add_table(1, 1, 0, 0, 1000000, 1000000).table
        table.cell(0, 0).text = "first"
        cells = table.iter_cells()
        assert inspect.isgenerator(cells)
        initial = inspect.getgeneratorlocals(cells)
        source = initial[".0"]
        initial_keys = set(initial)
        initial_self = initial.get("self") is table
        cell = next(cells)
        suspended = inspect.getgeneratorlocals(cells)
        return (
            type(source).__name__,
            cell.text,
            initial_keys,
            initial_self,
            set(suspended),
            suspended.get("self") is table,
            suspended.get("tc") is cell._tc,
        )

    oracle = observe("pptx")
    assert oracle == (
        "generator",
        "first",
        {".0", "self"},
        True,
        {".0", "self", "tc"},
        True,
        True,
    )
    expected_source = "_GuardedTableSource" if sys.version_info < (3, 12) else oracle[0]
    assert observe("rusty_pptx") == (expected_source, *oracle[1:])


@pytest.mark.parametrize(
    ("collection", "label", "member"),
    [
        ("_CellCollection", "cell", "tc_lst"),
        ("_ColumnCollection", "column", "tblGrid"),
        ("_RowCollection", "row", "tr_lst"),
    ],
)
def test_t30b_149_negative_table_index_skips_source_lookup(collection, label, member):
    from pptx import table as oracle_table
    from rusty_pptx import table

    class Source:
        def __getattr__(self, name):
            raise LookupError(name)

    for module in (oracle_table, table):
        cells = getattr(module, collection)(Source(), None)
        with pytest.raises(IndexError) as negative:
            cells[-1]
        assert str(negative.value) == f"{label} index [-1] out of range"

        with pytest.raises(LookupError) as nonnegative:
            cells[0]
        assert str(nonnegative.value) == member
