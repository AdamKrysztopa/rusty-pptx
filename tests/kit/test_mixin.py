"""kit::mixin: a class with no Rust storage built natively from ledger rows, compared member by member
with the Python class of the same source (python-pptx's `_InheritsDimensions` is the model: a
mixin of properties and functions that three classes with two native-layout bases inherit)."""

from __future__ import annotations

import inspect
import re
import sys

import pytest
from pptx.shapes.placeholder import _InheritsDimensions

from tests.binding_support import native

ORDER = [
    "height",
    "left",
    "shape_type",
    "top",
    "width",
    "_base_placeholder",
    "_effective_value",
    "_inherited_value",
]
VERSIONED = {"__firstlineno__", "__static_attributes__"}
PROPERTIES = ["height", "left", "shape_type", "top", "width", "_base_placeholder"]
READ_ONLY = {"shape_type", "_base_placeholder"}
DOC = _InheritsDimensions.__doc__


class PyInherits:
    __doc__ = DOC

    @property
    def height(self):
        return self._probe["height"]

    @height.setter
    def height(self, value):
        self._probe["height"] = value

    @property
    def left(self):
        return self._probe["left"]

    @left.setter
    def left(self, value):
        self._probe["left"] = value

    @property
    def shape_type(self):
        return "shape"

    @property
    def top(self):
        return self._probe["top"]

    @top.setter
    def top(self, value):
        self._probe["top"] = value

    @property
    def width(self):
        return self._probe["width"]

    @width.setter
    def width(self, value):
        self._probe["width"] = value

    @property
    def _base_placeholder(self):
        raise NotImplementedError("planted")

    def _effective_value(self, attr_name):
        return (self, attr_name)

    def _inherited_value(self, attr_name):
        return (self, "inherited", attr_name)


PyInherits.__module__ = "pptx.shapes.placeholder"
PyInherits.__qualname__ = "_InheritsDimensions"


def mixin():
    return native()._KitInheritsDimensions


def subclass(base):
    class Sub(base):
        def __init__(self):
            self._probe = {"height": 1, "left": 2, "top": 3, "width": 4}

    return Sub()


def outcome(thunk):
    try:
        return ("value", thunk())
    except BaseException as error:  # noqa: BLE001 - the transcript records every kind
        return (type(error).__name__, str(error))


def same(call):
    """The outcome of `call(obj)` on a subclass instance of each class, `self` made comparable."""
    got = outcome(lambda: call(subclass(mixin())))
    want = outcome(lambda: call(subclass(PyInherits)))
    return got, want


def test_the_class_object():
    cls = mixin()
    assert type(cls) is type(PyInherits)
    assert cls.__mro__ == (cls, object)
    assert cls.__module__ == "rusty_pptx.shapes.placeholder"
    assert cls.__qualname__ == PyInherits.__qualname__
    assert cls.__doc__ == PyInherits.__doc__ == DOC
    assert [k for k in vars(cls) if k not in VERSIONED] == [
        k for k in vars(PyInherits) if k not in VERSIONED
    ]
    assert [k for k in vars(cls) if k in ORDER] == ORDER


@pytest.mark.parametrize("name", PROPERTIES)
def test_each_property(name):
    cls = mixin()
    ours, theirs = vars(cls)[name], vars(PyInherits)[name]
    assert type(ours) is type(theirs) is property
    assert (ours.fset is None) == (theirs.fset is None) == (name in READ_ONLY)
    assert ours.fdel is None and theirs.fdel is None
    got, want = (
        outcome(lambda: getattr(subclass(cls), name)),
        outcome(lambda: getattr(subclass(PyInherits), name)),
    )
    assert got == want

    def put(obj):
        setattr(obj, name, 7)
        return obj.__dict__.get("_probe", {}).get(name)

    got, want = same(put)
    if name in READ_ONLY:
        assert got[0] == want[0] == "AttributeError"
    else:
        assert got == want == ("value", 7)

    def delete(obj):
        delattr(obj, name)

    got, want = same(delete)
    assert got[0] == want[0] == "AttributeError"


@pytest.mark.parametrize("name", ["_effective_value", "_inherited_value"])
def test_each_method_is_a_python_function(name):
    ours, theirs = vars(mixin())[name], vars(PyInherits)[name]
    assert inspect.isfunction(ours) and inspect.isfunction(theirs)
    assert ours.__qualname__ == f"_InheritsDimensions.{name}"
    assert theirs.__qualname__.endswith(f".{name}")
    assert ours.__module__ == "rusty_pptx.shapes.placeholder"
    assert str(inspect.signature(ours)) == str(inspect.signature(theirs))
    assert vars(ours) == vars(theirs) == {}


