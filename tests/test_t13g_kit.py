"""T13g: connectors and freeform shapes on the binding kit.

Characterization tests run the same call on python-pptx 1.0.2 and on rusty_pptx and are green before
and after the migration; structural tests check the kit form and are red before it.
"""

from __future__ import annotations

import copy
import importlib
import inspect
import pathlib
import re
import sys
import typing

import pptx
import pytest
import rusty_pptx

from tests.test_t19_regressions import RECURSION, run_recursion

LIBS = (pptx, rusty_pptx)
REPO = pathlib.Path(__file__).resolve().parent.parent
FREEFORM_CLASSES = (
    "FreeformBuilder",
    "_BaseDrawingOperation",
    "_Close",
    "_LineSegment",
    "_MoveTo",
)
SKIPPED_NAMES = {
    "__module__",
    "__doc__",
    "__dict__",
    "__weakref__",
    "__firstlineno__",
    "__static_attributes__",
    "__abstractmethods__",
    "_abc_impl",
    "__parameters__",
    "__orig_bases__",
    "__annotations__",
    "__qualname__",
}


def module_of(lib, name):
    return importlib.import_module(f"{lib.__name__}.shapes.{name}")


def shapes_of(lib):
    prs = lib.Presentation()
    return prs.slides.add_slide(prs.slide_layouts[6]).shapes


def builder_of(lib):
    shapes = shapes_of(lib)
    builder = shapes.build_freeform(10, 20, scale=2.0)
    builder.add_line_segments([(100, 200), (300, 400)], close=False)
    return shapes, builder


def comparable(value):
    if value is None or isinstance(value, (bool, int, float, str, bytes)):
        return type(value).__name__, value
    if isinstance(value, (list, tuple)):
        return type(value).__name__, [comparable(v) for v in value]
    if isinstance(value, dict):
        return type(value).__name__, {k: comparable(v) for k, v in value.items()}
    return (type(value).__name__,)


def outcome(call, names=True):
    try:
        value = call()
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__, str(exc)
    return "ok", comparable(value) if names else ""


def kind_of(value):
    if isinstance(value, property):
        return "property-rw" if value.fset else "property-ro"
    if isinstance(value, classmethod):
        return "classmethod"
    if isinstance(value, staticmethod):
        return "staticmethod"
    if inspect.isfunction(value) or type(value).__name__ in (
        "_NativeMethod",
        "method_descriptor",
        "builtin_function_or_method",
    ):
        return "function"
    return type(value).__name__


def class_of(lib, name):
    if name == "Connector":
        return module_of(lib, "connector").Connector
    return getattr(module_of(lib, "freeform"), name)


@pytest.mark.parametrize("name", [*FREEFORM_CLASSES, "Connector"])
def test_surface_of_each_class_matches_upstream(name):
    ours, theirs = class_of(rusty_pptx, name), class_of(pptx, name)
    upstream = {
        k: kind_of(v) for k, v in vars(theirs).items() if k not in SKIPPED_NAMES
    }
    ours_kinds = {
        k: kind_of(v) for k, v in vars(ours).items() if k not in SKIPPED_NAMES
    }
    missing = {k: v for k, v in upstream.items() if ours_kinds.get(k) != v}
    assert not missing
    if name != "Connector":
        assert [c.__name__ for c in ours.__mro__] == [
            c.__name__ for c in theirs.__mro__
        ]
        assert [c.__name__ for c in ours.__bases__] == [
            c.__name__ for c in theirs.__bases__
        ]
        assert repr(getattr(ours, "__orig_bases__", None)) == repr(
            getattr(theirs, "__orig_bases__", None)
        )


