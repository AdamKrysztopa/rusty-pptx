"""Regressions found by the T33b runs.

Expected texts come from lxml 6.1.3 on python-pptx 1.0.2's side, probed with the oracle.
"""

from __future__ import annotations

import pytest
from rusty_pptx.oxml import parse_xml


class WithIndex:
    def __index__(self):
        return 7

    def __repr__(self):
        return "REPR"

    def __str__(self):
        return "STR"


class Subclass(int):
    def __repr__(self):
        return "SUBREPR"

    def __str__(self):
        return "SUBSTR"


@pytest.mark.parametrize(
    ("index", "message"),
    [
        (10, "index out of range: 10"),
        (-10, "index out of range: -10"),
        (True, "index out of range: True"),
        (WithIndex(), "index out of range: STR"),
        (Subclass(9), "index out of range: SUBSTR"),
    ],
    ids=["int", "negative", "bool", "__index__", "int subclass"],
)
def test_deleting_a_missing_child_names_the_index_as_given(index, message):
    element = parse_xml("<a><b/></a>")
    with pytest.raises(IndexError) as caught:
        del element[index]
    assert str(caught.value) == message
    assert len(element) == 1


class Formatted:
    def __index__(self):
        return 7

    def __str__(self):
        return "from str"

    def __format__(self, spec):
        return "from format"


class FormatFails:
    def __index__(self):
        return 7

    def __format__(self, spec):
        raise RuntimeError("format failed")


class Reflected(str):
    def __radd__(self, other):
        return "hijacked"


class FormatsToSubclass:
    def __index__(self):
        return 7

    def __format__(self, spec):
        return Reflected("evil text")


class FormatsToInt:
    def __index__(self):
        return 7

    def __format__(self, spec):
        return 5


@pytest.mark.parametrize(
    ("index", "error", "message"),
    [
        (Formatted(), IndexError, "index out of range: from format"),
        (FormatFails(), RuntimeError, "format failed"),
        (FormatsToSubclass(), IndexError, "index out of range: evil text"),
        (FormatsToInt(), TypeError, "__format__ must return a str, not int"),
    ],
    ids=["__format__", "format raises", "reflected operator", "format returns an int"],
)
def test_the_index_is_formatted_as_an_f_string_formats_it(index, error, message):
    element = parse_xml("<a><b/></a>")
    with pytest.raises(error) as caught:
        del element[index]
    assert str(caught.value) == message
    assert type(caught.value.args[0]) is str


def test_index_format_callback_can_read_the_element():
    """The callback runs after the write scope; a child timeout catches a held lock."""
    import sys

    from tests import child_watch

    code = """
from rusty_pptx.oxml import parse_xml
element = parse_xml("<a><b/></a>")
class Index:
    def __index__(self):
        return 7
    def __format__(self, spec):
        return f"children={len(element)}"
try:
    del element[Index()]
except IndexError as error:
    assert str(error) == "index out of range: children=1"
else:
    raise AssertionError("missing IndexError")
"""
    verdict = child_watch.run([sys.executable, "-c", code], 10)
    assert verdict.kind == "ok", f"{verdict.kind}: {verdict.stderr}"
