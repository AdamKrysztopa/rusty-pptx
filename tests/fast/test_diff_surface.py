"""What `fast.diff` accepts and refuses, and what its results are."""

from __future__ import annotations

import io

import pytest
from rusty_pptx import Presentation, fast

from tests.fast import support
from tests.fast.fields import DIFF_FIELDS
from tests.fast.tree import to_tree


def pair() -> tuple[bytes, bytes]:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide.shapes.add_textbox(0, 0, 100, 100)
    box.text_frame.text = "hello world"
    first = io.BytesIO()
    prs.save(first)
    box.text_frame.text = "hello brave world"
    box.left = 5
    second = io.BytesIO()
    prs.save(second)
    return first.getvalue(), second.getvalue()


A, B = pair()


def summary(diff):
    return to_tree(diff)


EXPECTED = summary(fast.diff(A, B))


def test_the_pair_has_a_change_to_find():
    ((_, change),) = fast.diff(A, B).shape_changes
    assert [f[0] for f in change.fields] == ["left"]
    assert len(change.text_changes[0].spans) == 1


def test_every_input_type_on_either_side_gives_the_same_result(tmp_path):
    path_a, path_b = tmp_path / "a.pptx", tmp_path / "b.pptx"
    path_a.write_bytes(A)
    path_b.write_bytes(B)

    def forms(data, path):
        return {
            "str": str(path),
            "path": path,
            "bytes": data,
            "bytearray": bytearray(data),
            "memoryview": memoryview(data),
            "file": io.BytesIO(data),
        }

    for kind_a, kind_b in [
        (x, y)
        for x in forms(A, path_a)
        for y in forms(B, path_b)
        if x == y or "str" in (x, y) or "file" in (x, y)
    ]:
        got = fast.diff(forms(A, path_a)[kind_a], forms(B, path_b)[kind_b])
        assert summary(got) == EXPECTED, (kind_a, kind_b)


def test_a_stream_is_read_from_its_current_position():
    padded = io.BytesIO(b"junk" + A)
    padded.seek(4)
    assert summary(fast.diff(padded, B)) == EXPECTED


class Recorder:
    def __init__(self, data):
        self.inner = io.BytesIO(data)
        self.reads = 0

    def read(self, n=-1):
        self.reads += 1
        return self.inner.read(n)


@pytest.mark.parametrize("by", ["slides", "", "ID", b"slide_id", None, 1, ["index"]])
def test_an_invalid_by_is_refused_before_either_input_is_read(by):
    first, second = Recorder(A), Recorder(B)
    with pytest.raises((ValueError, TypeError)) as caught:
        fast.diff(first, second, by=by)
    expected = TypeError if not isinstance(by, str) else ValueError
    assert caught.type is expected
    assert (first.reads, second.reads) == (0, 0)


def test_by_is_keyword_only():
    with pytest.raises(TypeError):
        fast.diff(A, B, "index")


def test_the_streams_are_read_in_operand_order():
    order = []

    class Marked(Recorder):
        def __init__(self, name, data):
            super().__init__(data)
            self.name = name

        def read(self, n=-1):
            order.append(self.name)
            return super().read(n)

    fast.diff(Marked("a", A), Marked("b", B))
    assert order[0] == "a" and "b" in order
    assert order.index("b") > max(i for i, n in enumerate(order) if n == "a")


@pytest.mark.parametrize("side", ["a", "b"])
def test_an_invalid_source_on_either_side_raises_its_own_error(side, tmp_path):
    cases = [
        (None, TypeError),
        (b"not a deck", fast.ParseError),
        (str(tmp_path / "missing.pptx"), FileNotFoundError),
        (str(tmp_path), IsADirectoryError),
    ]
    for bad, error in cases:
        args = (bad, B) if side == "a" else (A, bad)
        with pytest.raises(error):
            fast.diff(*args)


def test_both_inputs_are_read_non_strictly(tmp_path):
    path = tmp_path / "bad.pptx"
    path.write_bytes(A)
    broken = tmp_path / "broken.pptx"
    broken.write_bytes(
        support.rewrite(
            path,
            {"ppt/slides/slide1.xml": support.replace_once(b'id="2"', b'id="zz"')},
        )
    )
    with pytest.raises(fast.ParseError):
        fast.parse(broken, strict=True)
    assert fast.parse(broken).diagnostics
    for args in ((broken, B), (A, broken), (broken, broken)):
        fast.diff(*args)


def test_a_deck_against_itself_has_no_changes():
    for path in (support.CHARTS, support.DECK300):
        if not path.exists():
            continue
        diff = fast.diff(path, path)
        assert (
            diff.added_slides,
            diff.removed_slides,
            diff.moved_slides,
            diff.shape_changes,
        ) == ((), (), (), ())


def test_results_are_final_frozen_and_constructorless():
    diff = fast.diff(A, B)
    for name in DIFF_FIELDS:
        cls = getattr(fast, name)
        assert (cls.__name__, cls.__qualname__, cls.__module__) == (
            name,
            name,
            "rusty_pptx.fast",
        )
        with pytest.raises(TypeError):
            cls()
        with pytest.raises(TypeError):
            type("Sub", (cls,), {})
    ((key, change),) = diff.shape_changes
    span = change.text_changes[0].spans[0]
    for target, field in (
        (diff, "added_slides"),
        (change, "kind"),
        (change.text_changes[0], "coarse"),
        (span, "before_start"),
    ):
        with pytest.raises(AttributeError):
            setattr(target, field, None)
    assert isinstance(key, tuple) and isinstance(change.fields, tuple)
    assert isinstance(diff.shape_changes, tuple)


def test_every_repr_is_one_line_and_does_not_recurse():
    diff = fast.diff(A, B)
    ((_, change),) = diff.shape_changes
    objects = [diff, change, change.text_changes[0], change.text_changes[0].spans[0]]
    for obj in objects:
        text = repr(obj)
        assert "\n" not in text and text.startswith("<rusty_pptx.fast.")
    assert "TextSpan" not in repr(change)


def test_the_installed_wheel_exposes_the_surface():
    assert fast.diff.__module__ == "rusty_pptx.fast"
    assert set(DIFF_FIELDS) <= set(fast.__all__) and "diff" in fast.__all__
