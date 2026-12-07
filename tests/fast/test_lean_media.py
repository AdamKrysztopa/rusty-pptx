"""The lean reader never inflates a member the parse does not need."""

from __future__ import annotations

import io
import json
import os
import pathlib
import struct
import sys
import zipfile

import pytest
from rusty_pptx import _native, fast

from tests import child_watch
from tests.fast import support
from tests.fast.tree import to_tree

BASE = support.CHARTS
MEDIA_NAME = "ppt/media/movie1.mp4"
MEDIA_BYTES = 8 << 20
VIDEO = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/video"
SLIDE_RELS = "ppt/slides/_rels/slide1.xml.rels"
CRC_AT = 16
CENTRAL = b"PK\x01\x02"


def with_members(
    base: pathlib.Path,
    members: dict[str, tuple[bytes, int]],
    slide_rels: list[bytes],
    content_types: list[bytes],
) -> bytes:
    """`base` with `members` added (name: bytes and compression), `slide_rels` before the end of
    slide 1's relationships and `content_types` after the opening of `[Content_Types].xml`."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(base) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == SLIDE_RELS:
                data = data.replace(
                    b"</Relationships>", b"".join(slide_rels) + b"</Relationships>"
                )
            if info.filename == "[Content_Types].xml":
                end = data.index(b">", data.index(b"<Types")) + 1
                data = data[:end] + b"".join(content_types) + data[end:]
            dst.writestr(info, data)
        for name, (data, method) in members.items():
            dst.writestr(zipfile.ZipInfo(name), data, compress_type=method)
    return out.getvalue()


def rel(rid: str, reltype: str, target: str) -> bytes:
    return f'<Relationship Id="{rid}" Type="{reltype}" Target="{target}"/>'.encode()


def media_deck(size: int = MEDIA_BYTES) -> bytes:
    return with_members(
        BASE,
        {MEDIA_NAME: (os.urandom(size), zipfile.ZIP_STORED)},
        [rel("rIdMedia", VIDEO, "../media/movie1.mp4")],
        [b'<Default Extension="mp4" ContentType="video/mp4"/>'],
    )


def patch_central(data: bytes, name: str, at: int, value: int) -> bytes:
    """`data` with the 4-byte field `at` of `name`'s central directory record set to `value`."""
    buffer = bytearray(data)
    pos = 0
    while (rec := buffer.find(CENTRAL, pos)) >= 0:
        (name_len,) = struct.unpack_from("<H", buffer, rec + 28)
        if bytes(buffer[rec + 46 : rec + 46 + name_len]) == name.encode():
            struct.pack_into("<I", buffer, rec + at, value)
            return bytes(buffer)
        pos = rec + 4
    raise AssertionError(f"no central directory record for {name}")


def test_a_member_with_a_broken_crc_is_never_read():
    data = patch_central(media_deck(1 << 16), MEDIA_NAME, CRC_AT, 0xDEADBEEF)
    with pytest.raises(zipfile.BadZipFile):
        zipfile.ZipFile(io.BytesIO(data)).read(MEDIA_NAME)
    with pytest.raises(fast.ParseError):
        _native._fast_parse_via_package(data)
    deck = fast.parse(data)
    part = next(p for p in deck.parts if p.partname == "/" + MEDIA_NAME)
    assert part.content_type == "video/mp4"


def test_the_media_part_is_listed_and_the_tree_is_the_same_with_or_without_it(tmp_path):
    plain = fast.parse(BASE)
    media = fast.parse(media_deck(1 << 16))
    names = [p.partname for p in media.parts]
    assert "/" + MEDIA_NAME in names
    assert [s.partname for s in media.slides] == [s.partname for s in plain.slides]


