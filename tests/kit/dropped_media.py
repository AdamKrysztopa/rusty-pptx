"""Media the dropped-part cases and the churn child make, importable by path with `-I`."""

from __future__ import annotations

import struct
import zlib


def png(shade: int, side: int = 4) -> bytes:
    """A `side` by `side` RGB image, stored uncompressed so that its bytes are its size."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0)
    rows = (b"\0" + bytes([shade]) * (3 * side)) * side
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 0))
        + chunk(b"IEND", b"")
    )
