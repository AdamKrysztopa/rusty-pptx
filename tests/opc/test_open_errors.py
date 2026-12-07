"""Broken packages: the native open fails, or succeeds, exactly where python-pptx does."""

from __future__ import annotations

import io
import struct
import sys
import warnings
import zipfile
import zlib

import pptx
import pytest
import rusty_pptx

from tests.oracle.canon import compare

from .opcsupport import (
    REPO,
    entries_of,
    native,
    outcome,
    raw_zip,
    upstream_roundtrip,
)

UP = REPO / "tests" / "corpus" / "upstream"
MINIMAL = (UP / "minimal.pptx").read_bytes()
CHARTS = (UP / "cht-charts.pptx").read_bytes()
EXT = (UP / "ext-rels.pptx").read_bytes()


def replace(src, name: str, fn) -> list[dict]:
    out = []
    for e in entries_of(src) if isinstance(src, bytes) else src:
        if e["name"] == name:
            new = fn(e)
            if new is None:
                continue
            e = new
        out.append(e)
    return out


def data_of(src: bytes, name: str) -> bytes:
    return next(e["data"] for e in entries_of(src) if e["name"] == name)


def with_data(name, fn, src=MINIMAL):
    return raw_zip(replace(src, name, lambda e: {**e, "data": fn(e["data"])}))


def flip(at):
    def patch(buf, offsets):
        buf[at(buf, offsets)] ^= 0xFF

    return patch


PRES = "ppt/presentation.xml"
PKG_RELS = "_rels/.rels"
PRES_RELS = "ppt/_rels/presentation.xml.rels"
CT = "[Content_Types].xml"
THEME = "ppt/theme/theme1.xml"

