"""kit::recursion: a native walk charges Python's recursion accounting one unit per level of the
recursion it replaces, so it answers or raises `RecursionError` where the Python recursion does,
and returns each unit when its level is popped.

The oracle is the recursive Python function the explicit-stack walk replaces."""

from __future__ import annotations

import sys

import pytest

from tests.binding_support import native


def depth(x):
    d = 0
    for c in x:
        if isinstance(c, list):
            d = max(d, depth(c))
    return d + 1


def chain(n):
    node = []
    for _ in range(n - 1):
        node = [node]
    return node


def run_oracle(x):
    return depth(x)


def run_native(x):
    return native()._kit_depth(x)


def answer(call, x):
    try:
        return ("value", call(x))
    except RecursionError:
        return ("RecursionError",)


@pytest.fixture
def limit():
    old = sys.getrecursionlimit()
    yield sys.setrecursionlimit
    sys.setrecursionlimit(old)


def frames():
    count, frame = 0, sys._getframe()
    while frame is not None:
        count, frame = count + 1, frame.f_back
    return count


@pytest.mark.parametrize("room", [150, 400, 1500])
def test_the_walk_raises_where_the_python_recursion_raises(limit, room):
    limit(frames() + room)
    boundary = None
    for n in range(room - 12, room + 12):
        x = chain(n)
        ref, got = answer(run_oracle, x), answer(run_native, x)
        assert got == ref, (n, ref, got)
        if ref == ("RecursionError",) and boundary is None:
            boundary = n
    assert boundary is not None, "the sweep never reached the limit"


def test_a_chain_far_deeper_than_the_limit_raises_without_a_crash(limit):
    limit(frames() + 200)
    assert answer(run_native, chain(100_000)) == ("RecursionError",)


def test_units_are_returned_when_a_level_is_popped(limit):
    limit(frames() + 300)
    before = max_depth()
    run_native(chain(250))
    answer(run_native, chain(100_000))
    assert max_depth() == before


def max_depth():
    def probe(k):
        try:
            return probe(k + 1)
        except RecursionError:
            return k

    return probe(0)


@pytest.mark.parametrize("outer, inner", [(101, 2), (34, 3), (6000, 2), (20_000, 1)])
def test_a_wide_structure_answers_at_the_default_limit(outer, inner):
    wide = [[[] for _ in range(inner)] for _ in range(outer)]
    assert run_native(wide) == run_oracle(wide) == 3