CALLS = {
    "no arguments": lambda f: f(),
    "self as a keyword": lambda f: f(self=object(), attr_name="x"),
    "one too many": lambda f: f(object(), "x", "y"),
    "an unknown keyword": lambda f: f(object(), attr_name="x", bogus=1),
    "attr_name twice": lambda f: f(object(), "x", attr_name="y"),
    "attr_name missing": lambda f: f(object()),
}


@pytest.mark.parametrize("call", sorted(CALLS))
@pytest.mark.parametrize("name", ["_effective_value", "_inherited_value"])
def test_argument_errors_are_cpythons(call, name):
    ours, theirs = vars(mixin())[name], vars(PyInherits)[name]
    got = outcome(lambda: CALLS[call](ours))
    want = outcome(lambda: CALLS[call](theirs))
    assert got[0] == want[0]
    if want[0] == "TypeError":
        assert (
            got[1] == want[1].replace("PyInherits.", "_InheritsDimensions.")
            or got[1] == want[1]
        )


def test_a_method_runs_the_native_body_through_self():
    obj = subclass(mixin())
    assert obj._effective_value("a") == (obj, "a")
    assert obj._inherited_value("a") == (obj, "inherited", "a")
    assert obj.height == 1


def test_sources_are_listed():
    sources = native()._kit_sources()
    ours = [s for s in sources if "_effective_value" in s or "_inherited_value" in s]
    assert len(ours) >= 2
    for source in ours:
        assert re.fullmatch(r"def \w+\(.*\):\n    return _target\(.*\)\n", source), (
            source
        )


def upstream_freeform():
    from pptx.shapes.freeform import FreeformBuilder

    return FreeformBuilder


def parameters(function):
    return [
        (p.name, p.kind, p.default)
        for p in inspect.signature(function).parameters.values()
    ]


def test_init_and_classmethod_rows():
    ours, theirs = native()._KitFreeform, upstream_freeform()
    assert ours.__qualname__ == theirs.__qualname__ == "FreeformBuilder"
    for name in ("__init__", "new"):
        mine, upstream = vars(ours)[name], vars(theirs)[name]
        assert type(mine) is type(upstream)
        if name == "new":
            mine, upstream = mine.__func__, upstream.__func__
        assert inspect.isfunction(mine)
        assert mine.__qualname__ == upstream.__qualname__
        assert parameters(mine) == parameters(upstream)
        assert vars(mine) == {}


@pytest.mark.parametrize(
    "call",
    ["no arguments", "too many", "an unknown keyword", "self as a keyword", "twice"],
)
def test_init_argument_errors_are_cpythons(call):
    ours, theirs = native()._KitFreeform, upstream_freeform()
    calls = {
        "no arguments": lambda c: c(),
        "too many": lambda c: c(1, 2, 3, 4, 5, 6),
        "an unknown keyword": lambda c: c(1, 2, 3, 4, 5, bogus=1),
        "self as a keyword": lambda c: c.__init__(self=object(), shapes=1),
        "twice": lambda c: c(1, 2, 3, 4, 5, shapes=1),
    }
    got = outcome(lambda: calls[call](ours))
    want = outcome(lambda: calls[call](theirs))
    assert got == want


def test_a_freeform_is_a_sequence_over_its_dict():
    import collections.abc

    cls = native()._KitFreeform
    assert collections.abc.Sequence in cls.__mro__
    built = cls.new("shapes", 1, 2, 3.0, 4.0)
    assert type(built) is cls and built._x_scale == 3.0
    built._items.extend([10, 20, 30])
    assert len(built) == 3 and built[1] == 20 and 30 in built
    assert list(reversed(built)) == [30, 20, 10] and built.index(20) == 1
    assert list(built) == [10, 20, 30]
    assert isinstance(built, collections.abc.Sequence)


