"""DIV-125: the category iterators have a generator's name and methods and are not generator
objects."""

import importlib
import inspect
import types

import pytest

LIBS = ("pptx", "rusty_pptx")
FRAME_MEMBERS = ("gi_frame", "gi_running", "gi_code", "gi_yieldfrom", "gi_suspended")


def categories(lib):
    parse = importlib.import_module(f"{lib}.oxml").parse_xml
    nsdecls = importlib.import_module(f"{lib}.oxml.ns").nsdecls
    cls = importlib.import_module(f"{lib}.chart.category").Categories
    return cls(
        parse(
            f"<c:barChart {nsdecls('c')}><c:ser><c:cat><c:multiLvlStrRef><c:multiLvlStrCache>"
            '<c:ptCount val="2"/><c:lvl><c:pt idx="0"><c:v>a</c:v></c:pt>'
            '<c:pt idx="1"><c:v>b</c:v></c:pt></c:lvl>'
            "</c:multiLvlStrCache></c:multiLvlStrRef></c:cat></c:ser></c:barChart>"
        )
    )


ITERATORS = {
    "__iter__": iter,
    "_iter_flattened_categories": lambda cats: cats._iter_flattened_categories(),
}


@pytest.mark.parametrize("name", ITERATORS)
def test_div_125_category_iterators_are_not_generator_objects(name):
    facts = {}
    for lib in LIBS:
        it = ITERATORS[name](categories(lib))
        kind = type(it)
        shared = (
            kind.__module__,
            kind.__name__,
            it.__name__,
            it.__qualname__,
            iter(it) is it,
            [hasattr(it, member) for member in ("send", "throw", "close")],
            str(next(it)),
            it.close(),
            next(it, "ended"),
        )
        own = (
            inspect.isgenerator(it),
            isinstance(it, types.GeneratorType),
            [hasattr(it, member) for member in FRAME_MEMBERS],
        )
        facts[lib] = (shared, own)
    assert facts["pptx"][0] == facts["rusty_pptx"][0]
    # gi_suspended is new in CPython 3.11.
    assert facts["pptx"][1][:2] == (True, True)
    assert all(facts["pptx"][1][2][:4])
    assert facts["rusty_pptx"][1] == (False, False, [False] * len(FRAME_MEMBERS))
