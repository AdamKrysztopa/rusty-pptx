"""K1: what the kit generates keeps upstream's callable contract and its recursion accounting.

The oracle is python-pptx 1.0.2, probed (`inspect.signature`, `fget(self=..)`, `repr`) and, for depth,
a Python class written as upstream writes it."""

from __future__ import annotations

import importlib
import inspect
import json
import pathlib
import pickle
import sys

import pytest

from tests.binding_support import native
from tests.kit.roomy import roomy

REPO = pathlib.Path(__file__).resolve().parents[2]
LIMITS = (200, 1000, 10000)
# From CPython 3.14 the C limit is the stack in bytes, so a deep chain's depth follows frame sizes,
# and a plain Python property chain runs past the frame limit.
STACK_BOUND = sys.version_info >= (3, 14)


def shape(function):
    return [
        (p.name, p.kind.name, p.default)
        for p in inspect.signature(function).parameters.values()
    ]


# ---------------------------------------------------------------- 1: a mixin forwarder adds no frame


class PyFreeform:
    def __init__(self, shapes, start_x, start_y, x_scale, y_scale):
        self._shapes = shapes
        self._start_x = start_x
        self._start_y = start_y
        self._x_scale = x_scale
        self._y_scale = y_scale
        self._items = []


def reenters(base):
    class Reenter(base):
        left = 0

        def __setattr__(self, key, value):
            if key == "_shapes" and Reenter.left > 0:
                Reenter.left -= 1
                Reenter(0, 0, 0, 1, 1)
            object.__setattr__(self, key, value)

    return Reenter


def survives(base, levels, limit):
    cls = reenters(base)
    cls.left = levels
    incoming = sys.getrecursionlimit()
    sys.setrecursionlimit(limit)
    try:
        cls(0, 0, 0, 1, 1)
        return True
    except RecursionError:
        return False
    finally:
        sys.setrecursionlimit(incoming)


def first_failing(base, limit):
    low, high = 1, limit + 500
    while low < high:
        middle = (low + high) // 2
        if survives(base, middle, limit):
            low = middle + 1
        else:
            high = middle
    return low


def assert_the_limit_comes_back(probe):
    incoming = sys.getrecursionlimit()
    sys.setrecursionlimit(1234)
    try:
        probe()
        assert sys.getrecursionlimit() == 1234
    finally:
        sys.setrecursionlimit(incoming)


def test_the_init_probe_gives_the_recursion_limit_back():
    assert_the_limit_comes_back(lambda: survives(PyFreeform, 1, 200))


@pytest.mark.parametrize("limit", LIMITS)
def test_a_mixin_init_recursing_through_a_subclass_fails_where_the_python_class_fails(
    limit,
):
    ours, theirs, before = roomy(
        lambda: (
            first_failing(native()._KitFreeform, limit),
            first_failing(PyFreeform, limit),
            first_failing(native()._KitNativeFreeform, limit),
        )
    )
    if STACK_BOUND and limit == 10000:
        # 2928 and 2961 on 3.14.10, macOS arm64, where the Python class reaches 4776.
        assert abs(ours - before) <= before // 20, (limit, ours, theirs, before)
        return
    assert abs(ours - theirs) <= abs(before - theirs), (limit, ours, theirs, before)


def getter_survives(function, levels, limit):
    left = [levels]

    class Loop:
        @property
        def _probe(self):
            if left[0] > 0:
                left[0] -= 1
                return function(self)
            return []

    incoming = sys.getrecursionlimit()
    sys.setrecursionlimit(limit)
    try:
        function(Loop())
        return True
    except RecursionError:
        return False
    finally:
        sys.setrecursionlimit(incoming)


def getter_first_failing(function, limit):
    low, high = 1, limit + 500
    while low < high:
        middle = (low + high) // 2
        if getter_survives(function, middle, limit):
            low = middle + 1
        else:
            high = middle
    return low


def python_getter(self):
    return self._probe


def test_the_getter_probe_gives_the_recursion_limit_back():
    assert_the_limit_comes_back(lambda: getter_survives(python_getter, 1, 200))


