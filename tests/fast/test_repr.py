"""`repr` of every FAST object is one line, whatever the file puts in the names."""

from __future__ import annotations

from rusty_pptx import fast

from tests.fast.fields import FIELDS


def objects(value):
    if isinstance(value, tuple):
        for item in value:
            yield from objects(item)
    elif type(value).__name__ in FIELDS:
        yield value
        for field in FIELDS[type(value).__name__]:
            yield from objects(getattr(value, field))


def test_every_repr_is_one_line(generated):
    deck = fast.parse(generated)
    seen = set()
    for obj in objects(deck):
        seen.add(type(obj).__name__)
        text = repr(obj)
        assert "\n" not in text and "\r" not in text, text
    assert seen == set(FIELDS)


def test_a_series_name_with_a_line_break_is_escaped(generated):
    names = [
        repr(s)
        for s in objects(fast.parse(generated))
        if type(s).__name__ == "Series" and "\n" in s.name
    ]
    assert len(names) == 1
    assert "Line 1\\nLine 2" in names[0]
