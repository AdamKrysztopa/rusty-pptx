"""kit::text: an int becomes text only through CPython, so the interpreter's max-str-digits limit is
always enforced and raises CPython's own ValueError, and no method of an int subclass runs.

The oracle is CPython: `int.__repr__(n)` on the exact value under the same limit."""

from __future__ import annotations

import sys

import pytest

from tests.binding_support import native

BIG = 10**5000


def outcome(call):
    try:
        return ("value", call())
    except BaseException as error:  # noqa: BLE001 - the transcript records every kind
        return ("raised", type(error).__name__, str(error))


@pytest.fixture
def digits_limit():
    old = sys.get_int_max_str_digits()
    yield sys.set_int_max_str_digits
    sys.set_int_max_str_digits(old)


@pytest.mark.parametrize("limit", [0, 640, 4300])
@pytest.mark.parametrize(
    "value",
    [0, -7, 10**38, -(10**39), 10**700, -(10**5000), BIG],
    ids=[
        "zero",
        "minus seven",
        "39 digits",
        "minus 40 digits",
        "701 digits",
        "minus 5001",
        "5001",
    ],
)
def test_int_text_is_what_cpython_makes_of_the_int(digits_limit, limit, value):
    digits_limit(limit)
    assert outcome(lambda: native()._kit_int_text(value)) == outcome(
        lambda: int.__repr__(value)
    )


@pytest.mark.parametrize("limit", [0, 640, 4300])
@pytest.mark.parametrize(
    "digits", ["0", "7", "9" * 38, "1" + "0" * 700, "1" + "0" * 5000]
)
def test_a_core_int_of_any_size_meets_the_limit(digits_limit, limit, digits):
    digits_limit(limit)
    assert outcome(lambda: native()._kit_core_int_text(digits)) == outcome(
        lambda: int.__repr__(int(digits))
    )


def test_a_subclass_is_read_as_the_int_it_holds():
    class Evil(int):
        def __repr__(self):
            raise RuntimeError("repr ran")

        __str__ = __repr__
        __index__ = __repr__

    value = Evil(12345)
    assert native()._kit_int_text(value) == "12345"
    assert native()._kit_int_text(True) == int.__repr__(True) == "1"


def test_something_that_is_not_an_int_is_a_type_error():
    for value in ("1", 1.0, None, b"1"):
        with pytest.raises(TypeError, match="an int is required"):
            native()._kit_int_text(value)
