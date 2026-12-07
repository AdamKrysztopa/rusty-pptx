"""One test per T12 divergence entry (docs/divergences.md DIV-052, DIV-054 and DIV-056)."""

from __future__ import annotations

import io
import json
import sys
import zipfile

import pytest

from tests.oracle.canon import compare

from .opcsupport import REPO, entries_of, native, outcome, raw_zip, upstream_roundtrip

MINIMAL = (REPO / "tests" / "corpus" / "upstream" / "minimal.pptx").read_bytes()
PRES = "ppt/presentation.xml"


def member(data: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read(name)


def test_divergence_fixed_zip_timestamps():
    got = native()._pkg_roundtrip(MINIMAL)
    with zipfile.ZipFile(io.BytesIO(got)) as z:
        assert {i.date_time for i in z.infolist()} == {(1980, 1, 1, 0, 0, 0)}
    with zipfile.ZipFile(io.BytesIO(upstream_roundtrip(MINIMAL))) as z:
        assert {i.date_time for i in z.infolist()} != {(1980, 1, 1, 0, 0, 0)}
    assert native()._pkg_roundtrip(MINIMAL) == got


def chain_package(depth: int) -> bytes:
    rt = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/customXml"
    ns = "http://schemas.openxmlformats.org/package/2006/relationships"

    def rels(target: str) -> bytes:
        return (
            f'<Relationships xmlns="{ns}"><Relationship Id="rId1" Type="{rt}" '
            f'Target="{target}"/></Relationships>'
        ).encode()

    ct = (
        b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        b'<Default Extension="rels" '
        b'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        b'<Default Extension="bin" ContentType="application/octet-stream"/></Types>'
    )
    entries = [{"name": "[Content_Types].xml", "data": ct}]
    entries.append({"name": "_rels/.rels", "data": rels("p/n0.bin")})
    for i in range(depth):
        entries.append({"name": f"p/n{i}.bin", "data": b"x"})
        if i + 1 < depth:
            entries.append(
                {"name": f"p/_rels/n{i}.bin.rels", "data": rels(f"n{i + 1}.bin")}
            )
    return raw_zip(entries)


def test_divergence_deep_relationship_chains_open():
    data = chain_package(sys.getrecursionlimit() + 50)
    want = outcome(upstream_roundtrip, data)
    assert want[:2] == ("raised", "RecursionError")
    got = outcome(native()._pkg_roundtrip, data)
    assert got[0] == "ok"
    shallow = chain_package(50)
    assert compare(upstream_roundtrip(shallow), native()._pkg_roundtrip(shallow)) == []


UNKNOWN_FRAME = (
    "raised",
    "ZstdError",
    "Unable to decompress Zstandard data: Unknown frame descriptor",
)
LEGACY_V07 = (REPO / "tests/opc/data/legacy-v07.zst").read_bytes()
PLAIN = json.loads((REPO / "tests/opc/data/zstd_frames.json").read_text())["plain"]


def damaged_magic(first: int) -> bytes:
    return bytes([first]) + bytes.fromhex(PLAIN["frame"])[1:]


@pytest.mark.parametrize(
    ("payload", "with_legacy"),
    [
        (LEGACY_V07, ("ok", "saved")),
        (
            damaged_magic(0x26),
            (
                "raised",
                "ZstdError",
                "Unable to decompress Zstandard data: Unsupported frame parameter",
            ),
        ),
        (
            damaged_magic(0x27),
            (
                "raised",
                "ZstdError",
                "Unable to decompress Zstandard data: Error (generic)",
            ),
        ),
    ],
    ids=["v0.7-frame", "v0.6-magic", "v0.7-magic"],
)
def test_divergence_legacy_zstd_frames(payload, with_legacy):
    try:
        from compression import zstd
    except ImportError:
        zstd = None
    try:
        data = zstd.ZstdDecompressor().decompress(payload)
    except Exception:  # noqa: BLE001 - damaged, no zstd, or a libzstd without legacy support
        data = bytes.fromhex(PLAIN["data"])
    pkg = raw_zip(
        [
            *entries_of(MINIMAL),
            {"name": "sample.bin", "data": data, "method": 93, "payload": payload},
        ]
    )
    want = outcome(lambda: (upstream_roundtrip(pkg), "saved")[1])
    got = outcome(lambda: (native()._pkg_roundtrip(pkg), "saved")[1])
    if zstd is None:
        assert want[:2] == ("raised", "NotImplementedError")
        assert got == want
        return
    assert got == UNKNOWN_FRAME
    assert want in (with_legacy, UNKNOWN_FRAME)