def broken(data: bytes) -> bytes:
    return data[: len(data) // 2]


def test_a_corrupt_slide_is_a_parse_error():
    data = support.rewrite(BASE, {"ppt/slides/slide1.xml": broken})
    for strict in (False, True):
        with pytest.raises(fast.ParseError):
            fast.parse(data, strict=strict)


def test_a_corrupt_part_the_parse_never_needs_is_not_an_error():
    notes_master = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster"
    ct = "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"
    data = with_members(
        BASE,
        {
            "ppt/notesMasters/notesMaster1.xml": (
                b"<p:notesMaster",
                zipfile.ZIP_DEFLATED,
            )
        },
        [rel("rIdNM", notes_master, "../notesMasters/notesMaster1.xml")],
        [
            f'<Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="{ct}"/>'.encode()
        ],
    )
    with pytest.raises(fast.ParseError):
        _native._fast_parse_via_package(data)
    deck = fast.parse(data)
    assert any(p.partname == "/ppt/notesMasters/notesMaster1.xml" for p in deck.parts)
    assert fast.parse(data).slides


def test_a_relationship_to_a_missing_member_is_left_out_like_package():
    data = with_members(BASE, {}, [rel("rIdGone", VIDEO, "../media/gone.mp4")], [])
    assert (
        support.first_difference(
            to_tree(fast.parse(data)), to_tree(_native._fast_parse_via_package(data))
        )
        is None
    )
    assert all(
        r.r_id != "rIdGone" for p in fast.parse(data).parts for r in p.relationships
    )


def test_a_relationship_cycle_ends():
    slide = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
    data = with_members(BASE, {}, [rel("rIdSelf", slide, "slide1.xml")], [])
    assert (
        support.first_difference(
            to_tree(fast.parse(data)), to_tree(_native._fast_parse_via_package(data))
        )
        is None
    )


def test_more_parts_than_a_zip_directory_holds_is_a_parse_error():
    many = b"".join(
        rel(f"rIdX{n}", VIDEO, f"../media/gone{n}.mp4") for n in range(70_000)
    )
    data = support.rewrite(
        BASE,
        {
            "_rels/.rels": lambda d: d.replace(
                b"</Relationships>", many + b"</Relationships>"
            )
        },
    )
    with pytest.raises(fast.ParseError, match="more than"):
        fast.parse(data)


PEAK = """
import json, resource, sys
from rusty_pptx import fast
kind = sys.argv[2]
try:
    fast.parse(sys.argv[1] if kind == "path" else open(sys.argv[1], "rb").read())
    result = "ok"
except fast.ParseError:
    result = "ParseError"
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
print(json.dumps({"peak": peak * (1 if sys.platform == "darwin" else 1024), "result": result}))
"""


def measure(path: pathlib.Path, kind: str = "path") -> dict:
    verdict = child_watch.run([sys.executable, "-I", "-c", PEAK, str(path), kind], 300)
    assert verdict.kind == "ok", (
        f"{verdict.kind} {verdict.why} {verdict.stderr[-1500:]}"
    )
    return json.loads(verdict.stdout.strip().splitlines()[-1])


def test_a_media_part_costs_the_parse_no_memory(tmp_path):
    with_media = tmp_path / "with.pptx"
    with_media.write_bytes(media_deck())
    without = tmp_path / "without.pptx"
    without.write_bytes(BASE.read_bytes())
    assert with_media.stat().st_size > without.stat().st_size + MEDIA_BYTES // 2
    base = min(measure(without)["peak"] for _ in range(3))
    heavy = min(measure(with_media)["peak"] for _ in range(3))
    assert heavy - base < 4 << 20, (heavy - base) / (1 << 20)


def test_a_member_that_inflates_past_the_budget_is_refused_with_bounded_memory(
    tmp_path,
):
    head = (
        b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    )
    body = head + b" " * (300 << 20) + b"</p:sld>"
    path = tmp_path / "bomb.pptx"
    path.write_bytes(support.rewrite(BASE, {"ppt/slides/slide1.xml": lambda _: body}))
    assert path.stat().st_size < 4 << 20
    outcome = measure(path)
    assert outcome["result"] == "ParseError"
    assert outcome["peak"] < 600 << 20, outcome["peak"] / (1 << 20)
