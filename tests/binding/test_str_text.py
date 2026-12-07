"""`str_text` borrows the interpreter's UTF-8 form where the stable ABI has it (CPython 3.10 and
later on Unix) and copies elsewhere; both paths answer alike."""

from __future__ import annotations

import os
import sys

import pytest

from tests.binding_support import native

BORROWS = os.name == "posix" and sys.version_info >= (3, 10)


def paths(text: str):
    return native()._str_text_for_test(text)


def test_the_symbol_is_found_exactly_where_the_stable_abi_has_it():
    borrows, _, _ = paths("x")
    assert borrows is BORROWS


@pytest.mark.parametrize(
    "text", ["", "abc", "żółć", "\U0001f600", "a\x00b", "x" * 5000]
)
def test_both_paths_answer_the_text(text):
    _, borrowed, copied = paths(text)
    assert borrowed == copied == text


def test_a_lone_surrogate_is_the_same_error_on_both_paths():
    _, borrowed, copied = paths("a\ud800b")
    assert type(borrowed) is type(copied) is UnicodeEncodeError
    assert borrowed.args == copied.args
    assert str(borrowed) == str(copied)