CASES = {
    "empty": b"",
    "not a zip": b"hello world",
    "only an end record": struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 0, 0, 0, 0, 0),
    "truncated half": MINIMAL[: len(MINIMAL) // 2],
    "truncated end record": MINIMAL[:-5],
    "archive comment": raw_zip(entries_of(MINIMAL), comment=b"a comment"),
    "prepended junk, absolute offsets": raw_zip(entries_of(MINIMAL), prefix=b"x" * 100),
    "prepended junk, relative offsets": raw_zip(
        entries_of(MINIMAL), prefix=b"x" * 100, relative=True
    ),
    "bad central magic": raw_zip(
        entries_of(MINIMAL), patch=flip(lambda b, o: bytes(b).index(b"PK\x01\x02") + 3)
    ),
    "second central entry bad magic": raw_zip(
        entries_of(MINIMAL),
        patch=flip(
            lambda b, o: (
                bytes(b).index(b"PK\x01\x02", bytes(b).index(b"PK\x01\x02") + 4) + 3
            )
        ),
    ),
    "bad local magic": raw_zip(entries_of(MINIMAL), patch=flip(lambda b, o: o[3])),
    "bad crc in a part": raw_zip(replace(MINIMAL, PRES, lambda e: {**e, "crc": 1})),
    "bad crc in the thumbnail": raw_zip(
        replace(MINIMAL, "docProps/thumbnail.jpeg", lambda e: {**e, "crc": 1})
    ),
    "bad crc in an unreachable member": raw_zip(
        entries_of(MINIMAL) + [{"name": "junk.bin", "data": b"abc", "crc": 7}]
    ),
    "corrupt deflate stream": raw_zip(
        replace(MINIMAL, PRES, lambda e: {**e, "payload": b"\xff" * 40})
    ),
    "deflate stream ends early": raw_zip(
        replace(MINIMAL, PRES, lambda e: {**e, "payload": e["data"][:0] + b"\x03\x00"})
    ),
    "stored member": raw_zip(replace(MINIMAL, PRES, lambda e: {**e, "method": 0})),
    "unsupported method": raw_zip(
        replace(MINIMAL, PRES, lambda e: {**e, "method": 99})
    ),
    "encrypted flag": raw_zip(replace(MINIMAL, PRES, lambda e: {**e, "flags": 1})),
    "patched-data flag": raw_zip(
        replace(MINIMAL, PRES, lambda e: {**e, "flags": 0x20})
    ),
    "strong encryption flag": raw_zip(
        replace(MINIMAL, PRES, lambda e: {**e, "flags": 0x40})
    ),
    "too new a zip version": raw_zip(
        replace(MINIMAL, PRES, lambda e: {**e, "extract_version": 70})
    ),
    "local name differs": raw_zip(
        replace(MINIMAL, PRES, lambda e: {**e, "local_name": b"ppt/presentation.xmL"})
    ),
    "declared size larger": raw_zip(
        replace(MINIMAL, PRES, lambda e: {**e, "file_size": len(e["data"]) + 10})
    ),
    "declared size smaller": raw_zip(
        replace(MINIMAL, PRES, lambda e: {**e, "file_size": len(e["data"]) - 10})
    ),
    "duplicate member, last wins": raw_zip(
        entries_of(MINIMAL) + [{"name": THEME, "data": b"<other/>"}]
    ),
    "duplicate member, first copy corrupt": raw_zip(
        [{"name": THEME, "data": b"x", "crc": 3}] + entries_of(MINIMAL)
    ),
    "directory entries": raw_zip(
        [{"name": "ppt/", "data": b"", "method": 0}] + entries_of(MINIMAL)
    ),
    "missing content types": raw_zip(replace(MINIMAL, CT, lambda e: None)),
    "malformed content types": with_data(CT, lambda d: d[:-20]),
    "content types root is not Types": with_data(CT, lambda d: b"<foo/>"),
    "override without PartName": with_data(
        CT, lambda d: d.replace(b'PartName="/ppt/presentation.xml"', b"", 1)
    ),
    "default without ContentType": with_data(
        CT,
        lambda d: d.replace(
            b'Extension="jpeg" ContentType="image/jpeg"', b'Extension="jpeg"', 1
        ),
    ),
    "no content type for a part": with_data(
        CT,
        lambda d: d.replace(
            b'<Default Extension="jpeg" ContentType="image/jpeg"/>', b"", 1
        ),
    ),
    "upper-case partname override": with_data(
        CT, lambda d: d.replace(b"/ppt/presentation.xml", b"/PPT/Presentation.XML", 1)
    ),
    "presentation demoted to application/xml": with_data(
        CT,
        lambda d: d.replace(
            b'PartName="/ppt/presentation.xml"', b'PartName="/ppt/x.xml"', 1
        ),
    ),
    "missing package rels": raw_zip(replace(MINIMAL, PKG_RELS, lambda e: None)),
    "malformed package rels": with_data(PKG_RELS, lambda d: d + b"<"),
    "package rels root is foo": with_data(PKG_RELS, lambda d: b"<foo/>"),
    "package rels root is a slide": with_data(
        PKG_RELS,
        lambda d: (
            b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
        ),
    ),
    "rel without Target": with_data(
        PKG_RELS, lambda d: d.replace(b'Target="ppt/presentation.xml"', b"", 1)
    ),
    "rel without Id": with_data(PKG_RELS, lambda d: d.replace(b'Id="rId1"', b"", 1)),
    "rel without Type": with_data(
        PRES_RELS, lambda d: d.replace(b"Type=", b"Typo=", 1)
    ),
    "odd target mode, missing target": with_data(
        PKG_RELS,
        lambda d: d.replace(
            b'Target="ppt/presentation.xml"',
            b'Target="ppt/nope.xml" TargetMode="internal"',
            1,
        ),
    ),
    "odd target mode, present target": with_data(
        PKG_RELS,
        lambda d: d.replace(
            b'Target="ppt/presentation.xml"',
            b'Target="ppt/presentation.xml" TargetMode="x"',
            1,
        ),
    ),
    "dangling NULL target": with_data(
        PRES_RELS,
        lambda d: d.replace(b'Target="theme/theme1.xml"', b'Target="NULL"', 1),
    ),
    "absolute target": with_data(
        PKG_RELS,
        lambda d: d.replace(
            b'Target="ppt/presentation.xml"', b'Target="/ppt/presentation.xml"', 1
        ),
    ),
    "escaped target": with_data(
        PKG_RELS,
        lambda d: d.replace(
            b'Target="docProps/app.xml"', b'Target="docProps/app%2Exml"', 1
        ),
    ),
    "duplicate rId in a rels file": with_data(
        PKG_RELS, lambda d: d.replace(b'Id="rId4"', b'Id="rId3"', 1)
    ),
    "external rel to a part name": with_data(
        PKG_RELS,
        lambda d: d.replace(
            b'Target="docProps/app.xml"',
            b'Target="docProps/app.xml" TargetMode="External"',
            1,
        ),
    ),
    "malformed presentation.xml": with_data(PRES, lambda d: d[:-30]),
    "presentation.xml not UTF-8": with_data(
        PRES, lambda d: d.replace(b"<p:sldMasterIdLst", b"\xff<p:sldMasterIdLst", 1)
    ),
    "malformed slide master": with_data(
        "ppt/slideMasters/slideMaster1.xml", lambda d: d.replace(b"</p:sldMaster>", b"")
    ),
    "malformed theme opens": with_data(THEME, lambda d: d[:-40]),
    "malformed presProps opens": with_data("ppt/presProps.xml", lambda d: b"<<<"),
    "malformed core properties": with_data(
        "docProps/core.xml", lambda d: b"<cp:coreProperties"
    ),
    "malformed chart": with_data(
        "ppt/charts/chart1.xml", lambda d: d[:100], src=CHARTS
    ),
    "theme and presentation both malformed": raw_zip(
        replace(
            replace(MINIMAL, THEME, lambda e: {**e, "data": b"<x"}),
            PRES,
            lambda e: {**e, "data": b"<y"},
        )
    ),
    "slide layout and master both malformed": raw_zip(
        replace(
            replace(
                MINIMAL,
                "ppt/slideLayouts/slideLayout1.xml",
                lambda e: {**e, "data": b"<x"},
            ),
            "ppt/slideMasters/slideMaster1.xml",
            lambda e: {**e, "data": b"<y"},
        )
    ),
    "unicode member name, utf-8 flag": raw_zip(
        entries_of(MINIMAL) + [{"name": "ppt/média.bin", "data": b"x", "flags": 0x800}]
    ),
    "high-byte member name, cp437": raw_zip(
        entries_of(EXT) + [{"name": b"ppt/m\x82dia.bin", "data": b"x"}]
    ),
    "invalid utf-8 name with utf-8 flag": raw_zip(
        entries_of(MINIMAL) + [{"name": b"ppt/\xff.bin", "data": b"x", "flags": 0x800}]
    ),
    "member name with NUL": raw_zip(
        entries_of(MINIMAL) + [{"name": b"ppt/a\x00b.bin", "data": b"x"}]
    ),
    "external rels": EXT,
    "charts": CHARTS,
}