def transcript(lib):
    shapes, builder = builder_of(lib)
    freeform = module_of(lib, "freeform")
    units = importlib.import_module(f"{lib.__name__}.util")
    line = freeform._LineSegment
    sub = type("S", (freeform.FreeformBuilder,), {})
    return {
        "len": outcome(lambda: len(builder)),
        "iter": outcome(lambda: iter(builder)),
        "getitem": outcome(lambda: builder[0]),
        "identity": outcome(lambda: builder[0] is builder[0]),
        "range": outcome(lambda: builder[5]),
        "slice": outcome(lambda: builder[0:1]),
        "index": outcome(lambda: builder.index(builder[1])),
        "reversed": outcome(lambda: list(reversed(builder))),
        "contains": outcome(lambda: builder[0] in builder),
        "chain_add": outcome(lambda: builder.add_line_segments([(1, 2)]) is builder),
        "chain_move": outcome(lambda: builder.move_to(5, 6) is builder),
        "convert": outcome(builder.convert_to_shape),
        "convert_origin": outcome(
            lambda: builder.convert_to_shape(origin_x=units.Emu(5))
        ),
        "bare_builder": outcome(freeform.FreeformBuilder),
        "subclass_new": outcome(lambda: sub.new(shapes, 1, 2, 1.0, 1.0)),
        "close_args": outcome(lambda: freeform._Close(1)),
        "close_new_args": outcome(lambda: freeform._Close.new(1)),
        "close_vars": outcome(lambda: vars(freeform._Close.new())),
        "line_bare": outcome(line),
        "line_new": outcome(
            lambda: (line.new(builder, 1.4, 2.6).x, line.new(builder, 1.4, 2.6).y)
        ),
        "line_new_keywords": outcome(
            lambda: line.new(freeform_builder=builder, x=1, y=2).x
        ),
        "operation_vars": outcome(lambda: sorted(vars(builder[1]))),
        "builder_vars": outcome(lambda: sorted(vars(builder))),
        "base_apply": outcome(
            lambda: freeform._BaseDrawingOperation(builder, 1, 2).apply_operation_to(
                None
            )
        ),
    }


def test_freeform_transcript_matches_upstream():
    assert transcript(rusty_pptx) == transcript(pptx)


@pytest.mark.parametrize(
    "call",
    ["__len__", "__getitem__", "__iter__", "_add_close", "add_line_segments"],
)
def test_self_is_a_keyword_everywhere(call):
    def run(lib):
        _, builder = builder_of(lib)
        cls = module_of(lib, "freeform").FreeformBuilder
        member = getattr(cls, call)
        extra = {
            "__getitem__": {"idx": 0},
            "add_line_segments": {"vertices": [(1, 2)]},
        }.get(call, {})
        return outcome(lambda: member(self=builder, **extra))

    assert run(rusty_pptx) == run(pptx)


@pytest.mark.parametrize("name", FREEFORM_CLASSES)
def test_member_signatures_match_upstream(name):
    def texts(lib):
        cls = class_of(lib, name)
        return {
            k: str(inspect.signature(getattr(cls, k)))
            for k, v in vars(cls).items()
            if k not in SKIPPED_NAMES and kind_of(v) == "function"
        }

    assert texts(rusty_pptx) == texts(pptx)


def test_self_is_a_keyword_of_the_operations():
    def run(lib):
        shapes, builder = builder_of(lib)
        freeform = module_of(lib, "freeform")
        slide_sp = shapes._spTree.add_freeform_sp(0, 0, 10, 10)
        path = slide_sp.add_path(10, 10)
        return [
            outcome(
                lambda: freeform._Close.apply_operation_to(
                    self=freeform._Close(), path=path
                ),
                names=False,
            ),
            outcome(
                lambda: freeform._LineSegment.apply_operation_to(
                    self=builder[0], path=path
                ),
                names=False,
            ),
            outcome(
                lambda: freeform._MoveTo.apply_operation_to(self=builder[0], path=path),
                names=False,
            ),
        ]

    assert run(rusty_pptx) == run(pptx)


def test_convert_to_shape_default_is_an_emu():
    for lib in LIBS:
        freeform = module_of(lib, "freeform")
        signature = inspect.signature(freeform.FreeformBuilder.convert_to_shape)
        defaults = [p.default for p in list(signature.parameters.values())[1:]]
        emu = importlib.import_module(f"{lib.__name__}.util").Emu
        assert [type(d) for d in defaults] == [emu, emu]
        assert defaults == [0, 0]
    ours = inspect.signature(
        module_of(rusty_pptx, "freeform").FreeformBuilder.convert_to_shape
    )
    theirs = inspect.signature(
        module_of(pptx, "freeform").FreeformBuilder.convert_to_shape
    )
    assert str(ours) == str(theirs)


