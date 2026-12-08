"""`fast.read_part` returns one package member's bytes, as `zipfile` reads them."""

from __future__ import annotations

import bz2
import io
import struct
import zipfile
import zlib

import pytest
from rusty_pptx import fast

from tests.fast import support

SAMPLE = support.CHARTS
MEMBER = "ppt/presentation.xml"
OVER_MEMBER_BUDGET = (256 << 20) + (1 << 20)


def sources(data: bytes, path):
    return {
        "path": lambda: path,
        "str": lambda: str(path),
        "bytes": lambda: data,
        "bytearray": lambda: bytearray(data),
        "memoryview": lambda: memoryview(data),
        "stream": lambda: io.BytesIO(data),
    }


DECKS = support.inputs() + sorted((support.CORPUS / "vendored").glob("*.pptx"))


@pytest.mark.parametrize(
    "path", DECKS, ids=[str(p.relative_to(support.REPO)) for p in DECKS]
)
def test_every_member_reads_as_zipfile_reads_it(path):
    data = path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        expected = {name: archive.read(name) for name in archive.namelist()}
    assert expected
    for kind, make in sources(data, path).items():
        got = {name: fast.read_part(make(), name) for name in expected}
        assert got == expected, kind
        assert {type(v) for v in got.values()} == {bytes}


def test_the_arguments_are_positional_or_named():
    assert fast.read_part(src=SAMPLE, partname=MEMBER) == fast.read_part(SAMPLE, MEMBER)


def test_one_leading_slash_is_stripped_and_no_more():
    assert fast.read_part(SAMPLE, "/" + MEMBER) == fast.read_part(SAMPLE, MEMBER)
    with pytest.raises(KeyError):
        fast.read_part(SAMPLE, "//" + MEMBER)


def test_content_types_and_relationships_are_members_too():
    assert b"<Types" in fast.read_part(SAMPLE, "[Content_Types].xml")
    assert b"<Relationships" in fast.read_part(SAMPLE, "/_rels/.rels")


@pytest.mark.parametrize(
    "name", ["ppt/absent.xml", "PPT/presentation.xml", "ppt", "ppt/./presentation.xml"]
)
def test_a_name_that_is_no_member_is_a_key_error(name):
    with pytest.raises(KeyError) as raised:
        fast.read_part(SAMPLE, name)
    assert raised.value.args == (name,)


@pytest.mark.parametrize(
    "name",
    ["", "/", "..", "/..", "../ppt/presentation.xml", "ppt/../x", "ppt/x\0y", "\0"],
)
def test_an_invalid_name_is_a_value_error_and_reads_nothing(name):
    stream = io.BytesIO(SAMPLE.read_bytes())
    with pytest.raises(ValueError):
        fast.read_part(stream, name)
    assert stream.tell() == 0


def test_dots_inside_a_segment_are_an_ordinary_name(tmp_path):
    path = tmp_path / "dots.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("a..b/..c", b"dots")
    assert fast.read_part(path, "a..b/..c") == b"dots"


def test_the_last_of_two_members_of_one_name_is_read():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("x", b"first")
        with pytest.warns(UserWarning):
            archive.writestr("x", b"second")
    assert fast.read_part(buffer.getvalue(), "x") == b"second"


def test_a_stream_is_read_from_its_position_and_consumed():
    data = SAMPLE.read_bytes()
    stream = io.BytesIO(b"not part of the archive" + data)
    stream.seek(23)
    assert fast.read_part(stream, MEMBER) == fast.read_part(data, MEMBER)
    assert stream.tell() == 23 + len(data)
    with pytest.raises(fast.ParseError):
        fast.read_part(stream, MEMBER)


@pytest.mark.parametrize("data", [b"", b"PK\x03\x04 truncated", b"x" * 100])
def test_a_corrupt_archive_is_a_parse_error(data):
    with pytest.raises(fast.ParseError):
        fast.read_part(data, MEMBER)


def test_a_member_that_fails_its_crc_is_a_parse_error():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("x", b"payload-to-damage")
    data = buffer.getvalue().replace(b"payload-to-damage", b"payload-to-damagE")
    with pytest.raises(fast.ParseError):
        fast.read_part(data, "x")