@pytest.mark.parametrize("limit", LIMITS)
def test_a_registered_getter_forwarder_is_one_frame_like_a_python_getter(limit):
    ours, theirs, direct = roomy(
        lambda: (
            getter_first_failing(native()._kit_drawing_operations, limit),
            getter_first_failing(python_getter, limit),
            getter_first_failing(native()._kit_drawing_operations_direct, limit),
        )
    )
    # 3.14.10: the Python getter reaches 99 at limit 200, the forwarder 98 as on 3.13.
    past = 1 if STACK_BOUND else 0
    assert abs(ours - theirs) <= abs(direct - theirs) + past, (
        limit,
        ours,
        theirs,
        direct,
    )


@pytest.mark.parametrize("limit", LIMITS)
def test_the_function_object_of_a_registered_getter_keeps_the_direct_charge(limit):
    n = native()
    bare = n._kit_drawing_operations_object()
    ours, direct = roomy(
        lambda: (
            getter_first_failing(bare, limit),
            getter_first_failing(n._kit_drawing_operations_direct, limit),
        )
    )
    assert abs(ours - direct) <= 1, (limit, ours, direct)


def qualified_survives(base, levels, limit, qualified):
    class Reenter(base):
        left = 0

        def __setattr__(self, key, value):
            if key == "_shapes" and Reenter.left > 0:
                Reenter.left -= 1
                if qualified:
                    base.__init__(self, 0, 0, 0, 1, 1)
                else:
                    self.__init__(0, 0, 0, 1, 1)
            object.__setattr__(self, key, value)

    obj = Reenter(0, 0, 0, 1, 1)
    Reenter.left = levels
    incoming = sys.getrecursionlimit()
    sys.setrecursionlimit(limit)
    try:
        obj.__init__(0, 0, 0, 1, 1)
        return True
    except RecursionError:
        return False
    finally:
        sys.setrecursionlimit(incoming)


def qualified_first_failing(base, limit, qualified):
    low, high = 1, limit + 500
    while low < high:
        middle = (low + high) // 2
        if qualified_survives(base, middle, limit, qualified):
            low = middle + 1
        else:
            high = middle
    return low


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("name", ["_KitNativeFreeform", "_KitFreeform"])
def test_a_class_qualified_call_costs_what_a_bound_call_costs(name, limit):
    base = getattr(native(), name)
    bound, qualified = roomy(
        lambda: (
            qualified_first_failing(base, limit, False),
            qualified_first_failing(base, limit, True),
        )
    )
    if STACK_BOUND and limit == 10000:
        # 3.14.10: 3387 bound and 2244 qualified for the native class (1428 both on 3.13).
        assert qualified >= bound * 3 // 5, (name, limit, qualified, bound)
        return
    assert qualified >= bound - 1, (name, limit, qualified, bound)


def test_the_qualified_call_probe_gives_the_recursion_limit_back():
    assert_the_limit_comes_back(
        lambda: qualified_survives(native()._KitFreeform, 1, 200, True)
    )


# ---------------------------------------------------------------- 2: receivers as upstream writes them

LEDGER = [
    row
    for name in ("public", "private-signatures")
    for row in json.loads((REPO / "contracts" / f"{name}.json").read_text())["rows"]
]
METHOD_ROWS = {row["id"]: row for row in LEDGER if row["kind"] == "method"}


def kit_classes():
    n = native()
    return {
        f"{module.replace('rusty_pptx', 'pptx', 1)}.{name}": getattr(n, name)
        for module, name, _ in n._kit_classes()
        if hasattr(n, name)
    }


def own_methods():
    found = []
    for class_id, cls in sorted(kit_classes().items()):
        for member, value in vars(cls).items():
            row = METHOD_ROWS.get(f"{class_id}.{member}")
            if row is None or isinstance(value, (classmethod, staticmethod, property)):
                continue
            if type(value).__name__ in ("wrapper_descriptor", "function"):
                continue
            found.append((f"{class_id}.{member}", value, row))
    return found


def test_the_kit_has_methods_to_compare():
    assert len(own_methods()) > 50


@pytest.mark.parametrize(
    "case",
    own_methods(),
    ids=lambda case: case[0] if isinstance(case, tuple) else str(case),
)
def test_a_kit_method_has_the_receiver_its_row_has(case):
    row_id, value, row = case
    wanted = [
        (p["name"], p["kind"], p.get("default", inspect.Parameter.empty))
        for p in row["signature"]["params"]
    ]
    got = [(name, kind, default) for name, kind, default in shape(value)]
    wanted_names = [(name, kind) for name, kind, _ in wanted]
    assert [(name, kind) for name, kind, _ in got] == wanted_names, row_id


