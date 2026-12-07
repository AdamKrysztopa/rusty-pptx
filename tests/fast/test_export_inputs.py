"""The three source exporters take the inputs of `fast.parse`, with its errors and limits."""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import threading
import zipfile

import pytest
from rusty_pptx import fast

from tests.fast import support
from tests.fast.test_budgets import MAX_ARCHIVE_BYTES, with_groups, with_point_count

SAMPLE = support.CHARTS


def snapshot(result):
    if isinstance(result, tuple):
        return [(r.index, r.slide_id, r.title, r.text, r.notes) for r in result]
    return result


EXPORTERS = {
    "to_json": fast.to_json,
    "to_markdown": fast.to_markdown,
    "extract_text": lambda src: snapshot(fast.extract_text(src)),
}


@pytest.fixture(params=sorted(EXPORTERS))
def export(request):
    return EXPORTERS[request.param]


def test_every_input_type_gives_the_same_result(export):
    baseline = export(SAMPLE)
    data = SAMPLE.read_bytes()
    sources = {
        "str": str(SAMPLE),
        "bytes": data,
        "bytearray": bytearray(data),
        "memoryview": memoryview(data),
        "memoryview of bytearray": memoryview(bytearray(data)),
        "file": io.BytesIO(data),
    }
    with open(SAMPLE, "rb") as handle:
        sources["open file"] = handle
        got = {name: export(src) for name, src in sources.items()}

    class Like:
        def __fspath__(self):
            return str(SAMPLE)

    got["pathlike"] = export(Like())
    assert [n for n, r in got.items() if r != baseline] == []


def test_a_buffer_changed_after_the_call_does_not_change_the_result(export):
    buffer = bytearray(SAMPLE.read_bytes())
    before = export(buffer)
    buffer[:] = b"\0" * len(buffer)
    assert export(SAMPLE) == before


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
def test_unsupported_input_is_a_type_error(export, src):
    with pytest.raises(TypeError):
        export(src)


def test_os_errors_pass_through_with_their_types(export, tmp_path):
    with pytest.raises(FileNotFoundError):
        export(tmp_path / "missing.pptx")
    with pytest.raises(IsADirectoryError):
        export(tmp_path)
    locked = tmp_path / "locked.pptx"
    locked.write_bytes(SAMPLE.read_bytes())
    locked.chmod(0)
    try:
        if not os.access(locked, os.R_OK):
            with pytest.raises(PermissionError):
                export(locked)
    finally:
        locked.chmod(0o600)


def test_an_embedded_null_in_a_path_is_a_value_error(export):
    with pytest.raises(ValueError):
        export("a\0b.pptx")