def zip64_copy(src: bytes) -> bytes:
    import io
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for e in entries_of(src):
            with z.open(e["name"], "w", force_zip64=True) as f:
                f.write(e["data"])
    return out.getvalue()


CASES["truncated utf-8 name with utf-8 flag"] = raw_zip(
    entries_of(MINIMAL) + [{"name": b"ppt/\xc3", "data": b"x", "flags": 0x800}]
)
CASES["bad continuation in utf-8 name"] = raw_zip(
    entries_of(MINIMAL) + [{"name": b"ppt/\xc3(.bin", "data": b"x", "flags": 0x800}]
)
CASES["zip64 extra fields"] = zip64_copy(MINIMAL)
CASES["overlapped entries"] = raw_zip(
    replace(MINIMAL, CT, lambda e: {**e, "compress_size": 5000})
)


def recompressed(src: bytes, method: int) -> bytes:
    import io
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as z:
        for e in entries_of(src):
            z.writestr(e["name"], e["data"])
    return out.getvalue()


def zip64_entry(name, payload, fsize, csize, off):
    import zlib

    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    data = c.compress(payload) + c.flush()
    n = name.encode()
    crc = zlib.crc32(payload)
    local = (
        struct.pack(
            "<4s2B4HL2L2H",
            b"PK\x03\x04",
            45,
            0,
            0,
            8,
            0,
            33,
            crc,
            len(data),
            len(payload),
            len(n),
            0,
        )
        + n
        + data
    )
    extra = struct.pack("<HHQQQ", 1, 24, fsize, csize, off)
    cd = (
        struct.pack(
            "<4s4B4HL2L5H2L",
            b"PK\x01\x02",
            45,
            3,
            45,
            0,
            0,
            8,
            0,
            33,
            crc,
            0xFFFFFFFF,
            0xFFFFFFFF,
            len(n),
            len(extra),
            0,
            0,
            0,
            0,
            0xFFFFFFFF,
        )
        + n
        + extra
    )
    end = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 1, 1, len(cd), len(local), 0)
    return local + cd + end


