"""DIV-101: `TcRange` of `pptx.oxml.table`, compared with python-pptx 1.0.2 on real tables, on stand-ins
that only have the attributes upstream reads, and on the generator protocol of its iterators."""

import importlib
import inspect

import pptx
import pytest
import rusty_pptx

LIBS = (pptx, rusty_pptx)


def tc_range_class(lib):
    return importlib.import_module(lib.__name__ + ".oxml.table").TcRange


def table_of(lib, rows=3, cols=4):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    return slide.shapes.add_table(rows, cols, 0, 0, 100, 100).table


def where(tc):
    return (tc.row_idx, tc.col_idx)


def positions(items):
    return [where(tc) for tc in items]


def describe(lib):
    table = table_of(lib)
    cells = {where(tc): tc for tc in table._tbl.iter_tcs()}
    cls = tc_range_class(lib)
    out = []
    for a in sorted(cells):
        for b in sorted(cells):
            block = cls(cells[a], cells[b])
            out.append(
                (
                    a,
                    b,
                    block.dimensions,
                    block.in_same_table,
                    block.contains_merged_cell,
                    block._extents,
                    (block._left, block._top, block._right, block._bottom),
                    block._tbl is table._tbl,
                    positions(block.iter_tcs()),
                    positions(block.iter_left_col_tcs()),
                    positions(block.iter_top_row_tcs()),
                    positions(block.iter_except_left_col_tcs()),
                    positions(block.iter_except_top_row_tcs()),
                    sorted(vars(block)),
                )
            )
    return out


def test_every_corner_pair_of_a_real_table():
    assert describe(rusty_pptx) == describe(pptx)


def merged_state(lib):
    table = table_of(lib)
    table.cell(0, 0).text = "a"
    table.cell(1, 1).text = "b"
    table.cell(0, 0).merge(table.cell(1, 1))
    cls = tc_range_class(lib)
    origin = table.cell(0, 0)._tc
    from_origin = cls.from_merge_origin(origin)
    whole = cls(table.cell(0, 0)._tc, table.cell(2, 3)._tc)
    out = [
        where(from_origin._other_tc),
        from_origin.dimensions,
        from_origin.contains_merged_cell,
        whole.contains_merged_cell,
    ]
    block = cls(table.cell(2, 0)._tc, table.cell(2, 2)._tc)
    table.cell(2, 0).text = "x"
    table.cell(2, 2).text = "y"
    block.move_content_to_origin()
    out.append([table.cell(2, c).text for c in range(4)])
    return out


def test_from_merge_origin_and_move_content_to_origin():
    assert merged_state(rusty_pptx) == merged_state(pptx)


def test_a_lazy_value_stays_as_first_read_while_the_table_changes():
    seen = []
    for lib in LIBS:
        table = table_of(lib)
        cls = tc_range_class(lib)
        block = cls(table.cell(0, 0)._tc, table.cell(1, 1)._tc)
        first = block.contains_merged_cell
        table.cell(0, 0).merge(table.cell(0, 1))
        seen.append(
            (
                first,
                block.contains_merged_cell,
                cls(table.cell(0, 0)._tc, table.cell(1, 1)._tc).contains_merged_cell,
            )
        )
    assert seen[0] == seen[1] == (False, False, True)


class Stand:
    def __init__(self, **attrs):
        self.__dict__.update(attrs)


def stand_ins():
    log = []

    def tc(row, col, **extra):
        return Stand(
            row_idx=row,
            col_idx=col,
            gridSpan=1,
            rowSpan=1,
            hMerge=False,
            vMerge=False,
            **extra,
        )

    grid = [[tc(r, c) for c in range(3)] for r in range(3)]
    rows = [Stand(tc_lst=cells) for cells in grid]
    tbl = Stand(tr_lst=rows)
    for row in grid:
        for cell in row:
            cell.tbl = tbl
    return tbl, grid, log


