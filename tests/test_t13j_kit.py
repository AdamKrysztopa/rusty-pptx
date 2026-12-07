"""T13j: tables on the binding kit: the three iterators are generators, and no table file hand-rolls the kit."""

from __future__ import annotations

import ast
import importlib
import os
import pathlib
import re
import subprocess
import sys
import warnings

import pptx
import pytest
import rusty_pptx

REPO = pathlib.Path(__file__).resolve().parent.parent
DECK = str(REPO / "tests/corpus/upstream/tbl-cell.pptx")
LIBS = (pptx, rusty_pptx)


def table_of(lib):
    return next(s for s in lib.Presentation(DECK).slides[0].shapes if s.has_table).table


def table_class(lib):
    return importlib.import_module(lib.__name__ + ".table").Table


MAKERS = {
    "iter_cells": lambda lib: table_of(lib).iter_cells(),
    "row": lambda lib: iter(table_of(lib).rows[0].cells),
    "iter_tcs": lambda lib: table_of(lib)._tbl.iter_tcs(),
}

QUALNAMES = {
    "iter_cells": "Table.iter_cells.<locals>.<genexpr>",
    "row": "_CellCollection.__iter__.<locals>.<genexpr>",
    "iter_tcs": "CT_Table.iter_tcs.<locals>.<genexpr>",
}


ELEMENT_NAMES = {"BaseOxmlElement": "CT_TableCell"}  # DIV-073: one native element class


def outcome(call):
    """`("ok", type name)` or `("err", exception type name, text)`."""
    try:
        value = call()
    except BaseException as exc:  # noqa: BLE001
        return ("err", type(exc).__name__, str(exc))
    return ("ok", ELEMENT_NAMES.get(type(value).__name__, type(value).__name__))


def transcript(make):
    """The probe of the plan's section 2 over one iterator maker: every call, then what `next` does."""
    out = []

    def step(label, it, call):
        out.append((label, outcome(call)))

    def fresh():
        return make()

    it = fresh()
    step("close", it, it.close)
    step("next after close", it, lambda: next(it))
    step("close twice", it, it.close)
    it = fresh()
    step("send()", it, it.send)
    step("next after bad send()", it, lambda: next(it))
    it = fresh()
    step("send(1) fresh", it, lambda: it.send(1))
    step("next after", it, lambda: next(it))
    it = fresh()
    step("send(None) fresh", it, lambda: it.send(None))
    step("send(1) started", it, lambda: it.send(1))
    it = fresh()
    step("throw fresh", it, lambda: it.throw(ValueError("x")))
    step("next after throw", it, lambda: next(it))
    it = fresh()
    next(it)
    step("throw started", it, lambda: it.throw(ValueError("x")))
    step("next after throw started", it, lambda: next(it))
    it = fresh()
    next(it)
    step("throw(StopIteration) started", it, lambda: it.throw(StopIteration))
    step("next after throw(StopIteration)", it, lambda: next(it))
    it = fresh()
    step("throw(StopIteration) fresh", it, lambda: it.throw(StopIteration))
    step("next after throw(StopIteration) fresh", it, lambda: next(it))
    it = fresh()
    step("throw(1)", it, lambda: it.throw(1))
    step("next after throw(1)", it, lambda: next(it))
    it = fresh()
    next(it)
    step("throw(GeneratorExit)", it, lambda: it.throw(GeneratorExit))
    it = fresh()
    next(it)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        step("throw(ValueError, 'x')", it, lambda: it.throw(ValueError, "x"))
    it = fresh()
    next(it)
    step("send(1) after the first next", it, lambda: it.send(1))
    return out


def shape_of(entry):
    """The part of an outcome both libraries are compared on: the type names, and the text where it is CPython's."""
    kind, *rest = entry
    if kind == "ok":
        return entry
    return (kind, rest[0])


CPYTHON_TEXT = {
    "send(1) fresh",
    "throw(StopIteration) started",
    "throw(1)",
}


@pytest.mark.parametrize("kind", sorted(MAKERS))
def test_table_iterator_transcript_matches_python_pptx(kind):
    oracle = transcript(lambda: MAKERS[kind](pptx))
    candidate = transcript(lambda: MAKERS[kind](rusty_pptx))
    assert [(label, shape_of(entry)) for label, entry in candidate] == [
        (label, shape_of(entry)) for label, entry in oracle
    ]
    texts = {label: entry for label, entry in oracle if label in CPYTHON_TEXT}
    assert {
        label: entry for label, entry in candidate if label in CPYTHON_TEXT
    } == texts
    assert set(texts) == CPYTHON_TEXT


