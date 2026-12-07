"""`Categories` answers a flattened walk and an integer index from core when nothing along the way
is replaced, and runs upstream's statements otherwise: the two agree with each other and with
python-pptx. Counts a file only declares are tried on rusty_pptx alone."""

import importlib
from pathlib import Path

import pytest

CORPUS = Path(__file__).resolve().parent / "corpus" / "upstream"
LIBS = ("pptx", "rusty_pptx")


def mod(lib, name):
    return importlib.import_module(f"{lib}.{name}")


def pt(idx, text):
    return f'<c:pt idx="{idx}"><c:v>{text}</c:v></c:pt>'


def flat(pts, count="4"):
    return (
        f'<c:cat><c:strRef><c:strCache><c:ptCount val="{count}"/>{pts}'
        "</c:strCache></c:strRef></c:cat>"
    )


def multi(levels, count="4"):
    body = "".join(f"<c:lvl>{level}</c:lvl>" for level in levels)
    return (
        "<c:cat><c:multiLvlStrRef><c:multiLvlStrCache>"
        f'<c:ptCount val="{count}"/>{body}'
        "</c:multiLvlStrCache></c:multiLvlStrRef></c:cat>"
    )


LEAVES = pt(0, "SF") + pt(1, "LA") + pt(2, "NY") + pt(3, "AL")
INPUTS = {
    "flat": flat(pt(0, "a") + pt(2, "c")),
    "multi": multi([LEAVES, pt(0, "CA") + pt(2, "NY"), pt(1, "US")]),
    "empty parent": multi([pt(0, "a") + pt(1, "b"), ""], "2"),
    "no levels": multi([]),
    "empty leaf": multi(["", pt(0, "p")]),
    "document order": multi([pt(3, "x") + pt(1, "y"), pt(2, "Q") + pt(0, "P")]),
    "empty v": multi(['<c:pt idx="0"><c:v/></c:pt>', pt(0, "p")], "1"),
    "numeric": "<c:cat><c:numRef><c:numCache><c:ptCount val='2'/>"
    f"{pt(0, '1.5')}</c:numCache></c:numRef></c:cat>",
    "duplicate and beyond": flat(pt(0, "a") + pt(0, "z") + pt(7, "q"), "2"),
    "no v": flat('<c:pt idx="1"/>'),
    "bad parent idx": multi([pt(0, "a"), pt("x", "P")], "1"),
    "bad parent": multi([pt(0, "a"), '<c:pt idx="0"/>'], "1"),
    "no cat": "",
}
KEYS = [
    0,
    1,
    3,
    4,
    -1,
    -4,
    -5,
    True,
    False,
    10**30,
    -(10**30),
    2**63 - 1,
    -(2**63),
    1.0,
    "a",
    None,
    slice(0, 2),
]


def x_chart(lib, cat):
    parse = mod(lib, "oxml").parse_xml
    ns = mod(lib, "oxml.ns").nsdecls("c")
    ser = f'<c:ser><c:idx val="0"/><c:order val="0"/>{cat}</c:ser>'
    return parse(f"<c:barChart {ns}>{ser}</c:barChart>")


def outcome(read):
    try:
        return ("value", read())
    except Exception as exc:  # noqa: BLE001
        return ("raised", type(exc).__name__, str(exc))


def category(value):
    if isinstance(value, str):
        return (type(value).__name__, str(value), repr(value.idx))
    return type(value).__name__


def labels(cats):
    return outcome(lambda: cats.flattened_labels)


def forced(lib):
    """A trivial subclass: its type is not the shipped class, so the statements run."""

    class Subclass(mod(lib, "chart.category").Categories):
        pass

    return Subclass


@pytest.mark.parametrize("name", INPUTS)
def test_the_two_flattened_walks_agree_with_python_pptx(name):
    seen = {}
    for lib in LIBS:
        cls = mod(lib, "chart.category").Categories
        seen[lib, "walk"] = labels(cls(x_chart(lib, INPUTS[name])))
        seen[lib, "statements"] = labels(forced(lib)(x_chart(lib, INPUTS[name])))
    assert len(set(map(repr, seen.values()))) == 1, seen