def test_stand_ins_with_the_attributes_upstream_reads():
    outcomes = []
    for lib in LIBS:
        cls = tc_range_class(lib)
        _tbl, grid, _ = stand_ins()
        block = cls(grid[2][2], grid[0][1])
        grid[1][1].gridSpan = 2
        outcomes.append(
            (
                block.dimensions,
                block.in_same_table,
                block.contains_merged_cell,
                [where(t) for t in block.iter_tcs()],
                [where(t) for t in block.iter_left_col_tcs()],
                [where(t) for t in block.iter_top_row_tcs()],
                [where(t) for t in block.iter_except_left_col_tcs()],
                [where(t) for t in block.iter_except_top_row_tcs()],
            )
        )
    assert outcomes[0] == outcomes[1]


def test_a_stand_in_without_a_table_raises_what_upstream_raises():
    outcomes = []
    for lib in LIBS:
        cls = tc_range_class(lib)
        block = cls(Stand(), Stand())
        steps = []
        for name in (
            "dimensions",
            "in_same_table",
            "contains_merged_cell",
            "_tbl",
            "_left",
        ):
            try:
                getattr(block, name)
            except Exception as exc:  # noqa: BLE001
                steps.append((name, type(exc).__name__, str(exc)))
        outcomes.append(steps)
    assert outcomes[0] == outcomes[1]
    assert len(outcomes[0]) == 5


def test_generators_run_nothing_until_their_first_step_and_iter_tcs_runs_its_first_read_at_once():
    outcomes = []
    for lib in LIBS:
        cls = tc_range_class(lib)
        tc = Stand(row_idx=0, col_idx=0)
        block = cls(tc, tc)
        steps = []
        for name in (
            "iter_except_left_col_tcs",
            "iter_except_top_row_tcs",
            "iter_left_col_tcs",
            "iter_tcs",
            "iter_top_row_tcs",
        ):
            try:
                generator = getattr(block, name)()
            except Exception as exc:  # noqa: BLE001
                steps.append((name, "call", type(exc).__name__, str(exc)))
                continue
            steps.append((name, "call", "ok", inspect.isgenerator(generator)))
            try:
                next(generator)
            except Exception as exc:  # noqa: BLE001
                steps.append((name, "next", type(exc).__name__, str(exc)))
            try:
                next(generator)
            except Exception as exc:  # noqa: BLE001
                steps.append((name, "again", type(exc).__name__))
        outcomes.append(steps)
    assert outcomes[0] == outcomes[1]


def test_each_iterator_is_a_generator_with_the_names_upstream_gives():
    names = []
    for lib in LIBS:
        table = table_of(lib)
        cls = tc_range_class(lib)
        block = cls(table.cell(0, 0)._tc, table.cell(1, 1)._tc)
        row = []
        for name in (
            "iter_except_left_col_tcs",
            "iter_except_top_row_tcs",
            "iter_left_col_tcs",
            "iter_tcs",
            "iter_top_row_tcs",
        ):
            generator = getattr(block, name)()
            row.append(
                (
                    inspect.isgenerator(generator),
                    generator.__name__,
                    generator.__qualname__,
                )
            )
            generator.close()
        names.append(row)
    assert names[0] == names[1]


@pytest.mark.parametrize("args", [(), (1,), (1, 2, 3)])
def test_constructor_argument_errors(args):
    messages = []
    for lib in LIBS:
        try:
            tc_range_class(lib)(*args)
        except TypeError as exc:
            messages.append(str(exc).replace("TcRange.__init__()", "__init__()"))
    assert len(messages) == 2
    assert messages[0] == messages[1]


def test_the_class_is_a_plain_python_class_over_object():
    shape = []
    for lib in LIBS:
        cls = tc_range_class(lib)
        shape.append(
            (
                cls.__mro__[1:],
                cls.__module__.split(".", 1)[1],
                cls.__qualname__,
                inspect.isfunction(cls.__dict__["__init__"]),
                inspect.isfunction(cls.__dict__["move_content_to_origin"]),
                type(cls.__dict__["from_merge_origin"]).__name__,
                type(cls.__dict__["dimensions"]).__name__,
            )
        )
    assert shape[0][0] == (object,) == shape[1][0]
    assert shape[0][1:] == shape[1][1:]