@pytest.mark.parametrize("kind", sorted(MAKERS))
def test_send_without_an_argument_is_a_type_error_in_both(kind):
    seen = {}
    for lib in LIBS:
        seen[lib.__name__] = outcome(MAKERS[kind](lib).send)
    assert {entry[:2] for entry in seen.values()} == {("err", "TypeError")}


class Holder:
    """Stands for a `CT_Table`: `iter_tcs()` is the iterator it was made with."""

    def __init__(self, inner):
        self.inner = inner

    def iter_tcs(self):
        return self.inner


def level(lib, inner):
    return table_class(lib)(Holder(inner), None).iter_cells()


def chain(lib, depth=3):
    its = [table_of(lib)._tbl.iter_tcs()]
    for _ in range(depth):
        its.append(level(lib, its[-1]))
    next(its[depth])
    return its


def after(its):
    return [(f"level{k}", outcome(lambda it=it: next(it))) for k, it in enumerate(its)]


def chain_transcript(lib):
    out = []
    its = chain(lib)
    out.append(("throw into level 2", outcome(lambda: its[2].throw(ValueError("m")))))
    out += after(its)
    its = chain(lib)
    out.append(("close level 2", outcome(its[2].close)))
    out += after(its)
    its = chain(lib)
    out.append(("close level 3", outcome(its[3].close)))
    out += after(its)
    return out


class Reentering:
    """An iterator whose `__next__` runs `action()` first: the code a generator below it calls."""

    def __init__(self, action):
        self.action = action

    def __iter__(self):
        return self

    def __next__(self):
        return self.action()


def reentry_transcript(lib):
    out = []
    box = {}
    outer = level(lib, Reentering(lambda: next(box["outer"])))
    box["outer"] = outer
    out.append(("next(outer) from its source", outcome(lambda: next(outer))))
    out.append(("next(outer) again", outcome(lambda: next(outer))))

    box = {}
    middle = level(lib, Reentering(lambda: next(box["middle"])))
    box["middle"] = middle
    top = level(lib, middle)
    out.append(
        (
            "next(outer), source of the middle calls next(middle)",
            outcome(lambda: next(top)),
        )
    )
    out.append(("next(middle)", outcome(lambda: next(middle))))
    out.append(("next(outer) again", outcome(lambda: next(top))))

    for name, action in (
        ("close", lambda o: o.close()),
        ("throw", lambda o: o.throw(ValueError("y"))),
        ("send", lambda o: o.send(None)),
    ):
        box = {}
        outer = level(
            lib, Reentering(lambda action=action, box=box: action(box["outer"]))
        )
        box["outer"] = outer
        out.append((f"source calls outer.{name}()", outcome(lambda o=outer: next(o))))
    return out


def test_chain_levels_end_as_generators_do():
    assert chain_transcript(rusty_pptx) == chain_transcript(pptx)
    assert [e for _, e in chain_transcript(pptx)][:5] == [
        ("err", "ValueError", "m"),
        ("ok", "CT_TableCell"),
        ("ok", "_Cell"),
        ("err", "StopIteration", ""),
        ("err", "StopIteration", ""),
    ]


def test_reentry_into_a_running_level_is_a_value_error_as_for_generators():
    assert reentry_transcript(rusty_pptx) == reentry_transcript(pptx)
    seen = dict(reentry_transcript(pptx))
    assert seen["next(outer) from its source"] == (
        "err",
        "ValueError",
        "generator already executing",
    )
    assert seen["next(outer) again"] == ("err", "StopIteration", "")


@pytest.mark.parametrize("kind", sorted(MAKERS))
def test_table_iterator_names_are_the_generator_expressions_upstream_runs(kind):
    names = {}
    for lib in LIBS:
        it = MAKERS[kind](lib)
        names[lib.__name__] = (type(it).__name__, it.__name__, it.__qualname__)
    assert names["pptx"] == ("generator", "<genexpr>", QUALNAMES[kind])
    assert names["rusty_pptx"] == names["pptx"]


CYCLE_THROUGH_TABLE_ITERATOR = """
import gc, weakref
from rusty_pptx.table import Table

class Stub:
    def iter_tcs(self):
        return iter([1, 2, 3])

stub = Stub()
table = Table(stub, None)
it = table.iter_cells()
if STEP:
    next(it)
table.keep = it
ref = weakref.ref(stub)
kept = it if KEEP else None
del stub, table, it
gc.collect()
print(ref() is None)
"""