def test_the_two_flattened_walks_agree_on_every_chart_of_the_corpus():
    charts = 0
    for deck in sorted(CORPUS.glob("*.pptx")):
        results = []
        for lib in LIBS:
            prs = mod(lib, "api").Presentation(str(deck))
            found = []
            for slide in prs.slides:
                for shape in slide.shapes:
                    if not getattr(shape, "has_chart", False):
                        continue
                    for plot in shape.chart.plots:
                        element = plot._element
                        found.append(labels(plot.categories))
                        found.append(labels(forced(lib)(element)))
                        assert found[-1] == found[-2], (lib, deck.name)
            results.append(found)
        assert results[0] == results[1], deck.name
        charts += len(results[0]) // 2
    assert charts > 50


@pytest.mark.parametrize("name", ["flat", "multi", "document order", "no v", "no cat"])
@pytest.mark.parametrize("key", KEYS, ids=lambda key: f"{key!r:.24}")
def test_an_index_answers_as_python_pptx(name, key):
    seen = []
    for lib in LIBS:
        module = mod(lib, "chart.category")
        cats = module.Categories(x_chart(lib, INPUTS[name]))
        found = [outcome(lambda cats=cats: category(cats[key]))]
        levels = [] if name == "no v" else list(cats.levels)
        for level in levels:
            found.append(outcome(lambda level=level: category(level[key])))
        seen.append(found)
    assert seen[0] == seen[1]


class Index(int):
    """An int subclass takes the path any other index takes."""


def test_an_int_subclass_index_is_the_callers_object():
    for lib in LIBS:
        cats = mod(lib, "chart.category").Categories(x_chart(lib, INPUTS["flat"]))
        key = Index(1)
        assert cats[key].idx is key


@pytest.mark.parametrize("override", ["levels", "_parentage", "__iter__"])
@pytest.mark.parametrize("name", ["flat", "multi"])
def test_an_overridden_member_is_honoured(override, name):
    seen = []
    for lib in LIBS:
        module = mod(lib, "chart.category")
        calls = []
        base = getattr(module.Categories, override)

        def replacement(self, *args, base=base, calls=calls):
            calls.append(len(args))
            if override == "levels":
                return list(reversed(base.fget(self)))
            return base(self, *args)

        member = property(replacement) if override == "levels" else replacement
        cls = type("Sub", (module.Categories,), {override: member})
        seen.append((labels(cls(x_chart(lib, INPUTS[name]))), calls))
    assert seen[0] == seen[1]


# python-pptx would build a list of this many slots, so these run on rusty_pptx alone: the first
# count has more slots than a list can hold, and the allocator refuses the second at once.
@pytest.mark.parametrize("count", ["99999999999999999999999", str(2**59)])
@pytest.mark.parametrize(
    "read",
    [
        lambda module, element: element.cat_pts,
        lambda module, element: module.Categories(element)[0],
        lambda module, element: next(iter(module.Categories(element))),
        lambda module, element: module.Categories(element).flattened_labels,
    ],
    ids=["cat_pts", "index", "iter", "flattened"],
)
def test_a_count_no_list_can_hold_is_a_memory_error(count, read):
    module = mod("rusty_pptx", "chart.category")
    element = x_chart("rusty_pptx", flat(pt(0, "a"), count))
    with pytest.raises(MemoryError):
        read(module, element)


def test_a_declared_count_costs_the_core_nothing():
    module = mod("rusty_pptx", "chart.category")
    cats = module.Categories(
        x_chart("rusty_pptx", flat(pt(0, "a"), "99999999999999999999999"))
    )
    assert cats.depth == 1
    assert cats.levels == []
    with pytest.raises(OverflowError):
        len(cats)
