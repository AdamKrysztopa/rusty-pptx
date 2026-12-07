"""What `fast.parse` accepts, refuses and survives."""

from __future__ import annotations

import errno
import gc
import io
import os
import subprocess
import sys
import threading
import zipfile

import pytest
from rusty_pptx import fast

from tests.fast import support
from tests.fast.fields import FIELDS

SAMPLE = support.CHARTS


def tree(deck):
    return support.normal(support.candidate_tree(deck))


@pytest.fixture(scope="module")
def baseline():
    return tree(fast.parse(SAMPLE))


def test_every_input_type_gives_the_same_tree(baseline, tmp_path):
    data = SAMPLE.read_bytes()
    sources = {
        "str": str(SAMPLE),
        "path": SAMPLE,
        "bytes": data,
        "bytearray": bytearray(data),
        "memoryview": memoryview(data),
        "memoryview of bytearray": memoryview(bytearray(data)),
        "file": io.BytesIO(data),
    }
    with open(SAMPLE, "rb") as handle:
        sources["open file"] = handle
        got = {name: tree(fast.parse(src)) for name, src in sources.items()}
    assert all(t == baseline for t in got.values()), [
        n for n, t in got.items() if t != baseline
    ]


def test_pathlike_object_is_accepted(baseline):
    class Like:
        def __fspath__(self):
            return str(SAMPLE)

    assert tree(fast.parse(Like())) == baseline


def test_a_buffer_changed_after_the_call_does_not_change_the_deck():
    buffer = bytearray(SAMPLE.read_bytes())
    deck = fast.parse(buffer)
    before = tree(deck)
    buffer[:] = b"\0" * len(buffer)
    assert tree(deck) == before


@pytest.mark.parametrize(
    "src",
    [
        3,
        None,
        1.5,
        ["a"],
        memoryview(b"abcdef")[::2],
        memoryview(bytearray(b"abcd")).cast("H"),
    ],
    ids=["int", "none", "float", "list", "strided view", "itemsize 2"],
)
def test_unsupported_input_is_a_type_error(src):
    with pytest.raises(TypeError):
        fast.parse(src)


def test_os_errors_pass_through_with_their_types(tmp_path):
    with pytest.raises(FileNotFoundError):
        fast.parse(tmp_path / "missing.pptx")
    with pytest.raises(IsADirectoryError):
        fast.parse(tmp_path)
    locked = tmp_path / "locked.pptx"
    locked.write_bytes(SAMPLE.read_bytes())
    locked.chmod(0)
    try:
        readable = os.access(locked, os.R_OK)
        if not readable:
            with pytest.raises(PermissionError):
                fast.parse(locked)
    finally:
        locked.chmod(0o600)


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 error codes")
def test_windows_errors_carry_winerror_the_python_type_and_the_filename(tmp_path):
    missing = tmp_path / "no" / "such" / "deck.pptx"
    with pytest.raises(FileNotFoundError) as info:
        fast.parse(missing)
    assert info.value.winerror == 3
    assert info.value.errno == errno.ENOENT
    assert info.value.filename == str(missing)

    denied = tmp_path / "denied.pptx"
    denied.write_bytes(SAMPLE.read_bytes())
    subprocess.run(
        ["icacls", str(denied), "/deny", "*S-1-1-0:(R)"],
        check=True,
        capture_output=True,
    )
    try:
        with pytest.raises(PermissionError) as info:
            fast.parse(denied)
        assert info.value.winerror == 5
        assert info.value.errno == errno.EACCES
        assert info.value.filename == str(denied)
    finally:
        subprocess.run(
            ["icacls", str(denied), "/reset"], check=False, capture_output=True
        )


def test_an_embedded_null_in_a_path_is_a_value_error():
    with pytest.raises(ValueError):
        fast.parse("a\0b.pptx")