def test_copy_outcomes_match_upstream():
    def run(lib):
        _, builder = builder_of(lib)
        freeform = module_of(lib, "freeform")
        return [
            outcome(lambda: copy.copy(builder)),
            outcome(lambda: sorted(vars(copy.copy(builder)))),
            outcome(lambda: copy.copy(freeform._Close())),
            outcome(lambda: copy.copy(builder[0])),
        ]

    assert run(rusty_pptx) == run(pptx)


def test_copy_of_a_connector_matches_upstream():
    def run(lib):
        connector = module_of(lib, "connector").Connector("e", "p")
        return outcome(lambda: copy.copy(connector))

    assert run(rusty_pptx) == run(pptx)


def test_connector_instance_dict_is_upstreams():
    def names(lib):
        shapes = shapes_of(lib)
        straight = importlib.import_module(
            f"{lib.__name__}.enum.shapes"
        ).MSO_CONNECTOR.STRAIGHT
        return sorted(vars(shapes.add_connector(straight, 1, 2, 3, 4)))

    assert names(rusty_pptx) == names(pptx) == ["_element", "_parent"]


@pytest.mark.parametrize("limit", [200, 500, 2000, 20000, 50000, 100000])
def test_reentry_never_crashes(limit):
    assert RECURSION
    assert run_recursion(rusty_pptx, limit) == (0, ["RecursionError"] * 4)


def test_freeform_builder_drawing_operations_cycle_is_collected():
    code = (
        "import gc, weakref\n"
        "import rusty_pptx\n"
        "prs = rusty_pptx.Presentation()\n"
        "shapes = prs.slides.add_slide(prs.slide_layouts[6]).shapes\n"
        "b = shapes.build_freeform(0, 0)\n"
        "b._drawing_operations.append(b)\n"
        "ref = weakref.ref(b)\n"
        "del b, shapes, prs\n"
        "gc.collect()\n"
        "print('collected' if ref() is None else 'leaked')\n"
    )
    import subprocess
    import sys

    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (done.returncode, done.stdout.strip()) == (0, "collected"), done.stderr


@pytest.mark.parametrize("name", ["connector", "freeform"])
def test_declaration_modules_hold_no_hand_mechanism(name):
    text = (REPO / "python" / "rusty_pptx" / "shapes" / f"{name}.py").read_text("utf-8")
    for banned in (
        r"_NativeMethod",
        r"\binspect\b",
        r"(?<!lazy)property\(",
        r"\bsetattr\(",
        r"\bdelattr\(",
    ):
        assert not re.search(banned, text), banned


def test_freeform_members_are_plain_functions():
    for lib in LIBS:
        freeform = module_of(lib, "freeform")
        assert inspect.isfunction(vars(freeform.FreeformBuilder)["add_line_segments"])
        assert inspect.isfunction(vars(freeform._Close)["new"].__func__)


def test_drawing_operations_are_not_native_classes():
    freeform = module_of(rusty_pptx, "freeform")
    for name in ("_BaseDrawingOperation", "_Close", "_LineSegment", "_MoveTo"):
        cls = getattr(freeform, name)
        assert cls.__module__ == "rusty_pptx.shapes.freeform"
        assert "__new__" not in vars(cls)


def test_retired_native_names_are_gone():
    native = rusty_pptx._native
    prefixes = (
        "_freeform_builder_",
        "_drawing_operation_",
        "_close_",
        "_line_segment_",
        "_move_to_",
    )
    left = [
        n
        for n in dir(native)
        if n.startswith(prefixes) and n != "_freeform_builder_drawing_operations"
    ]
    assert left == []
    connector = module_of(rusty_pptx, "connector").Connector
    assert not [n for n in vars(connector) if n.startswith("_set_")]


def test_connector_setters_are_the_properties_fset():
    connector = module_of(rusty_pptx, "connector").Connector
    for name in ("begin_x", "begin_y", "end_x", "end_y"):
        prop = vars(connector)[name]
        assert isinstance(prop, property)
        assert prop.fget is not None
        assert prop.fset is not None
    for name in ("ln", "shape_type"):
        prop = vars(connector)[name]
        assert isinstance(prop, property)
        assert prop.fset is None


def test_generic_bases_of_the_builder_are_upstreams():
    ours = module_of(rusty_pptx, "freeform").FreeformBuilder
    theirs = module_of(pptx, "freeform").FreeformBuilder
    assert typing.Generic in ours.__mro__
    assert repr(ours.__orig_bases__) == repr(theirs.__orig_bases__)