def test_a_class_with_two_native_bases():
    n = native()
    inherits, base = n._KitInheritsDimensions, n.BaseShape

    class Python(inherits, base):
        pass

    own = n._KitTwoBases
    assert own.__mro__[:3] == (own, inherits, base)
    assert Python.__mro__[1:3] == (inherits, base)
    assert inspect.getattr_static(own, "left") is vars(inherits)["left"]
    assert inspect.getattr_static(Python, "left") is vars(inherits)["left"]
    assert own.__module__ == "rusty_pptx.shapes.placeholder"
    for cls in (own, Python):
        instance = cls(None, None)
        instance._probe = {"left": 5}
        assert instance.left == 5
        assert isinstance(instance, inherits) and isinstance(instance, base)
    instance = own(None, None)
    assert instance.is_placeholder is True and instance.shape_type == "own"
    assert instance._replace_placeholder_with("x") == (instance, "x")
    assert own.__dict__["shape_type"] is not inherits.__dict__["shape_type"]


CYCLE = r"""
import gc, weakref
from rusty_pptx import _native
a = _native._KitTwoBases(None, None)
a.me = a
ref = weakref.ref(a)
del a
gc.collect()
print("collected" if ref() is None else "leaked")
"""


def test_an_instance_of_a_class_with_two_native_bases_in_a_cycle_is_collected():
    import os
    import subprocess

    done = subprocess.run(
        [sys.executable, "-I", "-c", CYCLE],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (done.returncode, done.stdout.strip()) == (0, "collected"), done.stderr


def test_registering_a_class_before_its_mixin_base_fails_naming_the_base():
    with pytest.raises(RuntimeError, match="_KitLateBase"):
        native()._kit_register_out_of_order()
    assert not hasattr(native(), "_KitNeedsLate")


def test_freeform_generic_bases_match_upstream():
    import typing

    ours, theirs = native()._KitFreeform, upstream_freeform()

    class Statement(typing.Sequence[int]):
        pass

    assert [b.__name__ for b in ours.__bases__] == [
        b.__name__ for b in theirs.__bases__
    ]
    assert ours.__bases__ == Statement.__bases__
    assert [c.__name__ for c in ours.__mro__] == [c.__name__ for c in theirs.__mro__]
    assert len(ours.__orig_bases__) == len(theirs.__orig_bases__) == 1
    assert typing.get_origin(ours.__orig_bases__[0]) is typing.get_origin(
        theirs.__orig_bases__[0]
    )
    assert ours.__orig_bases__ == Statement.__orig_bases__
    assert typing.Generic in ours.__mro__


def test_plain_functions_can_be_installed_on_a_kit_class():
    cls = native()._KitHolder
    getitem, iterate = vars(cls)["__getitem__"], vars(cls)["__iter__"]
    for function, name in ((getitem, "__getitem__"), (iterate, "__iter__")):
        assert inspect.isfunction(function)
        assert function.__qualname__ == f"SlidePlaceholders.{name}"
        assert function.__module__ == "rusty_pptx.shapes.shapetree"
    from pptx.shapes.shapetree import SlidePlaceholders

    assert str(inspect.signature(getitem)) == str(
        inspect.signature(SlidePlaceholders.__getitem__)
    )
    assert str(inspect.signature(iterate)) == str(
        inspect.signature(SlidePlaceholders.__iter__)
    )
    holder = cls(None, "x")
    assert holder[3] == ("item", 3)
    assert cls.__getitem__(self=holder, idx=4) == ("item", 4)
    assert list(holder) == ["a", "b"]
    got = outcome(lambda: getitem())
    want = outcome(lambda: SlidePlaceholders.__getitem__())
    assert got[0] == want[0] == "TypeError"
    assert holder.held()[4] == "x"
    assert "_KitHolder" in {name for _, name, _ in native()._kit_classes()}
    assert "SlidePlaceholders.__getitem__" in native()._kit_functions()


def test_a_private_classmethod_row_without_cls_takes_cls_first():
    cls = native()._KitCoreNew
    raw = vars(cls)["_new"]
    assert type(raw) is classmethod
    from pptx.parts.coreprops import CorePropertiesPart

    theirs = vars(CorePropertiesPart)["_new"]
    assert str(inspect.signature(cls._new)) == str(
        inspect.signature(CorePropertiesPart._new)
    )
    assert [p for p in inspect.signature(raw.__func__).parameters] == [
        p for p in inspect.signature(theirs.__func__).parameters
    ]
    assert cls._new("pkg") == (cls, "pkg")
    assert (
        outcome(lambda: cls._new())[0] == outcome(lambda: CorePropertiesPart._new())[0]
    )