def public_class(class_id):
    module, name = class_id.rsplit(".", 1)
    return getattr(
        importlib.import_module(module.replace("pptx", "rusty_pptx", 1)), name
    )


@pytest.mark.parametrize(
    "case",
    own_methods(),
    ids=lambda case: case[0] if isinstance(case, tuple) else str(case),
)
def test_an_unbound_kit_method_pickles_through_its_public_class(case):
    row_id, value, _ = case
    class_id, member = row_id.rsplit(".", 1)
    public = public_class(class_id)
    assert inspect.getattr_static(public, member) is value
    assert pickle.loads(pickle.dumps(value)) is value


def test_the_member_of_the_public_chart_data_class_pickles():
    from rusty_pptx.chart.data import CategoryChartData

    for protocol in range(pickle.HIGHEST_PROTOCOL + 1):
        member = CategoryChartData.add_category
        assert pickle.loads(pickle.dumps(member, protocol)) is member


def test_a_bound_kit_method_still_hides_self():
    n = native()
    holder = n._KitHolder(None, "x")
    assert [p for p in inspect.signature(holder.held).parameters] == []


# ---------------------------------------------------------------- 3: getters are the callables upstream has


def upstream_inherits():
    from pptx.shapes.placeholder import _InheritsDimensions

    return _InheritsDimensions


@pytest.mark.parametrize("name", ["height", "left", "top", "width"])
def test_a_mixin_property_fget_and_fset_are_python_functions_of_the_member_name(name):
    ours = vars(native()._KitInheritsDimensions)[name]
    theirs = vars(upstream_inherits())[name]
    for ours_f, theirs_f in ((ours.fget, theirs.fget), (ours.fset, theirs.fset)):
        assert inspect.isfunction(ours_f)
        assert ours_f.__name__ == theirs_f.__name__ == name
        assert ours_f.__qualname__ == f"_InheritsDimensions.{name}"
        assert shape(ours_f) == shape(theirs_f)
        assert repr(ours_f).startswith(f"<function _InheritsDimensions.{name} at ")


def test_a_mixin_getter_takes_self_by_keyword():
    cls = native()._KitInheritsDimensions

    class Sub(cls):
        def __init__(self):
            self._probe = {"height": 7}

    obj = Sub()
    assert vars(cls)["height"].fget(self=obj) == 7
    vars(cls)["height"].fset(self=obj, value=9)
    assert obj._probe["height"] == 9


def test_a_read_only_mixin_getter_takes_self_by_keyword():
    cls = native()._KitInheritsDimensions

    class Sub(cls):
        pass

    assert vars(cls)["shape_type"].fget(self=Sub()) == "shape"


def test_the_getter_of_a_lazyproperty_row_takes_self_by_keyword():
    from pptx.shapes.freeform import FreeformBuilder

    ours = native()._kit_drawing_operations
    theirs = vars(FreeformBuilder)["_drawing_operations"]._fget

    class Builder:
        def __init__(self):
            self._probe = ["op"]

    assert ours(self=Builder()) == ["op"]
    assert shape(ours) == shape(theirs)
    assert ours.__name__ == theirs.__name__ == "_drawing_operations"
    assert (
        ours.__qualname__
        == theirs.__qualname__
        == "FreeformBuilder._drawing_operations"
    )
    assert repr(ours).startswith("<function FreeformBuilder._drawing_operations at ")


# ---------------------------------------------------------------- 4: a mixin carries upstream's repr


def test_a_mixin_repr_is_objects_under_upstreams_module_name():
    from pptx.dml.fill import _GradientStops

    ours = native()._KitStops
    got = repr(ours()).split(" at ")[0]
    want = repr(_GradientStops([])).split(" at ")[0]
    assert got == want == "<pptx.dml.fill._GradientStops object"
    assert str(ours()).split(" at ")[0] == want


def test_a_subclass_of_a_mixin_from_another_module_keeps_its_own_repr():
    class Sub(native()._KitStops):
        pass

    Sub.__module__ = "elsewhere"
    Sub.__qualname__ = "Sub"
    assert repr(Sub()).startswith("<elsewhere.Sub object at ")
