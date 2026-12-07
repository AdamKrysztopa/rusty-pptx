"""kit::recursion: a native function that stands for a Python frame and that user Python can enter
again takes a unit of the interpreter's C counter and a place in the virtual depth, so a cycle
through it raises `RecursionError` where the same cycle written in Python does.

The oracle is the pure Python class with the same structure."""

from __future__ import annotations

import operator
import sys

import pytest

from tests.binding_support import native

EXACT = sys.version_info[:2] == (3, 13)
KINDS = ["get", "set", "call", "len", "eq", "iter"]


class Terminal:
    """The end of a chain: every operation is a builtin, so it enters no Python frame."""

    value = 1
    call = staticmethod(int)
    __len__ = staticmethod(int)
    __eq__ = staticmethod(bool)
    __hash__ = None
    __next__ = staticmethod(int)

    def __iter__(self):
        return self


class PyNode:
    def __init__(self, target):
        self.target = target

    @property
    def value(self):
        return self.target.value

    @value.setter
    def value(self, v):
        self.target.value = v

    def call(self):
        return self.target.call()

    def __len__(self):
        return len(self.target)

    def __eq__(self, other):
        return self.target == other

    __hash__ = None

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.target)


OPS = {
    "get": lambda head: head.value,
    "set": lambda head: setattr(head, "value", 1),
    "call": lambda head: head.call(),
    "len": lambda head: len(head),
    "eq": lambda head: head == 1,
    "iter": lambda head: next(head),
}


def assert_same_depth(oracle, got, room):
    """The depth is exact on CPython 3.13, the interpreter the units were measured on. Elsewhere
    Python counts a lap differently (3.9-3.11 share one counter between frames and C calls,
    3.14 inlines property frames and raises later than the limit), so the native chain only has to
    raise within a few levels of the limit."""
    if EXACT:
        assert got == oracle
    else:
        assert abs(got - room) <= 30 and (oracle is None or got <= oracle + 10)


def frames():
    count, frame = 0, sys._getframe()
    while frame is not None:
        count, frame = count + 1, frame.f_back
    return count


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


def outcome(op, head):
    try:
        op(head)
    except RecursionError:
        return "RecursionError"
    return "ok"


def first_failure(make, op, room):
    for n in range(max(room - 30, 1), room + 30):
        if outcome(op, chain(make, n)) == "RecursionError":
            return n
    return None


def max_depth():
    def probe(k):
        try:
            return probe(k + 1)
        except RecursionError:
            return k

    return probe(0)


@pytest.mark.parametrize("room", [200, 1000])
@pytest.mark.parametrize("kind", KINDS)
def test_a_native_cycle_raises_where_the_python_cycle_raises(limit, kind, room):
    limit(frames() + room)
    op = OPS[kind]
    oracle = first_failure(PyNode, op, room)
    got = first_failure(native()._KitReenter, op, room)
    assert got is not None
    assert_same_depth(oracle, got, room)


def depth(x):
    d = 0
    for c in x:
        if isinstance(c, list):
            d = max(d, depth(c))
    return d + 1


def py_walk_under(x):
    return depth(x)


class PyWalk:
    def __init__(self, x):
        self.x = x

    def call(self):
        return py_walk_under(self.x)


class NativeWalk:
    def __init__(self, x):
        self.x = x

    def call(self):
        return native()._kit_walk_under(self.x)


def nested(n):
    node = []
    for _ in range(n - 1):
        node = [node]
    return node


def walk_first_failure(terminal, k, room):
    for n in range(max(room - k - 30, 1), room + 30):
        head = terminal(nested(n))
        for _ in range(k):
            head = head_of(head)
        if outcome(lambda h: h.call(), head) == "RecursionError":
            return n
    return None


def head_of(node):
    return (PyNode if isinstance(node, (PyNode, PyWalk)) else native()._KitReenter)(
        node
    )


@pytest.mark.parametrize("k", [0, 20, 100])
def test_a_walk_under_a_reentry_counts_both(limit, k):
    limit(frames() + 400)
    oracle = walk_first_failure(PyWalk, k, 400)
    got = walk_first_failure(NativeWalk, k, 400)
    assert got is not None
    assert_same_depth(oracle, got, 400 - k)


def test_units_are_returned(limit):
    limit(frames() + 300)
    before = max_depth()
    head = chain(native()._KitReenter, 5000)
    assert outcome(OPS["get"], head) == "RecursionError"
    assert max_depth() == before


def boundary_of_a_walk():
    for n in range(1, 400):
        try:
            native()._kit_depth(nested(n))
        except RecursionError:
            return n
    return None


def test_with_extra_restores_after_a_panic(limit):
    limit(frames() + 200)
    before = boundary_of_a_walk()
    assert before is not None
    with pytest.raises(BaseException, match="planted"):
        native()._kit_panic_in_extra(37)
    assert boundary_of_a_walk() == before


class PyLink:
    def __init__(self, parent):
        self._parent = parent

    @property
    def top(self):
        parent = self._parent
        return self if parent is None else parent.top


class NativeLink:
    def __init__(self, parent):
        self._parent = parent


def links(make, n):
    node = make(None)
    for _ in range(n):
        node = make(node)
    return node


def link_first_failure(top, make, room):
    for n in range(max(room - 30, 1), room + 30):
        head = links(make, n)
        try:
            top(head)
        except RecursionError:
            return n
    return None


@pytest.mark.parametrize("room", [200, 1000])
def test_hop_and_reach_charge_a_chain(limit, room):
    limit(frames() + room)
    oracle = link_first_failure(operator.attrgetter("top"), PyLink, room)
    got = link_first_failure(native()._kit_chain, NativeLink, room)
    assert got is not None
    assert_same_depth(oracle, got, room)


def test_a_cyclic_chain_raises(limit):
    limit(frames() + 300)
    node = NativeLink(None)
    node._parent = node
    with pytest.raises(RecursionError):
        native()._kit_chain(node)