def cycle_collected(step, keep):
    code = CYCLE_THROUGH_TABLE_ITERATOR.replace("STEP", repr(step)).replace(
        "KEEP", repr(keep)
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@pytest.mark.parametrize("step", [False, True])
def test_a_cycle_through_a_table_iterator_is_collected(step):
    assert cycle_collected(step, False) == "True"


@pytest.mark.parametrize("step", [False, True])
def test_the_table_cycle_probe_sees_a_live_iterator(step):
    assert cycle_collected(step, True) == "False"


def test_no_check_bindings_line_names_a_table_file():
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts/check_bindings.py")],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    own = re.compile(
        r"^(?:crates/rusty-pptx-py/src/)?(?:oxml_)?table\.rs:"
        r"|^(?:python/rusty_pptx/)(?:table|oxml/table|oxml/shapes/graphfrm)\.py:"
    )
    lines = [
        line for line in (done.stdout + done.stderr).splitlines() if own.match(line)
    ]
    assert lines == []


def _assert_table_declarations_only(text):
    tree = ast.parse(text)
    adapters = {"_generator_adapter", "_iter_cells_adapter"}
    # Only the named generator code templates may contain comprehension clauses.
    allowed = {
        clause
        for statement in tree.body
        if isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(statement.targets[0], ast.Name)
        and statement.targets[0].id in adapters
        for node in ast.walk(statement.value)
        if isinstance(node, ast.GeneratorExp)
        for clause in node.generators
    }
    for node in ast.walk(tree):
        if isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            assert node in allowed, "loop outside a table generator declaration"
    for banned in (
        r"\binspect\b",
        r"(?<!lazy)property\(",
        r"\bsetattr\(",
        r"\bdelattr\(",
        r"\._init\b",
        r"__signature__",
        r"__eq__|__ne__|__getitem__|__init__",
    ):
        assert not re.findall(banned, text), banned


def test_table_py_holds_declarations_only():
    _assert_table_declarations_only(
        (REPO / "python/rusty_pptx/table.py").read_text("utf-8")
    )


@pytest.mark.parametrize(
    "statement", ["for item in (): pass", "_other = (item for item in ())"]
)
def test_table_declarations_reject_loops_outside_generator_templates(statement):
    with pytest.raises(
        AssertionError, match="loop outside a table generator declaration"
    ):
        _assert_table_declarations_only(statement)


def cell_of(lib):
    return table_of(lib).cell(0, 0)


def table_module(lib):
    return importlib.import_module(lib.__name__ + ".table")


def set_margin(lib):
    cell_of(lib).margin_left = "x"


CALLS = {
    "cell __eq__ without an argument": lambda lib: cell_of(lib).__eq__(),
    "hash of a cell": lambda lib: hash(cell_of(lib)),
    "cell()": lambda lib: table_of(lib).cell(),
    "cell(0)": lambda lib: table_of(lib).cell(0),
    "cell(0, 0, 0)": lambda lib: table_of(lib).cell(0, 0, 0),
    "cell by keyword": lambda lib: table_of(lib).cell(row_idx=0, col_idx=0),
    "rows[99]": lambda lib: table_of(lib).rows[99],
    "columns[-1]": lambda lib: table_of(lib).columns[-1],
    "cells[99]": lambda lib: table_of(lib).rows[0].cells[99],
    "rows['a']": lambda lib: table_of(lib).rows["a"],
    "_validate_margin_value()": lambda lib: table_module(
        lib
    )._Cell._validate_margin_value(),
    "_validate_margin_value('x')": lambda lib: table_module(
        lib
    )._Cell._validate_margin_value("x"),
    "_validate_margin_value(mv=1)": lambda lib: table_module(
        lib
    )._Cell._validate_margin_value(mv=1),
    "margin_left = 'x'": set_margin,
    "Table()": lambda lib: table_module(lib).Table(),
    "_Cell(1)": lambda lib: table_module(lib)._Cell(1),
    "iter_cells(1)": lambda lib: table_of(lib).iter_cells(1),
}


@pytest.mark.parametrize("name", sorted(CALLS))
def test_table_call_errors_match_upstream(name):
    call = CALLS[name]
    assert outcome(lambda: call(rusty_pptx)) == outcome(lambda: call(pptx))


def test_a_cell_is_unhashable_and_compares_by_element():
    for lib in LIBS:
        table = table_of(lib)
        cell = table.cell(0, 0)
        assert table.cell(0, 0) is not cell
        assert table.cell(0, 0) == cell
        assert (table.cell(0, 0) != cell) is False
        assert cell != 1
        assert type(cell).__hash__ is None


def test_lazy_properties_cache_under_upstreams_names():
    seen = {}
    for lib in LIBS:
        table = table_of(lib)
        cell = table.cell(0, 0)
        _ = (table.rows, table.columns, cell.fill)
        seen[lib.__name__] = (
            sorted(vars(table)),
            sorted(set(vars(cell)) - {"_parent"}),
            sorted(set(vars(table.rows)) - {"_parent"}),
        )
    assert seen["rusty_pptx"] == seen["pptx"]
    assert seen["pptx"][0] == ["_graphic_frame", "_tbl", "columns", "rows"]