def shared_header(src: bytes) -> bytes:
    """Two central entries pointing at one local header (zipfile warns, then reads)."""
    data = bytearray(raw_zip(entries_of(src)))
    first = bytes(data).index(b"PK\x01\x02")
    size = 46 + struct.unpack_from("<H", data, first + 28)[0]
    entry = bytes(data[first : first + size])
    end = bytes(data).rindex(b"PK\x05\x06")
    count, cd_size, cd_off = (
        struct.unpack_from("<H", data, end + 10)[0],
        *struct.unpack_from("<LL", data, end + 12),
    )
    data[end:end] = entry
    end += size
    struct.pack_into(
        "<HHLL", data, end + 8, count + 1, count + 1, cd_size + size, cd_off
    )
    return bytes(data)


M64 = 2**64 - 1
CASES.update(
    {
        "bzip2 members": recompressed(MINIMAL, 12),
        "lzma members": recompressed(MINIMAL, 14),
        "corrupt bzip2 member": raw_zip(
            replace(
                recompressed(MINIMAL, 12),
                PRES,
                lambda e: {**e, "method": 12, "payload": b"BZh9" + b"\x00" * 40},
            )
        ),
        "corrupt lzma member": raw_zip(
            replace(
                MINIMAL,
                PRES,
                lambda e: {
                    **e,
                    "method": 14,
                    "payload": b"\x09\x14\x05\x00\x5d\x00\x00\x10\x00" + b"\xff" * 60,
                },
            )
        ),
        "lzma member with bad properties": raw_zip(
            replace(
                MINIMAL,
                PRES,
                lambda e: {
                    **e,
                    "method": 14,
                    "payload": b"\x09\x14\x05\x00\xff\x00\x00\x10\x00" + b"\x00" * 60,
                },
            )
        ),
        "two directory entries share a header": shared_header(MINIMAL),
        "zip64 sizes": zip64_entry("a.bin", b"hello", 5, 7, 0),
        "zip64 file size near u64 max": zip64_entry("a.bin", b"hello", M64, 7, 0),
        "zip64 compressed size near u64 max": zip64_entry(
            "a.bin", b"hello", 5, M64 - 3, 0
        ),
        "zip64 header offset near u64 max": zip64_entry(
            "a.bin", b"hello", 5, 7, M64 - 1
        ),
        "zip64 header offset past the end": zip64_entry(
            "a.bin", b"hello", 5, 7, 1 << 40
        ),
    }
)


PAYLOAD = b"<p:sld xmlns:p='x'>" + b"hello world " * 400 + b"</p:sld>"
ZSTD_TEXT = b"rusty-pptx zstd member " * 20
# compression.zstd.compress(ZSTD_TEXT) on CPython 3.14.2
ZSTD_FRAME = bytes.fromhex(
    "28b52ffd60cc00f50000b872757374792d70707478207a737464206d656d62657220010065559d4d"
)


def single(method: int, data: bytes = PAYLOAD) -> bytes:
    """One member written by this interpreter's zipfile (CPython's LZMA/bzip2 framing)."""
    import io
    import zipfile

    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", method) as z:
        z.writestr("a.xml", data)
    return b.getvalue()


def payload_of(zb: bytes) -> tuple[int, bytes]:
    nlen, xlen = struct.unpack_from("<HH", zb, 26)
    at = 30 + nlen + xlen
    return at, zb[at : at + struct.unpack_from("<L", zb, 18)[0]]


def splice(zb: bytes, comp: bytes) -> bytes:
    """Replace the single member's compressed data, fixing sizes and offsets."""
    at, old = payload_of(zb)
    out = bytearray(zb[:at] + comp + zb[at + len(old) :])
    delta = len(comp) - len(old)
    struct.pack_into("<L", out, 18, len(comp))
    cd = out.rindex(b"PK\x01\x02")
    struct.pack_into("<L", out, cd + 20, len(comp))
    end = out.rindex(b"PK\x05\x06")
    struct.pack_into(
        "<L", out, end + 16, struct.unpack_from("<L", out, end + 16)[0] + delta
    )
    return bytes(out)


