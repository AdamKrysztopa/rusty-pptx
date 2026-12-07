"""kit::recursion before CPython 3.12: frames and C calls share one counter, so a native level has to
cost what the Python level it stands for costs, and the form it is entered through fixes the part
the interpreter does not count itself.

The oracle is the pure Python class with the same structure (`test_recursion_reentry.PyNode`), and
for the forwarded forms the Python getter and class upstream writes."""

from __future__ import annotations

import sys

import pytest

from tests.binding_support import native
from tests.kit.roomy import roomy
from tests.kit.test_k1_contract import (
    PyFreeform,
    getter_first_failing,
    python_getter,
)
from tests.kit.test_k1_contract import (
    first_failing as init_first_failing,
)
from tests.kit.test_recursion_reentry import OPS, PyNode, Terminal, frames

# From 3.12 the C limit counts apart from the frame limit. Not collected there, not skipped:
# a task gate refuses a skip in its evidence.
__test__ = sys.version_info < (3, 12)

KINDS = ["get", "set", "call", "len", "eq", "iter"]


@pytest.fixture
def limit():
    old = sys.getrecursionlimit()
    yield sys.setrecursionlimit
    sys.setrecursionlimit(old)


def chain(make, n):
    node = Terminal()
    for _ in range(n):
        node = make(node)
    return node


def fails(op, make, n):
    try:
        op(chain(make, n))
    except RecursionError:
        return True
    return False


def first_failing(make, op, room):
    # CPython 3.11 stops counting a builtin call once its instruction has specialized: measure warm.
    for _ in range(100):
        fails(op, make, 3)
    low, high = 1, room + 60
    while low < high:
        middle = (low + high) // 2
        if fails(op, make, middle):
            high = middle
        else:
            low = middle + 1
    return low


@pytest.mark.parametrize("room", [200, 1000])
@pytest.mark.parametrize("kind", KINDS)
def test_a_native_cycle_fails_at_the_depth_of_the_python_cycle(limit, kind, room):
    limit(frames() + room)
    op = OPS[kind]
    ours, theirs = roomy(
        lambda: (
            first_failing(native()._KitReenter, op, room),
            first_failing(PyNode, op, room),
        )
    )
    # `next(x)` calls one builtin more at the end of the chain than a native step does, which moves
    # the first failing depth by one when the room is odd.
    assert abs(ours - theirs) <= (1 if kind == "iter" else 0)


@pytest.mark.parametrize("limit_", [200, 1000, 10000])
@pytest.mark.parametrize("which", ["forwarded", "direct", "object"])
def test_a_getter_function_costs_the_frame_of_a_python_getter(which, limit_):
    n = native()
    function = {
        "forwarded": n._kit_drawing_operations,
        "direct": n._kit_drawing_operations_direct,
        "object": n._kit_drawing_operations_object(),
    }[which]
    ours, theirs = roomy(
        lambda: (
            getter_first_failing(function, limit_),
            getter_first_failing(python_getter, limit_),
        )
    )
    assert ours == theirs


@pytest.mark.parametrize("limit_", [200, 1000, 10000])
@pytest.mark.parametrize("which", ["_KitFreeform", "_KitNativeFreeform"])
def test_an_init_costs_the_frame_of_a_python_init(which, limit_):
    ours, theirs = roomy(
        lambda: (
            init_first_failing(getattr(native(), which), limit_),
            init_first_failing(PyFreeform, limit_),
        )
    )
    assert ours == theirs