def forged(method, content: bytes, declared: int, crc_of: bytes) -> bytes:
    """An archive of one member `x` whose directory record declares `declared` bytes and the CRC
    of `crc_of`."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", method) as archive:
        archive.writestr("x", content)
    data = bytearray(buffer.getvalue())
    record = data.index(b"PK\x01\x02")
    struct.pack_into("<I", data, record + 16, zlib.crc32(crc_of))
    struct.pack_into("<I", data, record + 24, declared)
    return bytes(data)


METHODS = [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2]


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("declared", [(256 << 20) + 1, 4])
def test_a_member_shorter_than_its_record_is_a_parse_error(method, declared):
    data = forged(method, b"abc", declared, b"abc")
    # `zipfile`, and so the compatible `Presentation`, reads what is there
    assert zipfile.ZipFile(io.BytesIO(data)).read("x") == b"abc"
    message = "byte limit" if declared > 256 << 20 else "declares"
    with pytest.raises(fast.ParseError, match=message):
        fast.read_part(data, "x")


@pytest.mark.parametrize("method", METHODS)
def test_a_member_longer_than_its_record_is_a_parse_error(method):
    with pytest.raises(fast.ParseError, match="declares"):
        fast.read_part(forged(method, b"abcdef", 3, b"abc"), "x")


@pytest.mark.parametrize("method", METHODS)
def test_a_member_of_its_declared_length_is_read(method):
    assert fast.read_part(forged(method, b"abc", 3, b"abc"), "x") == b"abc"


def packed(method: int, stream: bytes, size: int, crc: int) -> bytes:
    """An archive whose member `x` is the compressed `stream`, declared as `size` bytes."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("x", stream)
    data = bytearray(buffer.getvalue())
    record = data.index(b"PK\x01\x02")
    for header, crc_at, size_at in [
        (8, 14, 22),
        (record + 10, record + 16, record + 24),
    ]:
        struct.pack_into("<H", data, header, method)
        struct.pack_into("<I", data, crc_at, crc)
        struct.pack_into("<I", data, size_at, size)
    return bytes(data)


CONTENT = b"abc" * 1000


def unfinished_deflate() -> bytes:
    compressor = zlib.compressobj(6, zlib.DEFLATED, -15)
    return compressor.compress(CONTENT) + compressor.flush(zlib.Z_SYNC_FLUSH)


@pytest.mark.parametrize(
    "method, stream",
    [
        (zipfile.ZIP_DEFLATED, unfinished_deflate()),
        (zipfile.ZIP_BZIP2, bz2.compress(CONTENT)[:-8]),
    ],
    ids=["deflate without a final block", "bzip2 without an end of stream"],
)
def test_a_stream_that_never_ends_is_a_parse_error(method, stream):
    data = packed(method, stream, len(CONTENT), zlib.crc32(CONTENT))
    assert zipfile.ZipFile(io.BytesIO(data)).read("x") == CONTENT
    with pytest.raises(fast.ParseError, match="declares"):
        fast.read_part(data, "x")


@pytest.mark.parametrize("extra", [0, 1])
def test_a_member_declared_at_the_budget_may_not_decode_past_it(extra):
    size = 256 << 20
    chunk = bytes(1 << 20)
    compressor = zlib.compressobj(6, zlib.DEFLATED, -15)
    crc, parts = 0, []
    for _ in range(size >> 20):
        parts.append(compressor.compress(chunk))
        crc = zlib.crc32(chunk, crc)
    parts += [compressor.compress(bytes(extra)), compressor.flush()]
    data = packed(zipfile.ZIP_DEFLATED, b"".join(parts), size, crc)
    if extra:
        with pytest.raises(fast.ParseError, match="byte limit"):
            fast.read_part(data, "x")
    else:
        assert len(fast.read_part(data, "x")) == size


def test_a_member_over_the_budget_is_a_parse_error(tmp_path):
    path = tmp_path / "bomb.zip"
    chunk = bytes(1 << 20)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        with archive.open("bomb", "w") as member:
            for _ in range(OVER_MEMBER_BUDGET >> 20):
                member.write(chunk)
        archive.writestr("small", b"fine")
    assert path.stat().st_size < 2 << 20
    with pytest.raises(fast.ParseError):
        fast.read_part(path, "bomb")
    assert fast.read_part(path, "small") == b"fine"


def test_an_input_over_the_size_limit_is_a_parse_error(tmp_path):
    path = tmp_path / "huge.pptx"
    with open(path, "wb") as handle:
        handle.seek(512 << 20)
        with zipfile.ZipFile(handle, "w") as archive:
            archive.writestr(MEMBER, b"readable")
    with zipfile.ZipFile(path) as archive:
        assert archive.read(MEMBER) == b"readable"
    limit = "the file is over the 536870912 byte limit"
    with pytest.raises(fast.ParseError, match=limit):
        fast.read_part(path, MEMBER)


@pytest.mark.parametrize("src, error", [(3, TypeError), (None, TypeError)])
def test_an_unsupported_source_is_refused_as_parse_refuses_it(src, error):
    with pytest.raises(error, match="^the source must be a path"):
        fast.read_part(src, MEMBER)


def test_a_missing_file_is_an_os_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        fast.read_part(tmp_path / "absent.pptx", MEMBER)


@pytest.mark.parametrize("name", [3, None, b"ppt/presentation.xml"])
def test_a_name_that_is_not_a_str_is_a_type_error(name):
    with pytest.raises(TypeError):
        fast.read_part(SAMPLE, name)