def edit_at(zb: bytes, offset: int, value: bytes) -> bytes:
    at, _ = payload_of(zb)
    out = bytearray(zb)
    out[at + offset : at + offset + len(value)] = value
    return bytes(out)


def shifted_directory(src: bytes, by: int) -> bytes:
    """The end record claims the central directory starts `by` bytes later: every header
    offset then lands `by` bytes before the file (a negative seek)."""
    out = bytearray(src)
    end = out.rindex(b"PK\x05\x06")
    struct.pack_into(
        "<L", out, end + 16, struct.unpack_from("<L", out, end + 16)[0] + by
    )
    return bytes(out)


def single_member_cases() -> dict[str, bytes]:
    import bz2
    import zipfile

    lz = single(zipfile.ZIP_LZMA)
    _, lzc = payload_of(lz)
    bz = single(zipfile.ZIP_BZIP2)
    _, bzc = payload_of(bz)
    flip_mid = bytearray(bzc)
    flip_mid[len(flip_mid) // 2] ^= 0x40
    flip_crc = bytearray(bzc)
    flip_crc[-2] ^= 0x01
    zero_size = bytearray(bzc)
    zero_size[3] = ord("0")
    zstd_member = raw_zip(
        [{"name": "a.bin", "data": ZSTD_TEXT, "method": 93, "payload": ZSTD_FRAME}]
    )
    return {
        "lzma first range-coder byte nonzero": edit_at(lz, 9, b"\x55"),
        "lzma data after the end marker": splice(lz, lzc + b"\xde\xad\xbe\xef" * 8),
        "lzma truncated": splice(lz, lzc[: len(lzc) // 2]),
        "lzma last bytes cut": splice(lz, lzc[:-3]),
        "lzma dictionary 0xffffffff": edit_at(lz, 5, struct.pack("<L", 0xFFFFFFFF)),
        "lzma dictionary 0": edit_at(lz, 5, struct.pack("<L", 0)),
        "lzma properties size 0": edit_at(lz, 2, struct.pack("<H", 0)),
        "lzma lc+lp 5": edit_at(lz, 4, bytes([4 + 9])),
        "lzma lc 8": edit_at(lz, 4, bytes([8 + 45 * 2])),
        "lzma garbage body": splice(lz, lzc[:9] + bytes(range(256)) * 2),
        "bzip2 data after the stream": splice(bz, bzc + b"garbage!" * 4),
        "bzip2 two streams": splice(bz, bzc + bz2.compress(b"x")),
        "bzip2 truncated": splice(bz, bzc[: len(bzc) // 2]),
        "bzip2 byte flipped mid-block": splice(bz, bytes(flip_mid)),
        "bzip2 stream crc flipped": splice(bz, bytes(flip_crc)),
        "bzip2 block size 0": splice(bz, bytes(zero_size)),
        "bzip2 magic only": splice(bz, b"BZh9"),
        "bzip2 not bzip2": splice(bz, b"hello there, not bzip2 at all"),
        "bzip2 empty stream": splice(bz, bz2.compress(b"")),
        "zstd member": zstd_member,
        "zstd garbage": splice(zstd_member, b"hello not zstd"),
        "zstd truncated": splice(zstd_member, ZSTD_FRAME[: len(ZSTD_FRAME) // 2]),
        "zstd data after the frame": splice(zstd_member, ZSTD_FRAME + b"junkjunk"),
        "zstd skippable frame first": splice(
            zstd_member, b"\x50\x2a\x4d\x18\x04\x00\x00\x00abcd" + ZSTD_FRAME
        ),
        "zstd empty": splice(zstd_member, b""),
        "central directory offset past its start": shifted_directory(MINIMAL, 983),
    }


CASES.update(single_member_cases())
CASES["relationship to the content types member"] = with_data(
    PKG_RELS,
    lambda d: d.replace(
        b'Target="docProps/app.xml"', b'Target="[Content_Types].xml"', 1
    ),
)
CASES["relationship to ../[Content_Types].xml"] = with_data(
    PRES_RELS,
    lambda d: d.replace(
        b'Target="theme/theme1.xml"', b'Target="../[Content_Types].xml"', 1
    ),
)
CASES["relationship to the package .rels member"] = with_data(
    PRES_RELS,
    lambda d: d.replace(b'Target="theme/theme1.xml"', b'Target="../_rels/.rels"', 1),
)
CASES["relationship to its own .rels member"] = with_data(
    PRES_RELS,
    lambda d: d.replace(
        b'Target="theme/theme1.xml"', b'Target="_rels/presentation.xml.rels"', 1
    ),
)


def upstream_outcome(data):
    return outcome(upstream_roundtrip, data)


def native_outcome(data):
    return outcome(native()._pkg_roundtrip, data)


@pytest.mark.parametrize("label", sorted(CASES))
def test_open_and_save_like_upstream(label):
    data = CASES[label]
    want = upstream_outcome(data)
    got = native_outcome(data)
    if want[0] == "ok":
        assert got[0] == "ok", got
        diffs = compare(want[1], got[1])
        assert diffs == [], "\n".join(map(str, diffs[:20]))
    else:
        assert got == want


def upstream_warnings(data):
    import warnings

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        outcome(upstream_roundtrip, data)
    return [str(w.message) for w in caught if w.category is UserWarning]


@pytest.mark.parametrize("label", sorted(CASES))
def test_open_warnings_like_upstream(label):
    data = CASES[label]
    got, _ = native()._pkg_open_warnings(data)
    assert got == upstream_warnings(data)


def test_shared_header_never_warns_through_read_by_name():
    """zipfile warns only for the entry bounded by its twin's offset; `read(name)` picks the
    last entry of a name, which is never that one, so no interpreter warns here (older ones
    raise or open, as the differential above checks)."""
    data = CASES["two directory entries share a header"]
    assert upstream_warnings(data) == []
    assert native()._pkg_open_warnings(data)[0] == []


def test_cases_cover_both_outcomes():
    kinds = {upstream_outcome(d)[0] for d in CASES.values()}
    assert kinds == {"ok", "raised"}


@pytest.mark.parametrize("size", [3000, 3 << 20])
@pytest.mark.parametrize(
    "change",
    [
        "header",
        "payload",
        pytest.param(
            "replace",
            marks=pytest.mark.skipif(
                sys.platform == "win32", reason="replaces an open path"
            ),
        ),
    ],
)
def test_path_changed_during_the_central_directory_warning(tmp_path, size, change):
    """probe_warning.py on python-pptx 1.0.2 with CPython 3.9 and 3.13."""
    path = tmp_path / "source.pptx"
    info = zipfile.ZipInfo("probe.bin")
    info.extra = struct.pack("<HHBI", 0x7075, 5, 1, zlib.crc32(b"probe.bin"))

    def run(lib):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(info, b"x" * size)
            for entry in entries_of(MINIMAL):
                archive.writestr(entry["name"], entry["data"])
        events = []

        def mutate(message, *_args, **_kwargs):
            events.append(str(message))
            if change == "replace":
                path.replace(tmp_path / "opened.pptx")
                path.write_bytes(b"replacement")
            else:
                with path.open("r+b") as stream:
                    stream.truncate({"header": 20, "payload": 128}[change])

        with warnings.catch_warnings():
            warnings.simplefilter("always")
            warnings.showwarning = mutate
            result = outcome(lambda p: len(lib.Presentation(p).slides), str(path))
        return events, result

    assert run(pptx) == run(rusty_pptx)


@pytest.mark.parametrize("cut", [None, 20, 128])
def test_custom_source_observes_large_member_reads(cut):
    data = raw_zip(
        [{"name": "probe.bin", "data": b"x" * (3 << 20), "method": 0}]
        + entries_of(MINIMAL)
    )

    class Source(io.BytesIO):
        def __init__(self):
            super().__init__(data)
            self.changed = False
            self.reads = []

        def seek(self, offset, whence=0):
            if offset == 0 and not whence and not self.changed:
                self.changed = True
                if cut is not None:
                    self.truncate(cut)
            return super().seek(offset, whence)

        def read(self, size=-1):
            self.reads.append((self.tell(), size))
            return super().read(size)

    def run(lib):
        source = Source()
        result = outcome(lambda f: len(lib.Presentation(f).slides), source)
        assert source.changed
        return source.reads, result

    assert run(pptx) == run(rusty_pptx)
