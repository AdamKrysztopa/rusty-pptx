"""The binding kit's forwarding of a dunder cannot be redirected by a subclass or an instance
that defines the hidden method's name: what one object does never changes what another does.

Each case runs in a fresh process, for the library and for python-pptx, and compares what is
printed. python-pptx has no hidden name, so the attribute set there is inert: the results are the
reference."""

from __future__ import annotations

import subprocess
import sys
import textwrap

import pytest

PROBE = textwrap.dedent(
    """
    import importlib, sys
    cls = getattr(importlib.import_module(sys.argv[1] + ".shared"), sys.argv[4])
    dunder, how = sys.argv[2], sys.argv[3]
    extra = () if sys.argv[4] == "ElementProxy" else (object(),)
    owner = sys.argv[4] if dunder == "__init__" else "ElementProxy"

    def boom(self, *a, **k):
        raise RuntimeError("hijacked")

    other = {"__eq__": cls.__ne__, "__ne__": cls.__eq__, "__init__": boom}[dunder]
    hidden = "__kit_%s_%s" % (dunder.strip("_"), owner)

    def run(obj, rhs):
        try:
            return {"__eq__": lambda: obj == rhs, "__ne__": lambda: obj != rhs,
                    "__init__": lambda: cls.__init__(obj, object(), *extra)}[dunder]()
        except BaseException as error:
            return type(error).__name__

    if how == "subclass":
        Poison = type("Poison", (cls,), {hidden: other})
    else:
        Poison = type("Poison", (cls,), {})
    element = object()
    a = Poison(element, *extra)
    if how == "instance":
        a.__dict__[hidden] = other.__get__(a)
    print("poisoned", run(a, a))
    b, c = cls(element, *extra), cls(object(), *extra)
    print("ordinary same", run(b, b), "different", run(b, c))
    print("ordinary again", run(cls(element, *extra), cls(element, *extra)))
    """
)


def probe(package, dunder, how, cls):
    done = subprocess.run(
        [sys.executable, "-B", "-c", PROBE, package, dunder, how, cls],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.splitlines()


@pytest.mark.parametrize(
    "cls", ["ElementProxy", "PartElementProxy", "ParentedElementProxy"]
)
@pytest.mark.parametrize("how", ["subclass", "instance"])
@pytest.mark.parametrize("dunder", ["__eq__", "__ne__", "__init__"])
def test_a_subclass_cannot_poison_native_forwarding_for_other_instances(
    dunder, how, cls
):
    ours = probe("rusty_pptx", dunder, how, cls)
    assert ours[1:] == probe("pptx", dunder, how, cls)[1:], ours


INT_PROBE = textwrap.dedent(
    """
    import importlib, sys
    lib = importlib.import_module(sys.argv[1])
    limit, exponent, api = int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    sys.set_int_max_str_digits(limit)
    value = 10**exponent
    shapes = importlib.import_module(sys.argv[1] + ".oxml.shapes.autoshape").CT_Shape
    prs = lib.Presentation()
    shape = prs.slides.add_slide(prs.slide_layouts[5]).shapes.add_textbox(1, 2, 3, 4)

    def settle(call):
        try:
            return ("ok", call())
        except BaseException as error:
            return (type(error).__name__, str(error))

    calls = {
        "placeholder": lambda: shapes.new_placeholder_sp(2, "x", value, "horz", "full", 0),
        "autoshape": lambda: shapes.new_autoshape_sp(value, "x", "rect", 1, 2, 3, 4),
        "textbox": lambda: shapes.new_textbox_sp(2, "x", value, 2, 3, 4),
        "left": lambda: setattr(shape, "left", value),
        "width": lambda: setattr(shape, "width", -value),
        "slide_width": lambda: setattr(prs, "slide_width", value),
    }
    outcome = settle(calls[api])
    print(outcome[0] if outcome[0] != "ok" else "ok", outcome[1] if outcome[0] != "ok" else "")
    """
)


def int_probe(package, limit, exponent, api):
    done = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            INT_PROBE,
            package,
            str(limit),
            str(exponent),
            api,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


@pytest.mark.parametrize(
    "api", ["placeholder", "autoshape", "textbox", "left", "width", "slide_width"]
)
@pytest.mark.parametrize("limit", [640, 4300])
@pytest.mark.parametrize("edge", [-1, 0, 1, 40, 12000])
def test_an_int_in_a_message_meets_the_interpreters_limit_as_python_pptx_does(
    api, limit, edge
):
    exponent = limit + edge
    assert int_probe("rusty_pptx", limit, exponent, api) == int_probe(
        "pptx", limit, exponent, api
    )


GENERATORS = {
    "slide.shapes": lambda p, s: iter(s.shapes),
    "prs.slides": lambda p, s: iter(p.slides),
    "layouts": lambda p, s: iter(p.slide_layouts),
    "masters": lambda p, s: iter(p.slide_masters),
    "master.shapes": lambda p, s: iter(p.slide_master.shapes),
    "layout.shapes": lambda p, s: iter(p.slide_layouts[1].shapes),
    "layout.placeholders": lambda p, s: iter(p.slide_layouts[1].placeholders),
    "group.shapes": lambda p, s: iter(s.shapes.add_group_shape().shapes),
    "cloneable placeholders": lambda p, s: p.slide_layouts[
        1
    ].iter_cloneable_placeholders(),
    "member elements": lambda p, s: s.shapes._iter_member_elms(),
    "group shape elements": lambda p, s: s.shapes._spTree.iter_shape_elms(),
    "group placeholder elements": lambda p, s: s.shapes._spTree.iter_ph_elms(),
}


@pytest.mark.parametrize("label", sorted(GENERATORS))
def test_slide_iterators_carry_upstream_names(label):
    import pptx
    import rusty_pptx

    def names(package):
        prs = package.Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        made = GENERATORS[label](prs, slide)
        return made.__name__, made.__qualname__

    assert names(rusty_pptx) == names(pptx)
