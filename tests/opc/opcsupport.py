"""Shared helpers: the native hooks, python-pptx as oracle, and a raw ZIP builder."""

from __future__ import annotations

import io
import os
import pathlib
import struct
import zipfile
import zlib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
CORPUS = sorted((REPO / "tests" / "corpus" / "upstream").glob("*.ppt[xm]"))
PRIVATE_ENV = "RUSTY_PPTX_PRIVATE_CORPUS"


def native():
    from rusty_pptx import _native

    if not hasattr(_native, "_pkg_roundtrip"):
        pytest.fail(
            "rusty_pptx._native lacks test hooks; build with --features test-hooks"
        )
    return _native


def private_corpus() -> list[pathlib.Path]:
    root = os.environ.get(PRIVATE_ENV)
    if not root:
        return []
    return sorted(
        p for p in pathlib.Path(root).iterdir() if p.suffix in (".pptx", ".pptm")
    )


def upstream_open(data):
    from pptx.package import Package

    return Package.open(io.BytesIO(data))


def upstream_roundtrip(data: bytes) -> bytes:
    out = io.BytesIO()
    upstream_open(data).save(out)
    return out.getvalue()


def outcome(fn, *args, **kwargs):
    """('ok', value) or ('raised', class name, str) for comparing failures across sides."""
    try:
        return ("ok", fn(*args, **kwargs))
    except Exception as exc:  # noqa: BLE001 - the failure itself is the result
        return ("raised", type(exc).__name__, str(exc))


def zip_members(data: bytes) -> list[tuple[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return [(i.filename, z.read(i)) for i in z.infolist()]


def raw_zip(entries, *, comment=b"", prefix=b"", relative=False, patch=None) -> bytes:
    """A ZIP built by hand. Each entry is a dict: name (str|bytes), data (bytes), and
    optionally method (0/8 or any code), flags, crc, local_name, extract_version,
    file_size, compress_size. `patch(buf, offsets)` may edit the bytes afterwards."""
    out = bytearray(prefix)
    base = len(prefix) if relative else 0
    central = bytearray()
    offsets = []
    for e in entries:
        name = e["name"].encode() if isinstance(e["name"], str) else e["name"]
        data = e["data"]
        method = e.get("method", 8)
        payload = data
        if method == 8:
            c = zlib.compressobj(6, zlib.DEFLATED, -15)
            payload = c.compress(data) + c.flush()
        payload = e.get("payload", payload)
        crc = e.get("crc", zlib.crc32(data))
        flags = e.get("flags", 0)
        local_name = e.get("local_name", name)
        ver = e.get("extract_version", 20)
        fsize = e.get("file_size", len(data))
        csize = e.get("compress_size", len(payload))
        off = len(out) - base
        offsets.append(len(out))
        out += (
            struct.pack(
                "<4s2B4HL2L2H",
                b"PK\x03\x04",
                ver,
                0,
                flags,
                method,
                0,
                33,
                crc,
                csize,
                fsize,
                len(local_name),
                0,
            )
            + local_name
            + payload
        )
        central += (
            struct.pack(
                "<4s4B4HL2L5H2L",
                b"PK\x01\x02",
                20,
                3,
                ver,
                0,
                flags,
                method,
                0,
                33,
                crc,
                csize,
                fsize,
                len(name),
                0,
                0,
                0,
                0,
                0o600 << 16,
                off,
            )
            + name
        )
    start = len(out)
    out += central
    out += (
        struct.pack(
            "<4s4H2LH",
            b"PK\x05\x06",
            0,
            0,
            len(entries),
            len(entries),
            len(central),
            start - base,
            len(comment),
        )
        + comment
    )
    if patch:
        patch(out, offsets)
    return bytes(out)


def entries_of(data: bytes) -> list[dict]:
    return [{"name": n, "data": d} for n, d in zip_members(data)]