def test_not_a_zip_a_truncated_zip_and_a_zip_without_a_presentation_are_parse_errors(
    export, tmp_path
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
            export(blob)
        path = tmp_path / f"{name}.pptx"
        path.write_bytes(blob)
        with pytest.raises(fast.ParseError):
            export(path)


def test_malformed_xml_in_a_part_is_a_parse_error(export):
    blob = support.rewrite(
        SAMPLE, {"ppt/slides/slide1.xml": lambda data: data[: len(data) // 2]}
    )
    with pytest.raises(fast.ParseError):
        export(blob)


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


def test_a_file_like_is_read_in_bounded_chunks_even_when_it_returns_less(export):
    stream = Chunked(SAMPLE.read_bytes(), 1000)
    assert export(stream) == export(SAMPLE)
    assert set(stream.sizes) == {65536}


def test_a_stream_that_ends_inside_the_archive_is_a_parse_error(export):
    data = SAMPLE.read_bytes()
    with pytest.raises(fast.ParseError):
        export(io.BytesIO(data[: len(data) - 100]))


def test_a_stream_that_returns_text_is_a_parse_error(export):
    class Text:
        def read(self, n=-1):
            return "text"

    with pytest.raises(fast.ParseError):
        export(Text())


def test_an_error_inside_read_propagates_unchanged(export):
    class Broken:
        def read(self, n=-1):
            raise RuntimeError("disk on fire")

    with pytest.raises(RuntimeError, match="disk on fire"):
        export(Broken())


def test_a_file_like_whose_read_exports_again_ends_in_recursion_error(export):
    class Again:
        def read(self, n=-1):
            return export(Again())

    with pytest.raises(RecursionError):
        export(Again())


def test_a_group_nesting_over_the_limit_is_a_parse_error(export, generated):
    assert export(with_groups(generated, 64)) is not None
    with pytest.raises(fast.ParseError, match="nested groups"):
        export(with_groups(generated, 65))


@pytest.mark.parametrize("count", ["1000001", "99999999999999999999999"])
def test_a_chart_cache_count_over_the_limit_is_a_parse_error(export, count):
    with pytest.raises(fast.ParseError, match="limit"):
        export(with_point_count(count))


def test_a_file_over_the_size_limit_is_a_parse_error_before_it_is_read(
    export, tmp_path
):
    sparse = tmp_path / "big.pptx"
    with open(sparse, "wb") as f:
        f.truncate(MAX_ARCHIVE_BYTES + 1)
    with pytest.raises(fast.ParseError, match="byte limit"):
        export(sparse)


ENDLESS = """
import sys
from rusty_pptx import fast

class Endless:
    calls = 0

    def read(self, n=-1):
        Endless.calls += 1
        return bytes(65536)

try:
    getattr(fast, sys.argv[1])(Endless())
except fast.ParseError as error:
    assert "byte limit" in str(error), error
else:
    raise SystemExit("no error")
assert Endless.calls <= (512 << 20) // 65536 + 2, Endless.calls
"""


@pytest.mark.parametrize("name", ["to_json", "to_markdown", "extract_text"])
def test_a_stream_over_the_size_limit_is_a_parse_error_while_it_is_read(name):
    done = subprocess.run(
        [sys.executable, "-I", "-c", ENDLESS, name],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]


def test_a_bad_value_is_a_diagnostic_never_an_error_for_the_exporters(export):
    def break_offset(data: bytes) -> bytes:
        return data.replace(b'<a:off x="', b'<a:off x="left', 1)

    blob = support.rewrite(SAMPLE, {"ppt/slides/slide1.xml": break_offset})
    assert export(blob) is not None
    assert [d.code for d in fast.parse(blob).diagnostics].count("bad-length") == 1


def test_the_exporters_take_their_flags_by_keyword_only():
    for call in (
        lambda: fast.to_markdown(SAMPLE, False),
        lambda: fast.extract_text(SAMPLE, True),
    ):
        with pytest.raises(TypeError):
            call()


def test_eight_threads_export_the_same_bytes_to_the_same_result(export):
    data = SAMPLE.read_bytes()
    expected = export(data)
    results, errors = [], []

    def work():
        try:
            for _ in range(5):
                results.append(export(data))
        except Exception as error:  # noqa: BLE001 - a worker reports any failure to the test
            errors.append(error)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(results) == 40 and all(r == expected for r in results)


def test_the_text_records_are_frozen_final_and_constructorless():
    records = fast.extract_text(SAMPLE)
    assert records and all(type(r) is fast.SlideText for r in records)
    with pytest.raises(TypeError):
        fast.SlideText()
    with pytest.raises(TypeError):
        type("Sub", (fast.SlideText,), {})
    for field in ("index", "slide_id", "title", "text", "notes"):
        with pytest.raises(AttributeError):
            setattr(records[0], field, None)
    assert re.fullmatch(
        r"<rusty_pptx\.fast\.SlideText index=\d+ slide_id=\d+>", repr(records[0])
    )
    assert fast.SlideText.__module__ == "rusty_pptx.fast"
    assert fast.SlideText.__name__ == "SlideText"