def test_not_a_zip_a_truncated_zip_and_a_zip_without_a_presentation_are_parse_errors(
    tmp_path,
):
    data = SAMPLE.read_bytes()
    plain = io.BytesIO()
    with zipfile.ZipFile(plain, "w") as z:
        z.writestr("hello.txt", "hi")
    for name, blob in (
        ("empty", b""),
        ("text", b"not a zip at all"),
        ("truncated", data[: len(data) // 2]),
        ("no presentation", plain.getvalue()),
    ):
        with pytest.raises(fast.ParseError):
            fast.parse(blob)
        path = tmp_path / f"{name}.pptx"
        path.write_bytes(blob)
        with pytest.raises(fast.ParseError):
            fast.parse(path)


def test_malformed_xml_in_a_part_is_a_parse_error():
    blob = support.rewrite(
        SAMPLE, {"ppt/slides/slide1.xml": lambda data: data[: len(data) // 2]}
    )
    with pytest.raises(fast.ParseError):
        fast.parse(blob)


class Chunked:
    def __init__(self, data, step):
        self.data, self.step, self.at = data, step, 0
        self.sizes = []

    def read(self, n=-1):
        self.sizes.append(n)
        chunk = self.data[
            self.at : self.at + min(self.step, n if n >= 0 else self.step)
        ]
        self.at += len(chunk)
        return chunk


def test_a_file_like_is_read_in_bounded_chunks_even_when_it_returns_less(baseline):
    stream = Chunked(SAMPLE.read_bytes(), 1000)
    assert tree(fast.parse(stream)) == baseline
    assert set(stream.sizes) == {65536}


def test_a_stream_that_ends_inside_the_archive_is_a_parse_error():
    data = SAMPLE.read_bytes()
    with pytest.raises(fast.ParseError):
        fast.parse(io.BytesIO(data[: len(data) - 100]))


def test_a_stream_that_returns_text_is_a_parse_error():
    class Text:
        def read(self, n=-1):
            return "text"

    with pytest.raises(fast.ParseError):
        fast.parse(Text())


def test_an_error_inside_read_propagates_unchanged():
    class Broken:
        def read(self, n=-1):
            raise RuntimeError("disk on fire")

    with pytest.raises(RuntimeError, match="disk on fire"):
        fast.parse(Broken())


def broken_number(data: bytes) -> bytes:
    assert b'<a:off x="' in data
    return data.replace(b'<a:off x="', b'<a:off x="left', 1)


def deck_with_bad_offset():
    return support.rewrite(
        support.REPO / "tests" / "fast" / "fixtures" / "charts.pptx",
        {"ppt/slides/slide1.xml": broken_number},
    )


def test_a_bad_value_is_none_and_a_diagnostic_unless_strict():
    blob = deck_with_bad_offset()
    deck = fast.parse(blob)
    assert [d.code for d in deck.diagnostics].count("bad-length") == 1
    bad = next(d for d in deck.diagnostics if d.code == "bad-length")
    assert bad.slide_index == 0 and bad.partname == "/ppt/slides/slide1.xml"
    assert deck.slides[0].shapes[0].path == (0,)
    assert bad.path == (0,)
    assert deck.slides[0].shapes[0].left is None
    with pytest.raises(fast.ParseError, match="bad-length"):
        fast.parse(blob, strict=True)


def test_parse_takes_strict_only_by_keyword():
    with pytest.raises(TypeError):
        fast.parse(SAMPLE, True)


def test_eight_threads_parse_the_same_bytes_to_the_same_tree(baseline):
    data = SAMPLE.read_bytes()
    results, errors = [], []

    def work():
        try:
            for _ in range(5):
                results.append(tree(fast.parse(data)))
        except Exception as error:  # noqa: BLE001 - a worker reports any failure to the test
            errors.append(error)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(results) == 40 and all(r == baseline for r in results)


def fast_objects():
    return [o for o in gc.get_objects() if type(o).__module__ == "rusty_pptx.fast"]


def reachable_from(root):
    seen, stack = {id(root)}, [root]
    while stack:
        for child in gc.get_referents(stack.pop()):
            if id(child) in seen:
                continue
            if type(child).__module__ == "rusty_pptx.fast" or isinstance(child, tuple):
                seen.add(id(child))
                stack.append(child)
    return sum(1 for o in fast_objects() if id(o) in seen)


def test_retaining_one_shape_frees_the_rest_of_the_deck():
    gc.collect()
    before = len(fast_objects())
    deck = fast.parse(support.REPO / "tests" / "fast" / "fixtures" / "charts.pptx")
    assert len(fast_objects()) > before + 50
    keep = deck.slides[0].shapes[0]
    kept = reachable_from(keep)
    del deck
    gc.collect()
    assert len(fast_objects()) == before + kept
    del keep
    gc.collect()
    assert len(fast_objects()) == before


def test_a_deck_with_a_cycle_free_graph_needs_no_collector():
    gc.disable()
    try:
        before = len(fast_objects())
        deck = fast.parse(SAMPLE)
        del deck
        assert len(fast_objects()) == before
    finally:
        gc.enable()


def test_every_class_instance_in_a_parsed_deck_has_only_schema_fields():
    deck = fast.parse(SAMPLE)
    seen = {}
    stack = [deck]
    while stack:
        node = stack.pop()
        name = type(node).__name__
        if name in FIELDS and id(node) not in seen:
            seen[id(node)] = name
            for field in FIELDS[name]:
                value = getattr(node, field)
                stack.extend(value if isinstance(value, tuple) else [value])
        elif isinstance(node, tuple):
            stack.extend(node)
    assert set(seen.values()) <= set(FIELDS)


def test_a_slide_shares_the_relationship_tuple_of_its_part():
    deck = fast.parse(SAMPLE)
    parts = {p.partname: p for p in deck.parts}
    for slide in deck.slides:
        assert slide.relationships is parts[slide.partname].relationships
        assert slide.relationships


def test_a_file_like_whose_read_parses_again_ends_in_recursion_error():
    class Again:
        def read(self, n=-1):
            return fast.parse(Again())

    with pytest.raises(RecursionError):
        fast.parse(Again())
