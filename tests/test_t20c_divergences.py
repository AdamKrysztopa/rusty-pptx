"""DIV-096: two facts about the placeholder code that only a program studying that code notices. Each
test runs the same calls on python-pptx 1.0.2 and on rusty_pptx."""

from __future__ import annotations

import inspect
import pathlib
import subprocess
import sys
import types
from importlib import import_module

import pytest

ROOTS = pytest.mark.parametrize("root", ["pptx", "rusty_pptx"])
LOOP_XML = (
    '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    "<p:nvSpPr/><p:spPr/></p:sp>"
)


def cyclic_calls(root):
    ph = import_module(f"{root}.shapes.placeholder")
    autoshape = import_module(f"{root}.shapes.autoshape")
    calls = []

    class Loop(ph._InheritsDimensions, autoshape.Shape):
        @property
        def _base_placeholder(self):
            calls.append(1)
            return self

    element = import_module(f"{root}.oxml").parse_xml(LOOP_XML)
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(200)
    try:
        with pytest.raises(RecursionError, match="maximum recursion depth exceeded"):
            _ = Loop(element, None).height
    finally:
        sys.setrecursionlimit(limit)
    return len(calls)


def cold_cyclic_calls(root):
    """CPython 3.11 counts a builtin call until its instruction has specialized, so the depth moves
    with what ran before: each library is measured first thing in a process of its own."""
    code = (
        "import sys; from tests.test_t20c_divergences import cyclic_calls; "
        "print(cyclic_calls(sys.argv[1]))"
    )
    done = subprocess.run(
        [sys.executable, "-c", code, root],
        cwd=pathlib.Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-300:]
    return int(done.stdout)


def test_div_096_a_cyclic_inheritance_is_cut_off_at_a_different_depth():
    calls = cold_cyclic_calls if sys.version_info[:2] == (3, 11) else cyclic_calls
    upstream, ours = calls("pptx"), calls("rusty_pptx")
    if sys.version_info < (3, 12):
        # Before 3.12 the walk charges what upstream's lap counts, and the cycle is cut off where
        # python-pptx's is.
        assert upstream == ours
    else:
        assert upstream != ours
    assert 0 < upstream < 200
    assert 0 < ours < 200


@ROOTS
def test_div_096_the_code_of_a_placeholder_method_is_generated(root):
    ph = import_module(f"{root}.shapes.placeholder")
    method = ph.PicturePlaceholder.__dict__["insert_picture"]
    assert inspect.isfunction(method)
    assert method.__module__ == f"{root}.shapes.placeholder"
    from_file = method.__code__.co_filename.endswith("placeholder.py")
    assert from_file == (root == "pptx")
    try:
        inspect.getsource(method)
    except OSError:
        found = False
    else:
        found = True
    assert found == (root == "pptx")


def placeholders_of(root):
    lib = import_module(root)
    prs = lib.Presentation()
    return prs.slides.add_slide(prs.slide_layouts[8]).placeholders


@ROOTS
def test_div_096_placeholder_methods_are_not_plain_functions(root):
    ph = import_module(f"{root}.shapes.placeholder")
    for cls, name in (
        (ph.PicturePlaceholder, "insert_picture"),
        (ph.PicturePlaceholder, "_new_placeholder_pic"),
        (ph.PicturePlaceholder, "_get_or_add_image"),
        (ph._BaseSlidePlaceholder, "_replace_placeholder_with"),
    ):
        method = cls.__dict__[name]
        assert inspect.isfunction(method)
        assert method.__qualname__ == f"{cls.__name__}.{name}"
        assert str(inspect.signature(method)).startswith("(self, ")


def test_slide_placeholder_iterator_is_a_generator():
    theirs = iter(placeholders_of("pptx"))
    ours = iter(placeholders_of("rusty_pptx"))
    assert inspect.isgenerator(theirs)
    assert inspect.isgenerator(ours)
    for name in ("gi_code", "gi_frame", "gi_running", "gi_suspended", "gi_yieldfrom"):
        assert hasattr(theirs, name) == hasattr(types.GeneratorType, name)
        assert hasattr(ours, name) == hasattr(theirs, name)
    assert theirs.__name__ == ours.__name__
    assert [p.name for p in theirs] == [p.name for p in ours]


def outcome_of(call):
    try:
        value = call()
    except BaseException as exc:  # noqa: BLE001
        return "raised", type(exc).__name__, str(exc)
    return "ok", type(value).__name__, getattr(value, "name", value)