def frame_class(lib):
    return importlib.import_module(
        lib.__name__ + ".oxml.shapes.graphfrm"
    ).CT_GraphicalObjectFrame


INT_CALLS = {
    "rows[big]": lambda lib: table_of(lib).rows[10**640],
    "columns[-big]": lambda lib: table_of(lib).columns[-(10**640)],
    "cells[big]": lambda lib: table_of(lib).rows[0].cells[10**640],
    "_validate_margin_value(big)": lambda lib: table_module(
        lib
    )._Cell._validate_margin_value(10**640),
    "new_graphicFrame(x=big)": lambda lib: frame_class(lib).new_graphicFrame(
        1, "n", 10**640, 0, 1, 1
    ),
    "new_table_graphicFrame(x=big)": lambda lib: frame_class(
        lib
    ).new_table_graphicFrame(1, "n", 1, 1, 10**640, 0, 1, 1),
}


@pytest.mark.parametrize("name", sorted(INT_CALLS))
def test_an_integer_in_a_message_or_in_xml_meets_the_digit_limit_as_upstream_does(name):
    call = INT_CALLS[name]
    limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(640)
    try:
        got = outcome(lambda: call(rusty_pptx))
        expected = outcome(lambda: call(pptx))
    finally:
        sys.set_int_max_str_digits(limit)
    assert got == expected


FACTORIES = {
    "CT_Table._tbl_tmpl": ("oxml.table", "CT_Table", "_tbl_tmpl"),
    "CT_Table.new_tbl": ("oxml.table", "CT_Table", "new_tbl"),
    "CT_TableCell.new": ("oxml.table", "CT_TableCell", "new"),
    "CT_GraphicalObjectFrame.new_graphicFrame": (
        "oxml.shapes.graphfrm",
        "CT_GraphicalObjectFrame",
        "new_graphicFrame",
    ),
    "CT_GraphicalObjectFrame.new_table_graphicFrame": (
        "oxml.shapes.graphfrm",
        "CT_GraphicalObjectFrame",
        "new_table_graphicFrame",
    ),
    "CT_GraphicalObjectFrame.new_chart_graphicFrame": (
        "oxml.shapes.graphfrm",
        "CT_GraphicalObjectFrame",
        "new_chart_graphicFrame",
    ),
    "CT_GraphicalObjectFrame.new_ole_object_graphicFrame": (
        "oxml.shapes.graphfrm",
        "CT_GraphicalObjectFrame",
        "new_ole_object_graphicFrame",
    ),
}
FACTORY_SHAPES = {
    "no arguments": ((), {}),
    "twelve positional": ((1,) * 12, {}),
    "duplicate cls": ((), {"cls": 1}),
    "unexpected self": ((), {"self": 1}),
    "unknown keyword": ((), {"zzz": 1}),
    "positional and keyword for the first parameter": ((1,), {"id_": 1}),
    "one positional": ((1,), {}),
    "two positional": ((1, 2), {}),
}


def factory(lib, row):
    module, cls, name = FACTORIES[row]
    return getattr(
        getattr(importlib.import_module(f"{lib.__name__}.{module}"), cls), name
    )


@pytest.mark.parametrize("shape", sorted(FACTORY_SHAPES))
@pytest.mark.parametrize("row", sorted(FACTORIES))
def test_factory_argument_errors_match_upstream(row, shape):
    args, kwargs = FACTORY_SHAPES[shape]
    assert outcome(lambda: factory(rusty_pptx, row)(*args, **kwargs)) == outcome(
        lambda: factory(pptx, row)(*args, **kwargs)
    )


def function_body(text, name):
    found = re.search(rf"\nfn {name}<'py>\(.*?\n\}}\n", text, re.DOTALL)
    assert found, name
    return found.group(0)


def test_every_factory_binds_through_its_row():
    text = (REPO / "crates/rusty-pptx-py/src/oxml_table.rs").read_text("utf-8")
    literal = ("unpack(", "bind_class(", "bind_required(", "bind_with(")
    for name in (
        "tbl_tmpl",
        "table_cell_new",
        "new_graphic_frame",
        "new_table_graphic_frame",
        "new_chart_graphic_frame",
        "new_ole_object_graphic_frame",
        "new_tbl",
    ):
        body = function_body(text, name)
        assert "kit::bind!(" in body, name
        assert not [word for word in literal if word in body], name
