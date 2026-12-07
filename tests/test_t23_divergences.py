"""Divergence tests for T23: the iterators of tables and the objects a table method is not given."""

import importlib
import inspect
import pathlib

import pptx
import pytest
import rusty_pptx

DECK = "tests/corpus/upstream/tbl-cell.pptx"


def table_of(lib):
    return next(s for s in lib.Presentation(DECK).slides[0].shapes if s.has_table).table


def test_cell_iterators_are_generators():
    kinds = {}
    for lib in (pptx, rusty_pptx):
        table = table_of(lib)
        row_cells = table.rows[0].cells
        for label, it in (
            ("iter_cells", table.iter_cells()),
            ("row cells", iter(row_cells)),
            ("iter_tcs", table._tbl.iter_tcs()),
        ):
            assert iter(it) is it
            first = next(it)
            rest = list(it)
            assert first is not None and rest
            assert list(it) == []
            with pytest.raises(StopIteration):
                next(it)
            kinds[lib.__name__, label] = (
                inspect.isgenerator(it),
                hasattr(it, "send"),
                hasattr(it, "close"),
                type(it).__name__,
            )
    for label in ("iter_cells", "row cells", "iter_tcs"):
        assert kinds["pptx", label] == (True, True, True, "generator")
        assert kinds["rusty_pptx", label] == kinds["pptx", label]


def test_table_iterators_have_the_generator_methods():
    outcome = {}
    for lib in (pptx, rusty_pptx):
        table = table_of(lib)
        results = []
        for label, call in (
            ("close", lambda it: it.close()),
            ("send", lambda it: it.send()),
            ("send none", lambda it: type(it.send(None)).__name__),
            ("throw", lambda it: it.throw(ValueError("x"))),
        ):
            it = table.iter_cells()
            try:
                results.append((label, call(it)))
            except Exception as exc:  # noqa: BLE001
                results.append((label, type(exc).__name__))
        outcome[lib.__name__] = results
    expected = [
        ("close", None),
        ("send", "TypeError"),
        ("send none", "_Cell"),
        ("throw", "ValueError"),
    ]
    assert outcome["pptx"] == expected
    assert outcome["rusty_pptx"] == expected


def test_div_100_each_row_is_read_when_its_turn_comes_and_the_iterator_then_stays_ended():
    remaining = []
    for lib in (pptx, rusty_pptx):
        table = table_of(lib)
        it = table.iter_cells()
        next(it)
        rows = table._tbl.xpath("a:tr")
        rows[1].getparent().remove(rows[1])
        remaining.append(len(list(it)))
        with pytest.raises(StopIteration):
            next(it)
    assert remaining[0] == remaining[1] > 0


def test_div_101_merge_and_split_refuse_a_cell_that_is_not_an_element_of_the_package():
    class Stand:
        pass

    for lib in (pptx, rusty_pptx):
        table = table_of(lib)
        cell_class = importlib.import_module(lib.__name__ + ".table")._Cell
        foreign = cell_class(Stand(), table)
        with pytest.raises(AttributeError):
            foreign.merge(table.cell(0, 0))
        stand = Stand()
        stand.tbl = object()
        cell = cell_class(stand, table)
        if lib is rusty_pptx:
            with pytest.raises(NotImplementedError, match="foreign element"):
                cell.merge(cell)
        else:
            with pytest.raises(AttributeError):
                cell.merge(cell)


def test_div_101_a_native_method_called_with_the_wrong_object_names_its_descriptor():
    table_class = importlib.import_module("pptx.table").Table
    with pytest.raises(AttributeError, match="no attribute '_tbl'"):
        table_class.cell(None, 0, 0)
    native = importlib.import_module("rusty_pptx.table").Table
    with pytest.raises(TypeError, match="descriptor 'cell' for 'Table' objects"):
        native.cell(None, 0, 0)


def test_div_100_chains_through_python_code_may_end_in_recursion_error_earlier_than_python_pptx():
    from tests.test_t23_regressions import run_chain

    def outcome(root, limit, middle, depth):
        chain = []
        for _ in range(depth):
            chain += [[middle, 1], ["T", 1]]
        code, out = run_chain(root, limit, "real", chain)
        assert code == 0
        return out[0]

    for middle, depth in (("G", 3000), ("I", 3000), ("M", 3000)):
        assert outcome("rusty_pptx", 10000, middle, depth) == outcome(
            "pptx", 10000, middle, depth
        )


def test_div_100_an_empty_source_under_python_iterators_ends_a_few_levels_apart():
    from tests.test_t23_regressions import run_chain

    def first_failing(root):
        for depth in range(180, 206):
            code, out = run_chain(root, 200, "empty", [["P", 5], ["T", depth]])
            assert code == 0
            if out[0] != "StopIteration":
                return depth
        return None

    assert first_failing("rusty_pptx") == first_failing("pptx")


def test_div_100_a_raising_source_behind_c_and_python_iterators_is_reached_without_the_chain_depth():
    from tests.test_t23_regressions import run_chain

    chain = [["M", 50], ["P", 1], ["M", 50], ["I", 1], ["T", 202]]
    outcomes = {}
    for root in ("pptx", "rusty_pptx"):
        code, out = run_chain(root, 200, "broken", chain)
        assert code == 0
        outcomes[root] = out[0]
    assert outcomes["rusty_pptx"] == outcomes["pptx"]


def test_table_generators_have_their_code_in_the_table_modules():
    # python-pptx 1.0.2: the code of each is in pptx/table.py or pptx/oxml/table.py.
    paths = {}
    for lib in (pptx, rusty_pptx):
        table = table_of(lib)
        paths[lib.__name__] = [
            it.gi_code.co_filename
            for it in (
                table.iter_cells(),
                iter(table.rows[0].cells),
                table._tbl.iter_tcs(),
            )
        ]
    assert all(path.endswith("table.py") for path in paths["pptx"])
    ours = paths["rusty_pptx"]
    root = pathlib.Path(rusty_pptx.__file__).parent
    assert [pathlib.Path(p).relative_to(root).as_posix() for p in ours] == [
        "table.py",
        "table.py",
        "oxml/table.py",
    ]
    assert all(pathlib.Path(p).is_file() for p in ours)