def generator_transcript(root, with_bare_send=False):
    def fresh():
        return iter(placeholders_of(root))

    def first_name(it):
        return outcome_of(lambda: next(it))

    out = []

    def line(label, setup, *steps):
        it = fresh()
        setup(it)
        out.append((label, [outcome_of(lambda step=step: step(it)) for step in steps]))

    nothing = lambda it: None
    advance = lambda it: next(it)
    line("close", nothing, lambda it: it.close(), first_name, lambda it: it.close())
    if with_bare_send:
        line("send()", nothing, lambda it: it.send(), first_name)
    line(
        "send(None)",
        nothing,
        lambda it: it.send(None),
        lambda it: it.send(1),
        first_name,
    )
    line("send(1) first", nothing, lambda it: it.send(1), first_name)
    line("throw", nothing, lambda it: it.throw(ValueError("x")), first_name)
    line("throw after next", advance, lambda it: it.throw(ValueError("x")), first_name)
    line("throw class", nothing, lambda it: it.throw(ValueError))
    line("throw int", nothing, lambda it: it.throw(1), first_name)
    line("throw GeneratorExit", nothing, lambda it: it.throw(GeneratorExit), first_name)
    line("throw StopIteration", nothing, lambda it: it.throw(StopIteration), first_name)
    line(
        "throw StopIteration later",
        advance,
        lambda it: it.throw(StopIteration),
        first_name,
    )
    line("close after next", advance, lambda it: it.close(), first_name)
    line(
        "exhausted",
        lambda it: list(it),
        first_name,
        lambda it: it.send(None),
        lambda it: it.send(1),
        lambda it: it.throw(KeyError("k")),
        lambda it: it.close(),
    )
    return out


def test_the_placeholder_iterator_follows_the_generator_protocol():
    ours = generator_transcript("rusty_pptx")
    theirs = generator_transcript("pptx")
    assert ours == theirs


def test_the_placeholder_iterator_has_the_generator_methods():
    for root in ("pptx", "rusty_pptx"):
        names = {n for n in dir(iter(placeholders_of(root))) if not n.startswith("__")}
        assert {"close", "send", "throw"} <= names


@ROOTS
def test_div_096_the_mixin_alone_has_no_instance_dict(root):
    mixin = import_module(f"{root}.shapes.placeholder")._InheritsDimensions
    bare = mixin()
    bare.anything = 1
    assert bare.__dict__ == {"anything": 1}


def a_picture_placeholder(root):
    lib = import_module(root)
    return (
        lib.Presentation()
        .slides.add_slide(lib.Presentation().slide_layouts[8])
        .placeholders[1]
    )


def test_an_instance_override_of_inherited_value_is_honoured():
    # python-pptx 1.0.2: placeholder.height == 123 after `_inherited_value = lambda name: 123`.
    results = {}
    for root in ("pptx", "rusty_pptx"):
        lib = import_module(root)
        prs = lib.Presentation()
        placeholder = prs.slides.add_slide(prs.slide_layouts[8]).placeholders[1]
        placeholder._inherited_value = lambda name: 123
        results[root] = placeholder.height
    assert results == {"pptx": 123, "rusty_pptx": 123}


def test_an_instance_override_of_effective_value_on_the_base_is_honoured():
    # python-pptx 1.0.2: the base placeholder's own `_effective_value` answers, 456.
    results = {}
    for root in ("pptx", "rusty_pptx"):
        lib = import_module(root)
        ph = import_module(f"{root}.shapes.placeholder")
        autoshape = import_module(f"{root}.shapes.autoshape")
        prs = lib.Presentation()
        layout_placeholder = prs.slide_layouts[8].placeholders[1]
        layout_placeholder._effective_value = lambda name: 456

        class Chain(ph._InheritsDimensions, autoshape.Shape):
            _base_placeholder = property(lambda self, base=layout_placeholder: base)

        element = prs.slides.add_slide(prs.slide_layouts[8]).placeholders[1]._element
        for child in element.xpath("./p:spPr/*"):
            child.getparent().remove(child)
        results[root] = Chain(element, None).height
    assert results == {"pptx": 456, "rusty_pptx": 456}


def test_an_instance_override_in_the_middle_of_a_chain_is_honoured_at_its_level():
    results = {}
    for root in ("pptx", "rusty_pptx"):
        lib = import_module(root)
        ph = import_module(f"{root}.shapes.placeholder")
        autoshape = import_module(f"{root}.shapes.autoshape")
        prs = lib.Presentation()
        layout_placeholder = prs.slide_layouts[8].placeholders[1]
        element = prs.slides.add_slide(prs.slide_layouts[8]).placeholders[1]._element
        for child in element.xpath("./p:spPr/*"):
            child.getparent().remove(child)

        class Middle(ph._InheritsDimensions, autoshape.Shape):
            _base_placeholder = property(lambda self, base=layout_placeholder: base)

        middle = Middle(element, None)
        middle._inherited_value = lambda name: 789

        class Top(ph._InheritsDimensions, autoshape.Shape):
            _base_placeholder = property(lambda self, base=middle: base)

        results[root] = (Top(element, None).width, Middle(element, None).width)
    assert results["pptx"] == results["rusty_pptx"]
    assert results["pptx"][0] == 789


def test_the_placeholder_iterator_has_upstreams_qualname():
    theirs = iter(a_picture_placeholder("pptx")._parent)
    ours = iter(a_picture_placeholder("rusty_pptx")._parent)
    assert theirs.__qualname__ == "SlidePlaceholders.__iter__.<locals>.<genexpr>"
    assert ours.__qualname__ == theirs.__qualname__
    assert ours.__name__ == theirs.__name__
