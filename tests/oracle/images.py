"""Image bytes built with the standard library, so a scenario can run on either side of the
differential (the candidate has no Pillow): small valid files, DPI variants and damaged files."""

from __future__ import annotations

import struct
import zlib


def png(width=3, height=2, phys=None, extra=b""):
    """A valid RGB PNG; `phys` is (x, y, unit) for a pHYs chunk."""

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + b"\x10\x20\x30" * width for _ in range(height))
    parts = [
        b"\x89PNG\r\n\x1a\n",
        chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)),
    ]
    if phys is not None:
        parts.append(chunk(b"pHYs", struct.pack(">IIB", *phys)))
    parts += [extra, chunk(b"IDAT", zlib.compress(rows)), chunk(b"IEND", b"")]
    return b"".join(parts)


def png_header(width, height):
    """What opening a PNG reads (signature, IHDR, an empty IDAT), without building a raster."""

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    return b"".join(
        [
            b"\x89PNG\r\n\x1a\n",
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)),
            chunk(b"IDAT", zlib.compress(b"")),
            chunk(b"IEND", b""),
        ]
    )


def bmp(width=2, height=2, ppm=(0, 0)):
    """A 24-bit BMP; `ppm` is pixels per metre on each axis."""
    row = (b"\x01\x02\x03" * width).ljust((width * 3 + 3) // 4 * 4, b"\x00")
    pixels = row * height
    header = struct.pack(
        "<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(pixels), ppm[0], ppm[1], 0, 0
    )
    return (
        b"BM"
        + struct.pack("<IHHI", 14 + 40 + len(pixels), 0, 0, 14 + 40)
        + header
        + pixels
    )


def gif(width=2, height=3):
    return (
        b"GIF89a"
        + struct.pack("<HHBBB", width, height, 0x80, 0, 0)
        + b"\x00\x00\x00\xff\xff\xff"
        + b"\x2c"
        + struct.pack("<HHHHB", 0, 0, width, height, 0)
        + b"\x02\x02\x44\x01\x00"
        + b"\x3b"
    )


def jpeg(width=4, height=3, jfif=(1, 1, 72, 72), exif=None):
    """JPEG headers up to the scan; `jfif` is (version minor, unit, xdensity, ydensity) or None."""
    out = b"\xff\xd8"
    if jfif is not None:
        _, unit, xd, yd = jfif
        out += (
            b"\xff\xe0"
            + struct.pack(">H", 16)
            + b"JFIF\x00\x01\x01"
            + struct.pack(">BHHBB", unit, xd, yd, 0, 0)
        )
    if exif is not None:
        out += b"\xff\xe1" + struct.pack(">H", 2 + len(exif)) + exif
    out += (
        b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    )
    out += (
        b"\xff\xda" + struct.pack(">HB", 8, 1) + b"\x01\x00\x00\x3f\x00" + b"\x00\x00"
    )
    return out + b"\xff\xd9"


def tiff(width=2, height=2, dpi=None, big_endian=False):
    """A one-strip 8-bit greyscale TIFF; `dpi` is (x, y) written as RATIONALs in inches."""
    e = ">" if big_endian else "<"
    entries = [
        (256, 3, 1, width),
        (257, 3, 1, height),
        (258, 3, 1, 8),
        (259, 3, 1, 1),
        (262, 3, 1, 1),
        (273, 4, 1, 0),
        (277, 3, 1, 1),
        (278, 3, 1, height),
        (279, 4, 1, width * height),
    ]
    if dpi is not None:
        entries += [(282, 5, 1, 0), (283, 5, 1, 0), (296, 3, 1, 2)]
    entries.sort()
    count = len(entries)
    ifd_size = 2 + 12 * count + 4
    data_at = 8 + ifd_size
    strip = bytes(range(width * height))
    extra = b""
    fixed = []
    for tag, kind, n, value in entries:
        if tag == 273:
            value = data_at + len(extra)
        if tag in (282, 283) and dpi is not None:
            value = data_at + width * height + len(extra)
            extra += struct.pack(e + "II", dpi[0 if tag == 282 else 1], 1)
        fixed.append((tag, kind, n, value))
    ifd = struct.pack(e + "H", count)
    for tag, kind, n, value in fixed:
        packed = (
            struct.pack(e + "I", value)
            if kind != 3
            else struct.pack(e + "H", value) + b"\x00\x00"
        )
        ifd += struct.pack(e + "HHI", tag, kind, n) + packed
    ifd += struct.pack(e + "I", 0)
    header = (b"MM\x00\x2a" if big_endian else b"II\x2a\x00") + struct.pack(e + "I", 8)
    return header + ifd + strip + extra


def wmf(width=100, height=50):
    """A placeable WMF header (APM) with a bounding box and 1440 units per inch."""
    placeable = struct.pack(
        "<IHhhhhHIH", 0x9AC6CDD7, 0, 0, 0, width, height, 1440, 0, 0
    )
    return placeable + struct.pack("<HHHIHIH", 1, 9, 0x300, 9, 0, 0, 0)


def ppm(width=2, height=1):
    return b"P6\n%d %d\n255\n" % (width, height) + b"\x01\x02\x03" * (width * height)


def ico():
    return (
        b"\x00\x00\x01\x00\x01\x00"
        + bytes([1, 1, 0, 0, 1, 0, 24, 0])
        + struct.pack("<II", 40, 22)
        + bmp_dib()
    )


def bmp_dib(width=1, height=2):
    return (
        struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, 8, 0, 0, 0, 0)
        + b"\x01\x02\x03\x00\x01\x02\x03\x00"
    )


def webp():
    chunk = b"VP8L" + struct.pack("<I", 5) + b"\x2f\x00\x00\x00\x00" + b"\x00"
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk
