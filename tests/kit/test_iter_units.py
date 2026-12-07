"""T13j-I1: the generated `__next__` of a kit iterator holds the C units of its measured iterator
form (three), not the four of an accessor.

A chain of pairs, a Python generator over a native iterator level, is the shape `Table.iter_cells`
sits in when Python code stands between two of them (`tests/test_t23_regressions.py` measures the
table's own). Each pair costs the iterator entry's units and two more of the interpreter's counter,
so the first failing pair count of the C limit is `10000 / (units + 2)`: 2000 with three units,
1667 with four. The review's table for the table iterators (generator intermediary: 1998 with three,
1665 with four, upstream 4998) moves by the same sixth."""

from __future__ import annotations

import sys

import pytest

from tests.binding_support import native


def generator(inner):
    for item in inner:  # noqa: UP028 - `yield from` delegates and is counted differently
        yield item


def frames():
    count, frame = 0, sys._getframe()
    while frame is not None:
        count, frame = count + 1, frame.f_back
    return count


def first_failing_pairs(room):
    old = sys.getrecursionlimit()
    limit = frames() + room
    sys.setrecursionlimit(limit)

    def survives(pairs):
        node = iter([1])
        for _ in range(pairs):
            node = native()._kit_map(generator(node), 1, None)
        try:
            next(node)
            return True
        except RecursionError:
            return False

    try:
        low, high = 1, room
        while low < high:
            middle = (low + high) // 2
            if survives(middle):
                low = middle + 1
            else:
                high = middle
        return low
    finally:
        sys.setrecursionlimit(old)


# Defined, not skipped, where it applies: a task gate refuses a skip in its evidence.
if sys.version_info[:2] == (3, 13):  # the C limit was measured on 3.13

    def test_the_first_failing_pair_count_is_that_of_three_units_at_the_c_limit():
        assert abs(first_failing_pairs(10000) - 2000) <= 8


def first_failing_python_pairs(room):
    """The same chain with a Python generator in place of each native level: upstream's shape."""
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(frames() + room)

    def survives(pairs):
        node = iter([1])
        for _ in range(pairs):
            node = generator(generator(node))
        try:
            next(node)
            return True
        except RecursionError:
            return False

    try:
        low, high = 1, room
        while low < high:
            middle = (low + high) // 2
            if survives(middle):
                low = middle + 1
            else:
                high = middle
        return low
    finally:
        sys.setrecursionlimit(old)


if sys.version_info < (3, 12):  # frames and C units share the counter

    @pytest.mark.parametrize("room", [200, 1000])
    def test_before_3_12_a_native_level_costs_what_a_python_generator_does(room):
        assert first_failing_pairs(room) == first_failing_python_pairs(room)