def property_getters(lib, name):
    cls = class_of(lib, name)
    return {
        k: v.fget
        for k, v in vars(cls).items()
        if isinstance(v, property) and k not in SKIPPED_NAMES
    }


def instance_for(lib, name):
    _, builder = builder_of(lib)
    freeform = module_of(lib, "freeform")
    return {
        "FreeformBuilder": builder,
        "_BaseDrawingOperation": freeform._BaseDrawingOperation(builder, 1, 2),
        "_Close": freeform._Close(),
        "_LineSegment": builder[1],
        "_MoveTo": builder[0],
    }[name]


def callable_identity(fn):
    return (
        str(inspect.signature(fn)),
        fn.__name__,
        fn.__qualname__,
        re.sub(r" at 0x[0-9a-f]+", "", repr(fn)),
    )


@pytest.mark.parametrize("name", FREEFORM_CLASSES)
def test_property_getters_keep_the_callable_contract(name):
    def run(lib):
        getters = property_getters(lib, name)
        instance = instance_for(lib, name)
        return {
            k: (callable_identity(g), outcome(lambda g=g: g(self=instance)))
            for k, g in getters.items()
        }

    ours, theirs = run(rusty_pptx), run(pptx)
    assert ours == theirs
    assert bool(ours) == (name in ("FreeformBuilder", "_BaseDrawingOperation"))


def test_getter_fget_takes_self_by_keyword():
    op = module_of(rusty_pptx, "freeform")._BaseDrawingOperation(None, 1, 2)
    getter = vars(module_of(rusty_pptx, "freeform")._BaseDrawingOperation)["x"].fget
    assert getter(self=op) == 1
    assert getter.__name__ == "x"
    assert "__kit_mixin" not in repr(getter)


def test_lazyproperty_fget_takes_self_by_keyword():
    def run(lib):
        _, builder = builder_of(lib)
        freeform = module_of(lib, "freeform")
        fget = freeform.FreeformBuilder._drawing_operations._fget
        return (
            callable_identity(fget),
            outcome(lambda: fget(self=builder)),
            outcome(lambda: sorted(vars(builder))),
        )

    assert run(rusty_pptx) == run(pptx)


def test_transcript_compares_values_not_types():
    ours, theirs = transcript(rusty_pptx), transcript(pptx)
    assert ours["identity"] == ("ok", ("bool", True))
    assert ours["chain_add"] == ("ok", ("bool", True))
    assert ours["chain_move"] == ("ok", ("bool", True))
    assert ours["line_new"] == theirs["line_new"]
    assert ours["line_new"][1][0] == "tuple"
    assert ours["operation_vars"][1][1]
    assert ours["len"] == theirs["len"] == ("ok", ("int", 2))


NATIVE_BEFORE = {200: 66, 1000: 332, 10000: 833}


@pytest.mark.skipif(
    sys.version_info[:2] != (3, 13),
    reason="the pre-migration native numbers were measured on CPython 3.13, and python-pptx's own "
    "recursion at limit 10000 overflows the C stack on 3.9; 3.9 accounting is T13l's",
)
@pytest.mark.parametrize("limit", sorted(NATIVE_BEFORE))
def test_method_cycle_depth_never_moves_away_from_upstream(limit):
    from bench.k1_depth import line_segments

    ours = line_segments("rusty_pptx")(limit)
    theirs = line_segments("pptx")(limit)
    assert NATIVE_BEFORE[limit] <= ours <= theirs


@pytest.mark.parametrize("lib", ["pptx", "rusty_pptx"])
def test_depth_measurement_leaves_the_recursion_limit_alone(lib):
    import sys

    from bench.k1_depth import first_failing, line_segments

    incoming = sys.getrecursionlimit()
    sys.setrecursionlimit(1234)
    try:
        line_segments(lib)(200)
        assert sys.getrecursionlimit() == 1234

        def explodes(levels):
            raise AssertionError("measurement failed")

        with pytest.raises(AssertionError):
            first_failing(explodes, 200)
        assert sys.getrecursionlimit() == 1234
    finally:
        sys.setrecursionlimit(incoming)
