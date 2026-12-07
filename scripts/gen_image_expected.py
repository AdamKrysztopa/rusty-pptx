"""Record what Pillow 13.0.0 and python-pptx 1.0.2 do with images, for the Rust image probe to match.

Usage: uv run python scripts/gen_image_expected.py [--check]

Writes tests/corpus/image_expected.json. Every case is evaluated in a fresh subprocess so that Pillow's
plugin registry has the order a first `Image.open(BytesIO)` produces, which decides between formats.
"""

from __future__ import annotations

import io
import json
import random
import re
import struct
import subprocess
import sys
import warnings
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests/corpus/image_expected.json"
IMAGE_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".bmp",
    ".tif",
    ".tiff",
    ".wmf",
    ".emf",
}
CONTAINER_SUFFIXES = {".pptx", ".pptm", ".docx", ".xlsx"}
FILE_ROOTS = [
    "features/steps/test_files",
    "tests/corpus",
    "tests/test_files",
    "crates/rusty-pptx-core/templates",
]

TAIL_PREFIXES = ("webp", "ico", "avif")
APPROX_GROUPS = {"webp", "avif", "ico"}
EXACT_GROUPS = {
    "bmp",
    "dib",
    "gif",
    "jpeg",
    "mpo",
    "png",
    "tiff",
    "wmf",
    "emf",
    "ppm",
    "pcx",
    "tga",
    "sgi",
    "qoi",
    "msp",
    "dds",
    "xbm",
    "psd",
    "sun",
    "garbage",
    "corpus",
    "blp",
    "bufr",
    "cur",
    "dcx",
    "eps",
    "fits",
    "fli",
    "ftex",
    "gbr",
    "grib",
    "hdf5",
    "icns",
    "im",
    "imt",
    "iptc",
    "jpeg2000",
    "mcidas",
    "mpeg",
    "pcd",
    "pixar",
    "spider",
    "xpm",
    "xvthumb",
}


def oracle(blob: bytes, filename: str | None = None) -> dict:
    from PIL import Image as PILImage  # noqa: F401  (registry state is the point)
    from pptx.parts.image import Image

    def run(fn):
        try:
            return {"ok": fn()}
        except BaseException as exc:  # noqa: BLE001
            return {
                "error": {
                    "type": type(exc).__name__,
                    "message": re.sub(r"0x[0-9a-f]+", "0x0", str(exc)),
                }
            }

    image = Image.from_blob(blob, filename)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        props = run(lambda: image._pil_props)
    out: dict = {
        "bomb_warning": any(
            "decompression bomb" in str(w.message).lower() for w in caught
        )
    }
    if "error" in props:
        out["open_error"] = props["error"]
    else:
        fmt, size, dpi = props["ok"]
        out["format"] = fmt
        out["size"] = list(size)
        out["raw_dpi"] = repr(dpi)
        out["raw_dpi_types"] = type_names(dpi)
    out["ext"] = run(lambda: image.ext)
    out["content_type"] = run(lambda: image.content_type)
    out["dpi"] = run(lambda: list(image.dpi))
    out["pptx_size"] = run(lambda: list(image.size))
    return out


def type_names(value):
    if isinstance(value, tuple):
        return [type_names(v) for v in value]
    return type(value).__name__


def worker() -> None:
    cases = json.load(sys.stdin)
    results = []
    for case in cases:
        blob = bytes.fromhex(case["hex"])
        results.append(oracle(blob, case.get("filename")))
    json.dump(results, sys.stdout)


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data))
    )


def png_with_chunk(png: bytes, chunk: bytes, before: bytes = b"IDAT") -> bytes:
    pos = png.index(before) - 4
    return png[:pos] + chunk + png[pos:]


def png_without(png: bytes, kind: bytes) -> bytes:
    out, pos = png[:8], 8
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos : pos + 4])
        end = pos + 12 + length
        if png[pos + 4 : pos + 8] != kind:
            out += png[pos:end]
        pos = end
    return out


def ifd_blob(
    entries: dict[int, tuple[int, list]],
    big: bool,
    *,
    pixel: bytes = b"",
    strip_tag: int | None = None,
) -> bytes:
    """A TIFF stream: header, optional pixel data, one IFD. `entries` maps tag -> (type, values)."""
    e = ">" if big else "<"
    fmt = {
        1: "B",
        2: "c",
        3: "H",
        4: "L",
        6: "b",
        8: "h",
        9: "l",
        11: "f",
        12: "d",
        7: "B",
    }
    data_start = 8 + len(pixel)
    ifd_offset = data_start
    body = struct.pack(e + "H", len(entries))
    extra_at = ifd_offset + 2 + 12 * len(entries) + 4
    extra = b""
    for tag, (typ, values) in sorted(entries.items()):
        if typ == 2:
            raw = (
                values[0]
                if isinstance(values[0], bytes)
                else values[0].encode("latin-1")
            )
            count = len(raw)
        elif typ == 7:
            raw = bytes(values)
            count = len(raw)
        elif typ in (5, 10):
            f = "L" if typ == 5 else "l"
            raw = b"".join(struct.pack(e + f + f, n, d) for n, d in values)
            count = len(values)
        else:
            raw = b"".join(struct.pack(e + fmt[typ], v) for v in values)
            count = len(values)
        if tag == strip_tag:
            raw = struct.pack(e + "L", 8)
            count = 1
        if len(raw) <= 4:
            field = raw.ljust(4, b"\0")
        else:
            field = struct.pack(e + "L", extra_at + len(extra))
            extra += raw + (b"\0" if len(raw) % 2 else b"")
        body += struct.pack(e + "HHL", tag, typ, count) + field
    body += struct.pack(e + "L", 0)
    header = (b"MM\x00\x2a" if big else b"II\x2a\x00") + struct.pack(
        e + "L", ifd_offset
    )
    return header + pixel + body + extra


def tiff(
    big: bool,
    w: int = 3,
    h: int = 2,
    *,
    xres=(72, 1),
    yres=(72, 1),
    unit: int | None = 2,
    extra=None,
    drop=(),
) -> bytes:
    pixel = bytes(range(w * h))
    entries: dict[int, tuple[int, list]] = {
        256: (4, [w]),
        257: (4, [h]),
        258: (3, [8]),
        259: (3, [1]),
        262: (3, [1]),
        273: (4, [8]),
        277: (3, [1]),
        278: (4, [h]),
        279: (4, [len(pixel)]),
    }
    if xres is not None:
        entries[282] = (5, [xres])
    if yres is not None:
        entries[283] = (5, [yres])
    if unit is not None:
        entries[296] = (3, [unit])
    entries.update(extra or {})
    for tag in drop:
        entries.pop(tag, None)
    return ifd_blob(entries, big, pixel=pixel, strip_tag=273)


def exif_block(entries: dict[int, tuple[int, list]], big: bool = False) -> bytes:
    return b"Exif\0\0" + ifd_blob(entries, big)


def jpeg_segments(jpeg: bytes) -> list[tuple[int, bytes]]:
    out, pos = [], 2
    while pos < len(jpeg):
        assert jpeg[pos] == 0xFF
        marker = jpeg[pos + 1]
        if marker == 0xDA:
            out.append((marker, jpeg[pos:]))
            break
        (length,) = struct.unpack(">H", jpeg[pos + 2 : pos + 4])
        out.append((marker, jpeg[pos : pos + 2 + length]))
        pos += 2 + length
    return out


def jpeg_rebuild(
    jpeg: bytes,
    *,
    drop_app0=False,
    app0: bytes | None = None,
    app1: list[bytes] = (),
    app2: list[bytes] = (),
) -> bytes:
    segments = jpeg_segments(jpeg)
    head = jpeg[:2]
    body = b""
    for marker, seg in segments:
        if marker == 0xE0 and (drop_app0 or app0 is not None):
            continue
        body += seg
    new = b""
    if app0 is not None:
        new += b"\xff\xe0" + struct.pack(">H", len(app0) + 2) + app0
    for payload in app1:
        new += b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    for payload in app2:
        new += b"\xff\xe2" + struct.pack(">H", len(payload) + 2) + payload
    return head + new + body


def jfif(unit: int, x: int, y: int) -> bytes:
    return b"JFIF\0" + bytes([1, 1, unit]) + struct.pack(">HH", x, y) + b"\0\0"


def bmp_file(
    header_size: int = 40,
    w: int = 3,
    h: int = 2,
    bits: int = 24,
    *,
    ppm=(2835, 2835),
    compression=0,
    colors=0,
    flip=False,
    masks=None,
) -> bytes:
    if header_size == 12:
        dib = struct.pack("<IHHHH", 12, w, h, 1, bits)
    else:
        dib = struct.pack(
            "<IiiHHIIIIII",
            header_size,
            w,
            -h if flip else h,
            1,
            bits,
            compression,
            0,
            ppm[0],
            ppm[1],
            colors,
            0,
        )
        dib += b"\0" * (header_size - 40)
        if masks is not None:
            dib = (
                dib[:40]
                + b"".join(struct.pack("<I", m) for m in masks)
                + dib[40 + 4 * len(masks) :]
            )
    palette = b"\0\0\0\0" * (min(colors or 2**bits, 256) if bits <= 8 else 0)
    stride = ((w * bits + 31) // 32) * 4
    pixels = b"\x80" * (stride * h)
    offset = 14 + len(dib) + len(palette)
    return (
        b"BM"
        + struct.pack("<IHHI", offset + len(pixels), 0, 0, offset)
        + dib
        + palette
        + pixels
    )


def wmf_placeable(inch: int, bbox=(0, 0, 100, 50), sanity=True) -> bytes:
    head = b"\xd7\xcd\xc6\x9a\x00\x00" + struct.pack("<hhhhHIH", *bbox, inch, 0, 0)
    std = b"\x01\x00\x09\x00" + b"\0" * 18
    return head + (std if sanity else b"\0" * 22)


def emf(bounds=(0, 0, 99, 49), frame=(0, 0, 2646, 1323)) -> bytes:
    body = struct.pack("<ii4i4i", 1, 88, *bounds, *frame)
    return body + b" EMF" + b"\0" * 44


def sample_images():
    from PIL import Image

    out = {}

    def save(name, group, fmt, mode="RGB", size=(4, 3), **kw):
        try:
            im = Image.new(mode, size, "red" if mode in ("RGB", "RGBA") else 1)
            buf = io.BytesIO()
            im.save(buf, fmt, **kw)
            out[name] = (group, buf.getvalue())
        except Exception as exc:  # noqa: BLE001
            print(f"skip {name}: {type(exc).__name__}: {exc}", file=sys.stderr)

    for mode in ("1", "L", "LA", "P", "RGB", "RGBA", "CMYK", "I;16"):
        save(f"png-{mode}", "png", "PNG", mode)
        save(f"tiff-{mode}", "tiff", "TIFF", mode)
        save(f"bmp-{mode}", "bmp", "BMP", mode)
        save(f"gif-{mode}", "gif", "GIF", mode)
        save(f"jpeg-{mode}", "jpeg", "JPEG", mode)
    for dpi in [
        (72, 72),
        (96, 96),
        (300, 150),
        (0, 0),
        (1, 1),
        (2048, 2048),
        (2049, 2049),
        (10000, 10000),
        (72.5, 72.5),
        (150.5, 299.5),
        (71.5, 72.5),
    ]:
        for fmt, group in (
            ("PNG", "png"),
            ("JPEG", "jpeg"),
            ("TIFF", "tiff"),
            ("BMP", "bmp"),
        ):
            save(f"{group}-dpi-{dpi[0]}x{dpi[1]}", group, fmt, dpi=dpi)
    save("png-interlaced", "png", "PNG", interlace=True)
    save("png-text", "png", "PNG", pnginfo=_pnginfo())
    save(
        "gif-anim",
        "gif",
        "GIF",
        save_all=True,
        append_images=[Image.new("RGB", (4, 3), "blue")],
    )
    save(
        "png-apng",
        "png",
        "PNG",
        save_all=True,
        append_images=[Image.new("RGB", (4, 3), "blue")],
    )
    save("tiff-lzw", "tiff", "TIFF", compression="tiff_lzw")
    save("tiff-packbits", "tiff", "TIFF", compression="packbits")
    save("tiff-deflate", "tiff", "TIFF", compression="tiff_adobe_deflate")
    save("tiff-jpeg", "tiff", "TIFF", compression="jpeg")
    save(
        "tiff-multipage",
        "tiff",
        "TIFF",
        save_all=True,
        append_images=[Image.new("RGB", (4, 3), "blue")],
    )
    save("tiff-bigtiff", "tiff", "TIFF", big_tiff=True)
    save("tiff-dpi-cm", "tiff", "TIFF", dpi=(100, 100), resolution_unit=3)
    save("tiff-dpi-none", "tiff", "TIFF", dpi=(100, 100), resolution_unit=1)
    save("jpeg-progressive", "jpeg", "JPEG", progressive=True)
    save("jpeg-exif", "jpeg", "JPEG", exif=_exif())
    save("jpeg-icc", "jpeg", "JPEG", icc_profile=b"ICC" * 20)
    save("jpeg-comment", "jpeg", "JPEG", comment=b"hello")
    save(
        "mpo",
        "mpo",
        "MPO",
        save_all=True,
        append_images=[Image.new("RGB", (4, 3), "blue")],
    )
    for fmt, group, mode in (
        ("WEBP", "webp", "RGB"),
        ("WEBP", "webp", "RGBA"),
        ("ICO", "ico", "RGBA"),
        ("PPM", "ppm", "RGB"),
        ("PPM", "ppm", "L"),
        ("PPM", "ppm", "1"),
        ("PCX", "pcx", "RGB"),
        ("PCX", "pcx", "L"),
        ("PCX", "pcx", "1"),
        ("TGA", "tga", "RGB"),
        ("TGA", "tga", "RGBA"),
        ("TGA", "tga", "L"),
        ("SGI", "sgi", "RGB"),
        ("SGI", "sgi", "L"),
        ("QOI", "qoi", "RGB"),
        ("QOI", "qoi", "RGBA"),
        ("MSP", "msp", "1"),
        ("XBM", "xbm", "1"),
        ("DDS", "dds", "RGBA"),
        ("DDS", "dds", "RGB"),
        ("ICNS", "icns", "RGBA"),
        ("JPEG2000", "jpeg2000", "RGB"),
        ("AVIF", "avif", "RGB"),
        ("EPS", "eps", "RGB"),
        ("IM", "im", "RGB"),
        ("SPIDER", "spider", "F"),
        ("BLP", "blp", "P"),
        ("IM", "im", "L"),
        ("IM", "im", "RGBA"),
        ("EPS", "eps", "L"),
        ("EPS", "eps", "CMYK"),
        ("JPEG2000", "jpeg2000", "L"),
        ("JPEG2000", "jpeg2000", "RGBA"),
        ("DIB", "dib", "RGB"),
    ):
        save(
            f"{group}-{fmt.lower()}-{mode}",
            group,
            fmt,
            mode,
            **({"size": (16, 16)} if fmt == "ICO" else {}),
        )
    save("webp-lossless", "webp", "WEBP", lossless=True)
    save(
        "webp-anim",
        "webp",
        "WEBP",
        save_all=True,
        append_images=[Image.new("RGB", (4, 3), "blue")],
    )
    save(
        "jp2",
        "jpeg2000",
        "JPEG2000",
        quality_mode="rates",
        quality_layers=[10],
        no_jp2=False,
    )
    save("j2k-nojp2", "jpeg2000", "JPEG2000", no_jp2=True)
    out["psd"] = ("psd", _psd())
    return out


def _pnginfo():
    from PIL import PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "plain")
    info.add_text("dpi", "300")
    info.add_itxt("Description", "zażółć", lang="pl", tkey="opis")
    info.add_text("Long", "x" * 100, zip=True)
    return info


def _exif():
    from PIL import Image

    exif = Image.Exif()
    exif[0x011A] = 300.0
    exif[0x011B] = 300.0
    exif[0x0128] = 2
    return exif


def _psd() -> bytes:
    header = b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, 2, 4, 8, 3)
    return header + struct.pack(">III", 0, 0, 0)


def variants(samples):
    out = {}
    png = samples["png-RGB"][1]
    for name, unit, px, py in [
        ("m72", 1, 2835, 2835),
        ("m0", 1, 0, 0),
        ("m-asym", 1, 3780, 1890),
        ("unknown", 0, 1, 1),
        ("unit2", 2, 5, 5),
        ("unit255", 255, 2835, 2835),
        ("m-huge", 1, 0xFFFFFFFF, 0xFFFFFFFF),
        ("m-half", 1, 2000, 4000),
    ]:
        out[f"png-phys-{name}"] = (
            "png",
            png_with_chunk(png, png_chunk(b"pHYs", struct.pack(">IIB", px, py, unit))),
        )
    out["png-phys-short"] = ("png", png_with_chunk(png, png_chunk(b"pHYs", b"\0" * 8)))
    out["png-phys-twice"] = (
        "png",
        png_with_chunk(
            png_with_chunk(png, png_chunk(b"pHYs", struct.pack(">IIB", 2835, 2835, 1))),
            png_chunk(b"pHYs", struct.pack(">IIB", 3780, 3780, 1)),
        ),
    )
    out["png-phys-then-text-dpi"] = (
        "png",
        png_with_chunk(
            png_with_chunk(png, png_chunk(b"pHYs", struct.pack(">IIB", 2835, 2835, 1))),
            png_chunk(b"tEXt", b"dpi\0" + b"96"),
        ),
    )
    out["png-bad-crc"] = (
        "png",
        png_with_chunk(png, png_chunk(b"tEXt", b"a\0b")[:-1] + b"\0"),
    )
    out["png-unknown-chunk"] = (
        "png",
        png_with_chunk(png, png_chunk(b"zzZz", b"private")),
    )
    out["png-short-ihdr"] = ("png", png[:8] + png_chunk(b"IHDR", b"\0" * 8))
    out["png-bad-filter"] = (
        "png",
        png[:8]
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 3, 8, 2, 0, 1, 0))
        + png_chunk(b"IEND", b""),
    )
    out["png-bad-depth"] = (
        "png",
        png[:8]
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 3, 7, 2, 0, 0, 0))
        + png_chunk(b"IEND", b""),
    )
    out["png-zero-size"] = (
        "png",
        png[:8]
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 0, 3, 8, 2, 0, 0, 0))
        + png_chunk(b"IEND", b""),
    )
    out["png-bomb-warn"] = (
        "png",
        png[:8]
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 10000, 10000, 8, 2, 0, 0, 0))
        + png_chunk(b"IEND", b""),
    )
    out["png-bomb-error"] = (
        "png",
        png[:8]
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 20000, 10000, 8, 2, 0, 0, 0))
        + png_chunk(b"IEND", b""),
    )
    out["png-ztxt-bad-method"] = (
        "png",
        png_with_chunk(png, png_chunk(b"zTXt", b"k\0\x01" + zlib.compress(b"v"))),
    )
    out["png-ztxt-bomb"] = (
        "png",
        png_with_chunk(
            png, png_chunk(b"zTXt", b"k\0\0" + zlib.compress(b"\0" * 2_000_000))
        ),
    )
    out["png-ztxt-garbage"] = (
        "png",
        png_with_chunk(png, png_chunk(b"zTXt", b"k\0\0garbage")),
    )
    out["png-iccp-bad"] = ("png", png_with_chunk(png, png_chunk(b"iCCP", b"p\0\x07xx")))
    out["png-iccp-empty"] = ("png", png_with_chunk(png, png_chunk(b"iCCP", b"")))
    out["png-gamma-short"] = ("png", png_with_chunk(png, png_chunk(b"gAMA", b"\0\0")))
    out["png-trns-short"] = ("png", png_with_chunk(png, png_chunk(b"tRNS", b"\0")))
    out["png-no-idat"] = ("png", png[: png.index(b"IDAT") - 4])
    out["png-actl-bad"] = (
        "png",
        png_with_chunk(png, png_chunk(b"acTL", b"\0\0\0\0\0\0\0\0")),
    )
    out["png-fctl-bad-seq"] = (
        "png",
        png_with_chunk(
            png,
            png_chunk(b"fcTL", struct.pack(">IIIIIHHBB", 5, 4, 3, 0, 0, 1, 1, 0, 0)),
        ),
    )
    out["png-eof-before-idat"] = (
        "png",
        png[:8] + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 3, 8, 2, 0, 0, 0)),
    )

    jpeg = samples["jpeg-RGB"][1]
    for unit in (0, 1, 2, 3, 255):
        for x, y in (
            (72, 72),
            (300, 150),
            (0, 0),
            (1, 1),
            (2048, 2048),
            (2049, 2049),
            (65535, 65535),
            (118, 118),
            (28, 56),
        ):
            out[f"jpeg-jfif-u{unit}-{x}x{y}"] = (
                "jpeg",
                jpeg_rebuild(jpeg, app0=jfif(unit, x, y)),
            )
    out["jpeg-no-jfif"] = ("jpeg", jpeg_rebuild(jpeg, drop_app0=True))
    out["jpeg-jfif-short"] = ("jpeg", jpeg_rebuild(jpeg, app0=b"JFIF\0\x01\x01"))
    out["jpeg-jfif-tiny"] = ("jpeg", jpeg_rebuild(jpeg, app0=b"JFIF\0\x01"))
    out["jpeg-jfif-unit-only"] = (
        "jpeg",
        jpeg_rebuild(jpeg, app0=b"JFIF\0\x01\x01\x01"),
    )
    for big in (False, True):
        endian = "mm" if big else "ii"
        for unit in (None, 1, 2, 3, 4):
            for xres, yres in (
                ((72, 1), (72, 1)),
                ((300, 1), (300, 1)),
                ((300, 1), (150, 1)),
                ((0, 1), (0, 1)),
                ((72, 0), (72, 0)),
                ((0, 0), (1, 1)),
                ((5000, 2), (5000, 2)),
                ((118, 1), (118, 1)),
                ((1, 72), (1, 72)),
                ((4294967295, 1), (4294967295, 1)),
                ((1000000, 3), (1000000, 3)),
            ):
                entries = {282: (5, [xres]), 283: (5, [yres])}
                if unit is not None:
                    entries[296] = (3, [unit])
                name = f"jpeg-exif-{endian}-u{unit}-{xres[0]}_{xres[1]}x{yres[0]}_{yres[1]}"
                out[name] = (
                    "jpeg",
                    jpeg_rebuild(jpeg, drop_app0=True, app1=[exif_block(entries, big)]),
                )
        for label, entries in {
            "xres-short": {282: (3, [72]), 296: (3, [2])},
            "xres-long": {282: (4, [96]), 296: (3, [3])},
            "xres-double": {282: (12, [96.0]), 296: (3, [2])},
            "xres-double-nan": {282: (12, [float("nan")]), 296: (3, [2])},
            "xres-double-inf": {282: (12, [float("inf")]), 296: (3, [3])},
            "xres-ascii": {282: (2, ["72"]), 296: (3, [2])},
            "xres-ascii-1": {282: (2, ["7"]), 296: (3, [2])},
            "xres-ascii-x": {282: (2, ["x"]), 296: (3, [2])},
            "xres-ascii-empty": {282: (2, [""]), 296: (3, [2])},
            "xres-bytes": {282: (7, [72, 2]), 296: (3, [2])},
            "xres-bytes-1": {282: (7, [72]), 296: (3, [2])},
            "xres-bytes-zero": {282: (7, [72, 0]), 296: (3, [2])},
            "xres-two-rationals": {282: (5, [(144, 1), (2, 1)]), 296: (3, [2])},
            "unit-two-shorts": {282: (5, [(72, 1)]), 296: (3, [3, 2])},
            "unit-rational": {282: (5, [(72, 1)]), 296: (5, [(3, 1)])},
            "no-xres": {296: (3, [2])},
            "only-xres": {282: (5, [(72, 1)])},
        }.items():
            out[f"jpeg-exif-{endian}-{label}"] = (
                "jpeg",
                jpeg_rebuild(jpeg, drop_app0=True, app1=[exif_block(entries, big)]),
            )
    exif_ok = exif_block({282: (5, [(200, 1)]), 296: (3, [2])})
    out["jpeg-jfif0-and-exif"] = (
        "jpeg",
        jpeg_rebuild(jpeg, app0=jfif(0, 1, 1), app1=[exif_ok]),
    )
    out["jpeg-jfif1-and-exif"] = (
        "jpeg",
        jpeg_rebuild(jpeg, app0=jfif(1, 96, 96), app1=[exif_ok]),
    )
    out["jpeg-exif-twice"] = (
        "jpeg",
        jpeg_rebuild(jpeg, drop_app0=True, app1=[exif_ok, b"Exif\0\0" + b"\0" * 4]),
    )
    out["jpeg-exif-empty"] = (
        "jpeg",
        jpeg_rebuild(jpeg, drop_app0=True, app1=[b"Exif\0\0"]),
    )
    out["jpeg-exif-badhead"] = (
        "jpeg",
        jpeg_rebuild(jpeg, drop_app0=True, app1=[b"Exif\0\0garbage!"]),
    )
    out["jpeg-exif-shorthead"] = (
        "jpeg",
        jpeg_rebuild(jpeg, drop_app0=True, app1=[b"Exif\0\0II*\0"]),
    )
    out["jpeg-exif-double-prefix"] = (
        "jpeg",
        jpeg_rebuild(jpeg, drop_app0=True, app1=[b"Exif\0\0" + exif_ok]),
    )
    out["jpeg-exif-truncated-ifd"] = (
        "jpeg",
        jpeg_rebuild(jpeg, drop_app0=True, app1=[exif_ok[:-10]]),
    )
    out["jpeg-exif-bigtiff"] = (
        "jpeg",
        jpeg_rebuild(
            jpeg, drop_app0=True, app1=[b"Exif\0\0II+\0\x08\0\0\0" + b"\0" * 8]
        ),
    )
    out["jpeg-xmp"] = (
        "jpeg",
        jpeg_rebuild(jpeg, app1=[b"http://ns.adobe.com/xap/1.0/\0<x:xmpmeta/>"]),
    )
    out["jpeg-adobe-short"] = (
        "jpeg",
        jpeg_rebuild(jpeg, app1=[])[:2]
        + b"\xff\xee\x00\x05Ado"
        + jpeg_rebuild(jpeg, app1=[])[2:],
    )
    out["jpeg-adobe"] = (
        "jpeg",
        jpeg_rebuild(jpeg)[:2]
        + b"\xff\xee\x00\x0eAdobe\0\x64\0\0\0\0\0"
        + jpeg_rebuild(jpeg)[2:],
    )
    out["jpeg-photoshop"] = (
        "jpeg",
        jpeg_rebuild(jpeg)[:2]
        + b"\xff\xed\x00\x1e"
        + b"Photoshop 3.0\0"
        + b"8BIM\x03\xed\x00\x00\x00\x00\x00\x10"
        + b"\0" * 12
        + jpeg_rebuild(jpeg)[2:],
    )
    out["jpeg-photoshop-trunc-name"] = (
        "jpeg",
        jpeg_rebuild(jpeg)[:2]
        + b"\xff\xed\x00\x16"
        + b"Photoshop 3.0\0"
        + b"8BIM\x03\xed"
        + jpeg_rebuild(jpeg)[2:],
    )
    out["jpeg-icc-short"] = ("jpeg", jpeg_rebuild(jpeg, app2=[b"ICC_PROFILE\0"]))
    out["jpeg-icc-two"] = (
        "jpeg",
        jpeg_rebuild(
            jpeg, app2=[b"ICC_PROFILE\0\x02\x02xx", b"ICC_PROFILE\0\x01\x02yy"]
        ),
    )
    mpf = lambda quant, entry_attr=0: (
        b"MPF\0II*\0\x08\0\0\0"
        + ifd_blob(
            {
                0xB000: (7, list(b"0100")),
                0xB001: (4, [quant]),
                0xB002: (
                    7,
                    list(
                        struct.pack("<LLLHH", 0x030000 | entry_attr, 100, 0, 0, 0)
                        * max(quant, 0)
                    ),
                ),
            },
            False,
        )[8:]
    )
    for name, payload in {
        "mpf-2": mpf(2),
        "mpf-1": mpf(1),
        "mpf-badfmt": mpf(2, 0x01000000),
        "mpf-junk": b"MPF\0junkjunk",
    }.items():
        out[f"jpeg-{name}"] = ("jpeg", jpeg_rebuild(jpeg, app2=[payload]))
    out["jpeg-mpf-hdr"] = (
        "jpeg",
        jpeg_rebuild(jpeg, app1=[b'xx hdrgm:Version="1.0"'], app2=[mpf(2)]),
    )
    body = jpeg_segments(jpeg)
    sof = next(s for m, s in body if m == 0xC0)
    sof_bad_bits = sof[:4] + b"\x0c" + sof[5:]
    out["jpeg-sof-12bit"] = ("jpeg", jpeg.replace(sof, sof_bad_bits))
    out["jpeg-sof-2layers"] = ("jpeg", jpeg.replace(sof, sof[:9] + b"\x02" + sof[10:]))
    out["jpeg-junk-between"] = ("jpeg", jpeg[:2] + b"\x00\x00" + jpeg[2:])
    out["jpeg-bad-marker"] = ("jpeg", jpeg[:2] + b"\xff\x01" + jpeg[2:])
    out["jpeg-only-soi"] = ("jpeg", b"\xff\xd8\xff")
    out["jpeg-ffff-pad"] = ("jpeg", jpeg[:2] + b"\xff\xff\xff" + jpeg[2:])

    for big in (False, True):
        endian = "mm" if big else "ii"
        for unit in (None, 1, 2, 3, 4):
            for xres, yres in (
                ((72, 1), (72, 1)),
                ((300, 1), (150, 1)),
                ((0, 1), (0, 1)),
                ((72, 0), (72, 0)),
                ((5000, 2), (5000, 3)),
                ((1, 72), (1, 72)),
                ((118, 1), (118, 1)),
                ((2540, 10), (2540, 10)),
            ):
                out[
                    f"tiff-{endian}-u{unit}-{xres[0]}_{xres[1]}x{yres[0]}_{yres[1]}"
                ] = ("tiff", tiff(big, xres=xres, yres=yres, unit=unit))
        out[f"tiff-{endian}-no-res"] = (
            "tiff",
            tiff(big, xres=None, yres=None, unit=None),
        )
        out[f"tiff-{endian}-only-xres"] = ("tiff", tiff(big, yres=None))
        out[f"tiff-{endian}-orient6"] = ("tiff", tiff(big, 3, 2, extra={274: (3, [6])}))
        out[f"tiff-{endian}-orient-bad"] = (
            "tiff",
            tiff(big, 3, 2, extra={274: (3, [9])}),
        )
        out[f"tiff-{endian}-no-width"] = ("tiff", tiff(big, drop=(256,)))
        out[f"tiff-{endian}-width-rational"] = (
            "tiff",
            tiff(big, extra={256: (5, [(3, 1)])}),
        )
        out[f"tiff-{endian}-width-short"] = ("tiff", tiff(big, extra={256: (3, [3])}))
        out[f"tiff-{endian}-zero-width"] = ("tiff", tiff(big, 0, 2))
        out[f"tiff-{endian}-no-strips"] = ("tiff", tiff(big, drop=(273,)))
        out[f"tiff-{endian}-tiled"] = (
            "tiff",
            tiff(
                big,
                drop=(273, 278, 279),
                extra={322: (3, [3]), 323: (3, [2]), 324: (4, [8]), 325: (4, [6])},
            ),
        )
        out[f"tiff-{endian}-tiled-bad"] = (
            "tiff",
            tiff(big, drop=(273, 278, 279), extra={324: (4, [8])}),
        )
        out[f"tiff-{endian}-rgb"] = (
            "tiff",
            tiff(big, extra={258: (3, [8, 8, 8]), 262: (3, [2]), 277: (3, [3])}),
        )
        out[f"tiff-{endian}-rgb-1bps"] = (
            "tiff",
            tiff(big, extra={258: (3, [8]), 262: (3, [2]), 277: (3, [3])}),
        )
        out[f"tiff-{endian}-bad-mode"] = ("tiff", tiff(big, extra={258: (3, [7])}))
        out[f"tiff-{endian}-spp-huge"] = ("tiff", tiff(big, extra={277: (3, [100])}))
        out[f"tiff-{endian}-palette-no-cmap"] = (
            "tiff",
            tiff(big, extra={262: (3, [3])}),
        )
        out[f"tiff-{endian}-palette"] = (
            "tiff",
            tiff(big, extra={262: (3, [3]), 320: (3, [0] * 768)}),
        )
        out[f"tiff-{endian}-compress-lzw"] = ("tiff", tiff(big, extra={259: (3, [5])}))
        out[f"tiff-{endian}-compress-unknown"] = (
            "tiff",
            tiff(big, extra={259: (3, [9999])}),
        )
        out[f"tiff-{endian}-fillorder2"] = ("tiff", tiff(big, extra={266: (3, [2])}))
        out[f"tiff-{endian}-fillorder2-lzw"] = (
            "tiff",
            tiff(big, extra={259: (3, [5]), 266: (3, [2])}),
        )
        out[f"tiff-{endian}-wmp"] = ("tiff", tiff(big, extra={0xBC01: (4, [1])}))
        out[f"tiff-{endian}-xres-ascii"] = (
            "tiff",
            tiff(big, extra={282: (2, ["72"]), 283: (2, ["72"])}),
        )
        out[f"tiff-{endian}-xres-ascii-cm"] = (
            "tiff",
            tiff(big, extra={282: (2, ["72"]), 283: (2, ["72"]), 296: (3, [3])}),
        )
        out[f"tiff-{endian}-xres-ascii-bad"] = (
            "tiff",
            tiff(big, extra={282: (2, ["abc"]), 283: (2, ["72"])}),
        )
        out[f"tiff-{endian}-xres-double"] = (
            "tiff",
            tiff(big, extra={282: (12, [150.0]), 283: (12, [200.0])}),
        )
        out[f"tiff-{endian}-xres-double-inf"] = (
            "tiff",
            tiff(big, extra={282: (12, [float("inf")]), 283: (12, [72.0])}),
        )
        out[f"tiff-{endian}-xres-short"] = (
            "tiff",
            tiff(big, extra={282: (3, [100]), 283: (3, [100])}),
        )
        out[f"tiff-{endian}-xres-two"] = (
            "tiff",
            tiff(big, extra={282: (5, [(100, 1), (50, 1)])}),
        )
        out[f"tiff-{endian}-unit-two"] = ("tiff", tiff(big, extra={296: (3, [3, 2])}))
        out[f"tiff-{endian}-dup-tag"] = ("tiff", tiff(big))
    out["tiff-bad-next"] = ("tiff", b"II*\0\xff\xff\xff\xff" + b"\0" * 4)
    out["tiff-next-zero"] = ("tiff", b"II*\0\0\0\0\0" + b"\0" * 4)
    out["tiff-next-huge"] = ("tiff", b"II*\0\0\0\0\x80" + b"\0" * 4)
    out["tiff-header-only"] = ("tiff", b"II*\0")
    out["tiff-header-8"] = ("tiff", b"II*\0\x08\0\0\0")
    out["tiff-bigtiff-header-only"] = (
        "tiff",
        b"II+\0\x08\0\0\0\0\0\0\0\x10\0\0\0\0\0\0\0",
    )
    out["tiff-bigtiff-short"] = ("tiff", b"II+\0\x08\0\0\0\0\0")

    for header in (12, 40, 52, 56, 64, 108, 124):
        for bits in (1, 4, 8, 16, 24, 32):
            out[f"bmp-h{header}-b{bits}"] = ("bmp", bmp_file(header, bits=bits))
    for ppm in (
        (2835, 2835),
        (0, 0),
        (3780, 1890),
        (1, 1),
        (0, 2835),
        (100000, 100000),
        (39, 39),
        (4294967295, 4294967295),
    ):
        out[f"bmp-ppm-{ppm[0]}x{ppm[1]}"] = ("bmp", bmp_file(40, ppm=ppm))
    out["bmp-flip"] = ("bmp", bmp_file(40, flip=True))
    out["bmp-rle8"] = ("bmp", bmp_file(40, bits=8, compression=1))
    out["bmp-rle4"] = ("bmp", bmp_file(40, bits=4, compression=2))
    out["bmp-jpeg-comp"] = ("bmp", bmp_file(40, compression=4))
    out["bmp-bitfields-32"] = (
        "bmp",
        bmp_file(40, bits=32, compression=3, masks=(0xFF0000, 0xFF00, 0xFF)),
    )
    out["bmp-bitfields-32-bad"] = (
        "bmp",
        bmp_file(108, bits=32, compression=3, masks=(1, 2, 4, 8)),
    )
    out["bmp-bitfields-16"] = (
        "bmp",
        bmp_file(108, bits=16, compression=3, masks=(0xF800, 0x7E0, 0x1F, 0)),
    )
    out["bmp-bitfields-8"] = (
        "bmp",
        bmp_file(108, bits=8, compression=3, masks=(0xF800, 0x7E0, 0x1F, 0)),
    )
    out["bmp-bits-2"] = ("bmp", bmp_file(40, bits=2))
    out["bmp-colors-huge"] = ("bmp", bmp_file(40, bits=8, colors=100000))
    out["bmp-header-20"] = (
        "bmp",
        bmp_file(40)[:14] + struct.pack("<I", 20) + b"\0" * 16,
    )
    out["bmp-header-huge"] = (
        "bmp",
        bmp_file(40)[:14] + struct.pack("<I", 2**31) + b"\0" * 16,
    )
    out["bmp-zero-width"] = ("bmp", bmp_file(40, 0, 2))
    out["dib-raw"] = ("dib", bmp_file(40)[14:])
    out["dib-raw-12"] = ("dib", bmp_file(12)[14:])

    gif = samples["gif-P"][1]
    out["gif-size-grow"] = (
        "gif",
        b"GIF89a"
        + struct.pack("<HH", 1, 1)
        + b"\x00\x00\x00"
        + b",\0\0\0\0"
        + struct.pack("<HH", 5, 4)
        + b"\x00\x02\x02\x44\x01\x00;",
    )
    out["gif-no-image"] = (
        "gif",
        b"GIF89a" + struct.pack("<HH", 4, 3) + b"\x00\x00\x00;",
    )
    out["gif-header-13"] = (
        "gif",
        b"GIF89a" + struct.pack("<HH", 4, 3) + b"\x00\x00\x00",
    )
    out["gif-header-6"] = ("gif", b"GIF89a")
    out["gif-zero-size"] = (
        "gif",
        b"GIF89a"
        + struct.pack("<HH", 0, 0)
        + b"\x00\x00\x00"
        + b",\0\0\0\0\0\0\0\0\x00\x02\x02\x44\x01\x00;",
    )
    out["gif-gct-identity"] = (
        "gif",
        b"GIF89a"
        + struct.pack("<HH", 2, 2)
        + b"\x80\x00\x00"
        + bytes([0, 0, 0, 1, 1, 1])
        + b",\0\0\0\0\2\0\2\0\x00\x02\x02\x44\x01\x00;",
    )
    out["gif-gct-short"] = (
        "gif",
        b"GIF89a" + struct.pack("<HH", 2, 2) + b"\x80\x00\x00" + bytes([0, 0, 0, 1]),
    )
    out["gif-gct-odd"] = (
        "gif",
        b"GIF89a" + struct.pack("<HH", 2, 2) + b"\x80\x00\x00" + bytes([0, 0, 0, 1, 1]),
    )
    out["gif-gce-dispose2"] = (
        "gif",
        b"GIF89a"
        + struct.pack("<HH", 4, 3)
        + b"\x00\x00\x00"
        + b"!\xf9\x04\x09\x00\x00\x01\x00"
        + b",\0\0\0\0\4\0\3\0\x00\x02\x02\x44\x01\x00;",
    )
    out["gif-gce-dispose2-huge"] = (
        "gif",
        b"GIF89a"
        + struct.pack("<HH", 4, 3)
        + b"\x00\x00\x00"
        + b"!\xf9\x04\x08\x00\x00\x00\x00"
        + b",\0\0\0\0\xff\xff\xff\xff\x00\x02\x02\x44\x01\x00;",
    )
    out["gif-gce-dispose3-trns"] = (
        "gif",
        b"GIF89a"
        + struct.pack("<HH", 4, 3)
        + b"\x00\x00\x00"
        + b"!\xf9\x04\x0d\x00\x00\x01\x00"
        + b",\0\0\0\0\4\0\3\0\x00\x02\x02\x44\x01\x00;",
    )
    out["gif-gce-short"] = (
        "gif",
        b"GIF89a" + struct.pack("<HH", 4, 3) + b"\x00\x00\x00" + b"!\xf9\x01\x01",
    )
    out["gif-comment"] = (
        "gif",
        b"GIF89a"
        + struct.pack("<HH", 4, 3)
        + b"\x00\x00\x00"
        + b"!\xfe\x03abc\x00"
        + b",\0\0\0\0\4\0\3\0\x00\x02\x02\x44\x01\x00;",
    )
    out["gif-netscape"] = (
        "gif",
        b"GIF89a"
        + struct.pack("<HH", 4, 3)
        + b"\x00\x00\x00"
        + b"!\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
        + b",\0\0\0\0\4\0\3\0\x00\x02\x02\x44\x01\x00;",
    )
    out["gif-unknown-byte"] = (
        "gif",
        b"GIF89a"
        + struct.pack("<HH", 4, 3)
        + b"\x00\x00\x00"
        + b"\x99"
        + b",\0\0\0\0\4\0\3\0\x00\x02\x02\x44\x01\x00;",
    )
    out["gif-extension-eof"] = (
        "gif",
        b"GIF89a" + struct.pack("<HH", 4, 3) + b"\x00\x00\x00" + b"!",
    )
    out["gif-descriptor-short"] = (
        "gif",
        b"GIF89a" + struct.pack("<HH", 4, 3) + b"\x00\x00\x00" + b",\0\0\0",
    )
    out["gif-local-palette"] = (
        "gif",
        b"GIF89a"
        + struct.pack("<HH", 2, 2)
        + b"\x00\x00\x00"
        + b",\0\0\0\0\2\0\2\0\x80"
        + bytes([9, 9, 9, 1, 1, 1])
        + b"\x02\x02\x44\x01\x00;",
    )
    del gif

    for inch in (1, 72, 96, 1440, 65535):
        for bbox in (
            (0, 0, 100, 50),
            (0, 0, 0, 0),
            (10, 10, 5, 5),
            (-100, -50, 100, 50),
            (0, 0, 32767, 32767),
        ):
            out[f"wmf-inch{inch}-{bbox[2]}x{bbox[3]}"] = (
                "wmf",
                wmf_placeable(inch, bbox),
            )
    out["wmf-inch0"] = ("wmf", wmf_placeable(0))
    out["wmf-no-sanity"] = ("wmf", wmf_placeable(72, sanity=False))
    out["wmf-short"] = ("wmf", wmf_placeable(72)[:20])
    out["wmf-header-only"] = ("wmf", b"\xd7\xcd\xc6\x9a\x00\x00")
    out["wmf-standard"] = ("wmf", b"\x01\x00\x09\x00" + b"\0" * 20)
    for name, (bounds, frame) in {
        "equal": ((0, 0, 99, 49), (0, 0, 2646, 1323)),
        "unequal": ((0, 0, 99, 49), (0, 0, 2646, 2646)),
        "frame-zero-w": ((0, 0, 99, 49), (0, 0, 0, 1323)),
        "frame-zero-h": ((0, 0, 99, 49), (0, 0, 2646, 0)),
        "bounds-zero": ((0, 0, 0, 0), (0, 0, 2646, 1323)),
        "negative": ((10, 10, 0, 0), (0, 0, 2646, 1323)),
        "huge": ((0, 0, 2**30, 2**30), (0, 0, 1, 1)),
        "inverted-frame": ((0, 0, 99, 49), (2646, 1323, 0, 0)),
    }.items():
        out[f"emf-{name}"] = ("emf", emf(bounds, frame))
    out["emf-short"] = ("emf", emf()[:30])
    out["emf-no-sig"] = ("emf", emf()[:40] + b"XXXX" + emf()[44:])
    out["wmf-wmp-null"] = ("wmf", b"\x01\x00\x00\x00" + b"\0" * 10)

    for name, payload in {
        "p6": b"P6\n3 2\n255\n" + b"\0" * 18,
        "p5": b"P5\n3 2\n255\n" + b"\0" * 6,
        "p4": b"P4\n3 2\n" + b"\0" * 2,
        "p1": b"P1\n3 2\n010101",
        "p3": b"P3\n1 1\n255\n0 0 0",
        "p6-comment": b"P6\n# c\n3 2\n255\n",
        "p6-maxval0": b"P6\n3 2\n0\n",
        "p6-maxval-big": b"P6\n3 2\n70000\n",
        "p6-maxval16": b"P5\n3 2\n65535\n",
        "p6-neg": b"P6\n-3 2\n255\n",
        "p6-eof": b"P6\n",
        "p6-eof-2": b"P6\n3",
        "p6-letters": b"P6\nab 2\n255\n",
        "p6-long-token": b"P6\n12345678901234 2\n255\n",
        "pf": b"Pf\n3 2\n-1.0\n",
        "pf-zero": b"Pf\n3 2\n0\n",
        "pf-nan": b"Pf\n3 2\nnan\n",
        "pf-bad": b"Pf\n3 2\nxx\n",
        "p7": b"P7\n",
        "p9": b"P9\n3 2\n255\n",
        "p0cmyk": b"P0CMYK\n3 2\n255\n",
        "pycmyk": b"PyCMYK\n3 2\n255\n",
        "pyrgba": b"PyRGBA\n3 2\n255\n",
        "pyp": b"PyP\n3 2\n255\n",
        "p-underscore": b"P6\n1_0 2\n255\n",
        "p-plus": b"P6\n+3 +2\n255\n",
    }.items():
        out[f"ppm-{name}"] = ("ppm", payload)
    return out


def be32(*values):
    return b"".join(struct.pack(">I", v) for v in values)


def le32(*values):
    return b"".join(struct.pack("<I", v) for v in values)


def fits_card(text: str) -> bytes:
    return text.encode().ljust(80)


def fits_file(w=3, h=2, bitpix=8, naxis=2, extra=()):
    cards = [
        fits_card("SIMPLE  =                    T"),
        fits_card(f"BITPIX  = {bitpix:>20}"),
        fits_card(f"NAXIS   = {naxis:>20}"),
    ]
    if naxis >= 1:
        cards.append(fits_card(f"NAXIS1  = {w:>20}"))
    if naxis >= 2:
        cards.append(fits_card(f"NAXIS2  = {h:>20}"))
    cards += [fits_card(c) for c in extra] + [fits_card("END")]
    return b"".join(cards).ljust(2880, b" ") + bytes(min(max(w * h, 1), 64))


def xpm_file(w=3, h=2, colors=2, cpp=1, body=None):
    lines = [
        b"/* XPM */",
        b"static char * a_xpm[] = {",
        f'"{w} {h} {colors} {cpp}",'.encode(),
    ]
    for i in range(colors):
        lines.append(f'"{chr(97 + i) * cpp} c #{i:02x}{i:02x}{i:02x}",'.encode())
    lines += body if body is not None else [b'"' + b"a" * w + b'",'] * h
    lines.append(b"};")
    return b"\n".join(lines) + b"\n"


def pcx_file(w=3, h=2):
    head = bytes([10, 5, 1, 8]) + struct.pack("<HHHHHH", 0, 0, w - 1, h - 1, 72, 72)
    head += bytes(48) + bytes([0, 1]) + struct.pack("<H", w + (w % 2)) + bytes(60)
    return head.ljust(128, b"\0") + bytes((w + (w % 2)) * h) + bytes([12]) + bytes(768)


def spider_header(w=3, h=2, istack=0, imgnumber=0, iform=1):
    t = [0.0] * 27
    t[1] = float(h)
    t[4] = float(iform)
    t[11] = float(w)
    t[12] = 1.0
    t[21] = 108.0
    t[22] = 108.0
    t[23] = float(istack)
    t[26] = float(imgnumber)
    return t


def jp2_box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def jp2_file(w=4, h=3, nc=3, with_res=True, bpc=7):
    head = jp2_box(b"jP  ", b"\r\n\x87\n") + jp2_box(b"ftyp", b"jp2 \0\0\0\0jp2 ")
    ihdr = jp2_box(b"ihdr", struct.pack(">IIHBBBB", h, w, nc, bpc, 7, 0, 0))
    colr = jp2_box(b"colr", struct.pack(">BBBI", 1, 0, 0, 16))
    res = b""
    if with_res:
        res = jp2_box(
            b"res ", jp2_box(b"resc", struct.pack(">HHHHBB", 3780, 1, 3780, 1, 0, 0))
        )
    return (
        head
        + jp2_box(b"jp2h", ihdr + colr + res)
        + jp2_box(b"jp2c", b"\xff\x4f\xff\x51" + b"\0" * 20)
    )


def j2k_codestream(w=4, h=3, csiz=3):
    siz = struct.pack(
        ">HHIIIIIIIIH", 38 + 3 * csiz, 0, w, h, 0, 0, w, h, 0, 0, csiz
    ) + bytes([7, 1, 1] * csiz)
    return b"\xff\x4f\xff\x51" + siz + b"\xff\xd9"


def icns_file(blocks):
    body = b"".join(k + struct.pack(">I", 8 + len(v)) + v for k, v in blocks)
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def extra_samples(samples):
    out = {}
    out["fits-basic"] = ("fits", fits_file())
    out["fits-16bit"] = ("fits", fits_file(bitpix=16))
    out["fits-neg32"] = ("fits", fits_file(bitpix=-32))
    out["fits-neg64"] = ("fits", fits_file(bitpix=-64))
    out["fits-badbits"] = ("fits", fits_file(bitpix=7))
    out["fits-naxis1"] = ("fits", fits_file(naxis=1))
    out["fits-naxis0"] = ("fits", fits_file(naxis=0))
    out["fits-truncated-cards"] = ("fits", fits_file()[:200])
    out["fits-bad-simple"] = ("fits", fits_file().replace(b"T", b"F", 1))
    out["fits-text-naxis"] = (
        "fits",
        fits_file().replace(
            b"NAXIS1  =                    3", b"NAXIS1  =                    x"
        ),
    )
    out["fits-huge"] = ("fits", fits_file(w=10**30, h=2))
    out["fits-bintable"] = (
        "fits",
        fits_file(
            extra=(
                "XTENSION= 'BINTABLE'",
                "ZIMAGE  =                    T",
                "ZCMPTYPE= 'GZIP_1  '",
                "ZNAXIS  =                    2",
                "ZNAXIS1 =                    3",
                "ZNAXIS2 =                    2",
                "ZBITPIX =                    8",
            )
        ),
    )
    out["xpm-basic"] = ("xpm", xpm_file())
    out["xpm-bpp2"] = ("xpm", xpm_file(cpp=2, body=[b'"aaaaaa",'] * 2))
    out["xpm-none"] = ("xpm", xpm_file().replace(b"#01", b"None"))
    out["xpm-named-colour"] = ("xpm", xpm_file().replace(b"#01", b"red"))
    out["xpm-bad-hex"] = ("xpm", xpm_file().replace(b"#00", b"#zz"))
    out["xpm-no-palette-line"] = ("xpm", xpm_file(colors=5))
    out["xpm-no-head"] = ("xpm", b"/* XPM */\nstatic char * a[] = {\n")
    out["xpm-empty-fields"] = ("xpm", b'/* XPM */\n"   ",\n')
    out["xpm-big-colors"] = ("xpm", xpm_file(w=2, h=1, colors=300, body=[b'"aa",']))
    out["dcx"] = ("dcx", b"\xb1\x68\xde\x3a" + le32(1028, 0) + bytes(1020) + pcx_file())
    out["dcx-no-frames"] = ("dcx", b"\xb1\x68\xde\x3a" + le32(0))
    out["dcx-bad-pcx"] = ("dcx", b"\xb1\x68\xde\x3a" + le32(12, 0) + b"junkjunk")
    out["dcx-offset-far"] = ("dcx", b"\xb1\x68\xde\x3a" + le32(99999, 0))
    out["gbr-v1"] = ("gbr", be32(20 + 4, 1, 3, 2, 1) + b"name" + bytes(6))
    out["gbr-v2"] = (
        "gbr",
        be32(28 + 4, 2, 3, 2, 4) + b"GIMP" + be32(10) + b"name" + bytes(6),
    )
    out["gbr-v2-bad-magic"] = ("gbr", be32(28, 2, 3, 2, 4) + b"GIMX" + be32(10))
    out["gbr-zero"] = ("gbr", be32(20, 1, 0, 2, 1))
    out["gbr-depth2"] = ("gbr", be32(20, 1, 3, 2, 2))
    out["gbr-huge"] = ("gbr", be32(20, 1, 70000, 70000, 1))
    out["gbr-version3"] = ("gbr", be32(20, 3, 3, 2, 1))
    fli = bytearray(128)
    struct.pack_into("<IHHHHH", fli, 0, 200, 0xAF12, 2, 4, 3, 8)
    fli[14:16] = b"\0\0"
    out["fli"] = ("fli", bytes(fli) + bytes(16))
    out["fli-flags3"] = (
        "fli",
        bytes(fli[:14]) + b"\x03\0" + bytes(fli[16:]) + bytes(16),
    )
    out["fli-dirty"] = ("fli", bytes(fli[:50]) + b"\1" + bytes(fli[51:]) + bytes(16))
    out["fli-short"] = ("fli", bytes(fli[:100]))
    out["fli-nochunk"] = ("fli", bytes(fli))
    mcidas = bytearray(256)
    mcidas[:8] = b"\0\0\0\0\0\0\0\x04"
    struct.pack_into(">i", mcidas, 4 * 8, 3)
    struct.pack_into(">i", mcidas, 4 * 9, 4)
    struct.pack_into(">i", mcidas, 4 * 10, 1)
    out["mcidas"] = ("mcidas", bytes(mcidas))
    mc2 = bytearray(mcidas)
    struct.pack_into(">i", mc2, 4 * 10, 3)
    out["mcidas-bad-bytes"] = ("mcidas", bytes(mc2))
    out["mcidas-short"] = ("mcidas", bytes(mcidas[:100]))
    pixar = bytearray(1024)
    pixar[:4] = b"\x80\xe8\0\0"
    struct.pack_into("<HHHH", pixar, 416, 2, 4, 0, 0)
    struct.pack_into("<HH", pixar, 424, 14, 2)
    out["pixar"] = ("pixar", bytes(pixar))
    out["pixar-nomode"] = ("pixar", bytes(pixar[:424]) + bytes(100))
    out["pixar-short"] = ("pixar", bytes(pixar[:300]))
    out["mpeg"] = ("mpeg", b"\0\0\x01\xb3" + bytes([0x00, 0x40, 0x30]) + bytes(8))
    out["mpeg-short"] = ("mpeg", b"\0\0\x01\xb3\0\x40")
    ftex = (
        b"FTEX"
        + struct.pack("<iiiiiiii", 1, 3, 2, 1, 1, 0, 40, 0)
        + struct.pack("<i", 4)
        + bytes(8)
    )
    out["ftex"] = ("ftex", ftex)
    out["ftex-two-formats"] = (
        "ftex",
        b"FTEX" + struct.pack("<iiiiiiii", 1, 3, 2, 1, 2, 0, 40, 0),
    )
    out["ftex-bad-format"] = (
        "ftex",
        b"FTEX"
        + struct.pack("<iiiiiiii", 1, 3, 2, 1, 1, 7, 40, 0)
        + struct.pack("<i", 4)
        + bytes(8),
    )
    out["xvthumb"] = ("xvthumb", b"P7 332\n#c\n3 2 255\n" + bytes(6))
    out["xvthumb-one-field"] = ("xvthumb", b"P7 332\n#c\n3\n")
    out["xvthumb-bad-int"] = ("xvthumb", b"P7 332\n#c\nab 2 255\n")
    out["xvthumb-eof"] = ("xvthumb", b"P7 332\n#c\n")
    out["xvthumb-4301-digits"] = (
        "xvthumb",
        b"P7 332\n#c\n" + b"9" * 4301 + b" 2 255\n",
    )
    out["xvthumb-4300-digits"] = (
        "xvthumb",
        b"P7 332\n#c\n" + b"9" * 4300 + b" 2 255\n",
    )
    out["xpm-4301-digits"] = ("xpm", b'/* XPM */\n"' + b"9" * 4301 + b' 1 1 1"\n')
    avif = samples["avif-avif-RGB"][1]
    out["avif-trailing-3"] = ("avif", avif + b"\0\0\0")
    out["avif-trailing-junk"] = ("avif", avif + b"junkjunkjunkjunk")
    out["avif-trailing-box"] = ("avif", avif + b"\0\0\0\x20abcd")
    out["avif-trailing-7"] = ("avif", avif + b"xxxxxxx")
    boxes, pos = {}, 0
    while pos < len(avif):
        (length,) = struct.unpack(">I", avif[pos : pos + 4])
        boxes[avif[pos + 4 : pos + 8]] = avif[pos : pos + length]
        pos += length
    oversized = b"\0\0\0\x40abcd"
    out["avif-no-mdat-big-box"] = ("avif", boxes[b"ftyp"] + boxes[b"meta"] + oversized)
    out["avif-mdat-first-big-box"] = (
        "avif",
        boxes[b"ftyp"] + boxes[b"mdat"] + boxes[b"meta"] + oversized,
    )
    out["avif-truncated-mdat"] = (
        "avif",
        boxes[b"ftyp"] + boxes[b"meta"] + boxes[b"mdat"][:-1],
    )
    out["avif-free-box-before-mdat"] = (
        "avif",
        boxes[b"ftyp"] + boxes[b"meta"] + b"\0\0\0\x08free" + boxes[b"mdat"],
    )
    out["xvthumb-huge"] = ("xvthumb", b"P7 332\n#c\n" + b"9" * 21 + b" 2 255\n")
    out["xvthumb-huge-both"] = (
        "xvthumb",
        b"P7 332\n#c\n" + b"9" * 40 + b" " + b"9" * 40 + b" 255\n",
    )
    out["imt"] = ("imt", b"width 3\nheight 2\npixel n8\n\x0c" + bytes(6))
    out["imt-no-pixel"] = ("imt", b"width 3\nheight 2\n\x0c" + bytes(6))
    out["imt-bad-int"] = ("imt", b"width x\nheight 2\npixel n8\n\x0c")
    out["imt-comment"] = ("imt", b"*hello\nwidth 3\nheight 2\npixel n8\n\x0c")
    out["imt-no-newline"] = ("imt", b"width 3 height 2")
    out["imt-long"] = ("imt", b"width 3\n" + b"w" * 120 + b"\nheight 2\n")

    def iptc(*fields):
        blob = b""
        for (ds, rec), data in fields:
            blob += bytes([0x1C, ds, rec]) + struct.pack(">H", len(data)) + data
        return blob

    base = [
        ((3, 60), b"\x01\x00"),
        ((3, 20), struct.pack(">I", 3)),
        ((3, 30), struct.pack(">I", 2)),
        ((3, 120), b"\x01"),
    ]
    out["iptc"] = ("iptc", iptc(*base) + bytes([0x1C, 8, 10, 0, 6]) + bytes(6))
    out["iptc-rgb"] = ("iptc", iptc(((3, 60), b"\x03\x01"), *base[1:]) + bytes(5))
    out["iptc-no-comp"] = ("iptc", iptc(*base[:3]) + bytes(5))
    out["iptc-bad-comp"] = ("iptc", iptc(*base[:3], ((3, 120), b"\x07")) + bytes(5))
    out["iptc-dup-layers"] = ("iptc", iptc(*base, ((3, 60), b"\x01\x00")) + bytes(5))
    out["iptc-band"] = (
        "iptc",
        iptc(((3, 60), b"\x03\x01"), ((3, 65), b"\x02"), *base[1:]) + bytes(5),
    )
    out["iptc-bad-syntax"] = ("iptc", b"\x1d\x01\x01\x00\x01x")
    out["iptc-long-field"] = ("iptc", b"\x1c\x03\x3c\xff\x00")
    out["iptc-ext-size"] = ("iptc", b"\x1c\x03\x14\x81\x04\x00\x00\x00\x03")
    pcd = bytearray(2048 + 1539)
    pcd[2048:2052] = b"PCD_"
    out["pcd"] = ("pcd", bytes(pcd))
    pcd2 = bytearray(pcd)
    pcd2[2048 + 1538] = 1
    out["pcd-rotated"] = ("pcd", bytes(pcd2))
    out["pcd-short"] = ("pcd", bytes(pcd[:3000]))
    out["grib"] = ("grib", b"GRIB\0\0\0\1" + bytes(20))
    out["grib-v2"] = ("grib", b"GRIB\0\0\0\2" + bytes(20))
    out["bufr"] = ("bufr", b"BUFR" + bytes(20))
    out["zczc"] = ("bufr", b"ZCZC" + bytes(20))
    out["hdf5"] = ("hdf5", b"\x89HDF\r\n\x1a\n" + bytes(20))
    out["spider-basic"] = ("spider", struct.pack(">27f", *spider_header()) + bytes(24))
    out["spider-le"] = ("spider", struct.pack("<27f", *spider_header()) + bytes(24))
    out["spider-stack"] = (
        "spider",
        struct.pack(">27f", *spider_header(istack=1)) + bytes(24),
    )
    out["spider-numbered"] = (
        "spider",
        struct.pack(">27f", *spider_header(imgnumber=2)),
    )
    out["spider-both"] = (
        "spider",
        struct.pack(">27f", *spider_header(istack=1, imgnumber=1)),
    )
    out["spider-iform3"] = ("spider", struct.pack(">27f", *spider_header(iform=3)))
    out["spider-nan-stack"] = (
        "spider",
        struct.pack(">27f", *spider_header(istack=float("nan"))),
    )
    out["spider-inf-stack"] = (
        "spider",
        struct.pack(">27f", *spider_header(istack=float("inf"))),
    )
    out["spider-short"] = ("spider", struct.pack(">27f", *spider_header())[:100])
    out["im-lut-short"] = (
        "im",
        b"Image type: L image\nImage size (x*y): 3*2\nLut: 1\n\x1a" + bytes(100),
    )
    out["im-lut"] = (
        "im",
        b"Image type: L image\nImage size (x*y): 3*2\nLut: 1\n\x1a" + bytes(768 + 6),
    )
    out["im-size-float"] = (
        "im",
        b"Image type: L image\nImage size (x*y): 3.5*2\n\x1a" + bytes(10),
    )
    out["im-size-three"] = (
        "im",
        b"Image type: L image\nImage size (x*y): 3*2*1\n\x1a" + bytes(10),
    )
    out["im-size-one"] = (
        "im",
        b"Image type: L image\nImage size (x*y): 3\n\x1a" + bytes(10),
    )
    out["im-size-bad"] = (
        "im",
        b"Image type: L image\nImage size (x*y): a*b\n\x1a" + bytes(10),
    )
    out["im-empty-mode"] = (
        "im",
        b"Image type:\nImage size (x*y): 3*2\n\x1a" + bytes(10),
    )
    out["im-no-tag"] = ("im", b"Foo: bar\n\x1a" + bytes(10))
    out["im-syntax"] = ("im", b"Image type: L image\nthis is not a header\n\x1a")
    out["im-no-eof"] = ("im", b"Image type: L image\nImage size (x*y): 3*2\n")
    out["im-crlf"] = (
        "im",
        b"Image type: L image\r\nImage size (x*y): 3*2\r\n\x1a" + bytes(10),
    )
    out["im-zero"] = (
        "im",
        b"Image type: L image\nImage size (x*y): 3*2\n\0"
        + bytes(5)
        + b"\x1a"
        + bytes(10),
    )
    out["j2k-raw"] = ("jpeg2000", j2k_codestream())
    out["j2k-raw-gray"] = ("jpeg2000", j2k_codestream(csiz=1))
    out["j2k-raw-5comp"] = ("jpeg2000", j2k_codestream(csiz=5))
    out["j2k-raw-short"] = ("jpeg2000", j2k_codestream()[:20])
    out["j2k-raw-lsiz"] = ("jpeg2000", b"\xff\x4f\xff\x51\x00\x10" + bytes(30))
    out["j2k-raw-comment"] = (
        "jpeg2000",
        j2k_codestream()[:-2] + b"\xff\x64\x00\x06\0\0ab",
    )
    out["j2k-raw-badmarker"] = ("jpeg2000", j2k_codestream()[:-2] + b"\xff\x64\x00\x01")
    out["jp2-basic"] = ("jpeg2000", jp2_file())
    out["jp2-gray"] = ("jpeg2000", jp2_file(nc=1))
    out["jp2-16bit"] = ("jpeg2000", jp2_file(nc=1, bpc=15))
    out["jp2-no-res"] = ("jpeg2000", jp2_file(with_res=False))
    out["jp2-4comp"] = ("jpeg2000", jp2_file(nc=4))
    out["jp2-5comp"] = ("jpeg2000", jp2_file(nc=5))
    out["jp2-no-header"] = (
        "jpeg2000",
        jp2_box(b"jP  ", b"\r\n\x87\n") + jp2_box(b"ftyp", b"jp2 \0\0\0\0jp2 "),
    )
    out["jp2-bad-box"] = (
        "jpeg2000",
        jp2_box(b"jP  ", b"\r\n\x87\n") + struct.pack(">I", 4) + b"xxxx",
    )
    out["jp2-big-lbox"] = (
        "jpeg2000",
        jp2_box(b"jP  ", b"\r\n\x87\n")
        + struct.pack(">I", 1)
        + b"jp2h"
        + struct.pack(">Q", 2**62),
    )
    out["icns-basic"] = ("icns", icns_file([(b"ic07", b"x" * 20)]))
    out["icns-multi"] = (
        "icns",
        icns_file([(b"icp4", b"x"), (b"ic10", b"yy"), (b"is32", b"")]),
    )
    out["icns-no-sizes"] = ("icns", icns_file([(b"TOC ", b"x" * 8)]))
    out["icns-zero-block"] = ("icns", b"icns" + be32(24) + b"ic07" + be32(0) + bytes(8))
    out["icns-short-block"] = (
        "icns",
        b"icns" + be32(24) + b"ic07" + be32(3) + bytes(8),
    )
    out["icns-short"] = ("icns", b"icns" + be32(100))
    out["cur-basic"] = ("cur", cur_file())
    out["cur-no-entries"] = ("cur", b"\0\0\2\0\0\0")
    out["cur-bad-header"] = ("cur", cur_file(header=20))
    out["cur-two"] = ("cur", cur_file(count=2))
    out["eps-basic"] = ("eps", eps_file())
    out["eps-no-bbox"] = ("eps", b"%!PS-Adobe-3.0 EPSF-3.0\n%%EndComments\n")
    out["eps-no-adobe"] = ("eps", b"%!PS\n%%BoundingBox: 0 0 4 3\n%%EndComments\n")
    out["eps-bbox-short"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4\n%%EndComments\n",
    )
    out["eps-bbox-float"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0.5 0 4.9 3.2\n%%EndComments\n",
    )
    out["eps-bbox-bad"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: a b c d\n%%EndComments\n",
    )
    out["eps-atend"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: (atend)\n%%EndComments\n%%Trailer\n%%BoundingBox: 0 0 8 6\n%%EOF\n",
    )
    out["eps-imagedata"] = (
        "eps",
        b'%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 3\n%%EndComments\n%ImageData: 5 6 8 3 0 1 1 "x"\n',
    )
    out["eps-imagedata-bad-mode"] = (
        "eps",
        b'%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 3\n%%EndComments\n%ImageData: 5 6 8 9 0 1 1 "x"\n',
    )
    out["eps-imagedata-bits"] = (
        "eps",
        b'%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 3\n%%EndComments\n%ImageData: 5 6 4 3 0 1 1 "x"\n',
    )
    out["eps-imagedata-short"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 3\n%%EndComments\n%ImageData: 5 6\n",
    )
    out["eps-binary"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 3\n%%EndComments\n%%BeginBinary: 3\nabc\n%%EOF\n",
    )
    out["eps-binary-neg"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 3\n%%EndComments\n%%BeginBinary: -3\n",
    )
    out["eps-binary-bad"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 3\n%%EndComments\n%%BeginBinary: x\n",
    )
    out["eps-long-comment"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%" + b"a" * 300 + b"\n",
    )
    out["eps-dsc-colonless"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%Foo\n%%BoundingBox: 0 0 4 3\n%%EndComments\n",
    )
    out["eps-bad-header"] = (
        "eps",
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 3\n%\n%%EndComments\n",
    )
    out["eps-binary-header"] = (
        "eps",
        b"\xc5\xd0\xd3\xc6"
        + le32(30, 40)
        + bytes(18)
        + b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 3\n%%EndComments\n",
    )
    out["eps-binary-header-short"] = ("eps", b"\xc5\xd0\xd3\xc6\0\0")
    out["tiff-bigtiff-huge-dims"] = ("tiff", tiff_big_dims(2**64 - 1, 2**64 - 1))
    out["tiff-bigtiff-wide"] = ("tiff", tiff_big_dims(2**64 - 1, 1))
    out["xbm-huge-width"] = (
        "xbm",
        b"#define a_width "
        + b"9" * 30
        + b"\n#define a_height 4\nstatic char a_bits[] = {\n",
    )
    out["xbm-huge-both"] = (
        "xbm",
        b"#define a_width "
        + b"9" * 40
        + b"\n#define a_height "
        + b"8" * 40
        + b"\nstatic char a_bits[] = {\n",
    )
    out["xbm-neg-huge"] = (
        "xbm",
        b"#define a_width -"
        + b"9" * 40
        + b"\n#define a_height 4\nstatic char a_bits[] = {\n",
    )
    return out


def cur_file(header=40, count=1):
    entries = b"".join(
        struct.pack("<BBBBHHII", 4, 4, 0, 0, 1, 1, 100, 6 + 16 * count)
        for _ in range(count)
    )
    dib = struct.pack("<IiiHHIIiiII", header, 4, 8, 1, 24, 0, 0, 0, 0, 0, 0) + bytes(
        max(0, header - 40)
    )
    return b"\0\0\2\0" + struct.pack("<H", count) + entries + dib + bytes(100)


def eps_file():
    return b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 3\n%%EndComments\n%%Page: 1 1\n%%EOF\n"


def tiff_big_dims(w, h):
    entries = {
        256: (16, [w]),
        257: (16, [h]),
        258: (3, [8]),
        259: (3, [1]),
        262: (3, [1]),
        273: (16, [8]),
        277: (3, [1]),
    }
    out = b"II+\0\x08\0\0\0\x10\0\0\0\0\0\0\0"
    body = struct.pack("<Q", len(entries))
    for tag, (typ, vals) in sorted(entries.items()):
        raw = b"".join(struct.pack("<Q" if typ == 16 else "<H", v) for v in vals)
        body += struct.pack("<HHQ", tag, typ, len(vals)) + raw.ljust(8, b"\0")
    return out + body + struct.pack("<Q", 0) + bytes(16)


def truncations(name, group, blob):
    cuts = {
        0,
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        8,
        9,
        10,
        12,
        14,
        16,
        18,
        20,
        24,
        28,
        32,
        40,
        48,
        64,
        len(blob) // 2,
        len(blob) - 1,
    }
    return {
        f"{name}~cut{n}": (group, blob[:n]) for n in sorted(cuts) if 0 <= n < len(blob)
    }


MAGICS = {
    "bmp": b"BM",
    "gif": b"GIF89a",
    "jpeg": b"\xff\xd8\xff",
    "png": b"\x89PNG\r\n\x1a\n",
    "tiff": b"II*\0",
    "tiff-mm": b"MM\0*",
    "wmf": b"\xd7\xcd\xc6\x9a\0\0",
    "emf": b"\x01\0\0\0",
    "ppm": b"P6",
    "ppm-f": b"Pf",
    "pcx": b"\x0a\x05",
    "sgi": b"\x01\xda",
    "sun": b"\x59\xa6\x6a\x95",
    "qoi": b"qoif",
    "msp": b"DanM",
    "dds": b"DDS ",
    "psd": b"8BPS",
    "xbm": b"#define",
    "xbm-c": b"/*",
    "webp": b"RIFF\0\0\0\0WEBPVP8 ",
    "ico": b"\0\0\1\0",
    "cur": b"\0\0\2\0",
    "icns": b"icns",
    "avif": b"\0\0\0\x18ftypavif",
    "j2k": b"\xff\x4f\xff\x51",
    "eps": b"%!PS",
    "fits": b"SIMPLE",
    "fli": b"\0\0\0\0\x11\xaf",
    "tga": b"\0\1\2",
    "dib": b"\x28\0\0\0",
    "blp": b"BLP2",
    "xpm": b"/* XPM */",
    "xvthumb": b"P7 332",
    "grib": b"GRIB\0\0\0\1",
    "hdf5": b"\x89HDF\r\n\x1a\n",
    "mpeg": b"\0\0\1\xb3",
    "gbr": b"\0\0\0\x14\0\0\0\1",
    "pixar": b"\x80\xe8\0\0",
    "bufr": b"BUFR",
    "dcx": b"\xb1\x68\xde\x3a",
    "mcidas": b"\0\0\0\0\0\0\0\4",
    "ftex": b"FTEX",
    "none": b"",
}


MAGIC_GROUPS = {
    "j2k": "jpeg2000",
    "none": "garbage",
    "tiff-mm": "tiff",
    "xbm-c": "xbm",
    "ppm-f": "ppm",
    "xvthumb": "xvthumb",
}


def garbage(rng: random.Random):
    out = {}
    for label, magic in MAGICS.items():
        for i in range(10):
            tail = bytes(
                rng.randrange(256) for _ in range(rng.choice((0, 1, 4, 12, 40, 200)))
            )
            group = MAGIC_GROUPS.get(label, label.split("-")[0])
            out[f"garbage-{label}-{i}"] = (
                group if group in EXACT_GROUPS else "garbage-tail",
                magic + tail,
            )
    for i in range(60):
        out[f"garbage-random-{i}"] = (
            "garbage",
            bytes(rng.randrange(256) for _ in range(rng.choice((0, 3, 16, 64, 500)))),
        )
    for i in range(20):
        out[f"garbage-text-{i}"] = (
            "garbage",
            bytes(
                rng.choice(b"abc \n#0123456789P:=")
                for _ in range(rng.choice((10, 40, 120)))
            ),
        )
    return out


def mutations(rng: random.Random, name, group, blob):
    out = {}
    for i in range(4):
        data = bytearray(blob)
        for _ in range(rng.choice((1, 1, 2, 4))):
            pos = (
                rng.randrange(min(len(data), 96))
                if rng.random() < 0.7
                else rng.randrange(len(data))
            )
            data[pos] = rng.randrange(256)
        out[f"{name}~mut{i}"] = (group, bytes(data))
    return out


def corpus_cases():
    out = {}
    for root in FILE_ROOTS:
        base = ROOT / root
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(ROOT).as_posix()
            # Fetched on demand: expectations must not depend on what was downloaded.
            if rel.startswith("tests/corpus/external/"):
                continue
            suffix = path.suffix.lower()
            if suffix in IMAGE_SUFFIXES:
                out[f"file:{rel}"] = ("corpus", path.read_bytes(), {"path": rel})
            elif suffix in CONTAINER_SUFFIXES:
                try:
                    with zipfile.ZipFile(path) as z:
                        for member in z.namelist():
                            if (
                                Path(member).suffix.lower() in IMAGE_SUFFIXES
                                and "/media/" in member
                            ):
                                out[f"zip:{rel}!{member}"] = (
                                    "corpus",
                                    z.read(member),
                                    {"zip": rel, "member": member},
                                )
                except zipfile.BadZipFile:
                    continue
    return out


def build_cases():
    cases = []
    seen = set()

    def add(case_id, group, blob, ref=None, filename=None, mutation=False):
        digest = (group, blob, filename)
        if digest in seen:
            return
        seen.add(digest)
        cases.append(
            {
                "id": case_id,
                "group": group,
                "blob": blob,
                "ref": ref,
                "filename": filename,
                "mutation": mutation,
            }
        )

    for case_id, (group, blob, ref) in corpus_cases().items():
        add(case_id, group, blob, ref)
        for name, (g, b) in truncations(case_id, group, blob[:96]).items():
            add(name, g, b, mutation=True)
    rng = random.Random(20261119)
    samples = sample_images()
    pool = dict(samples)
    pool.update(variants(samples))
    pool.update(extra_samples(samples))
    for name, (group, blob) in pool.items():
        add(name, group, blob)
    for name, (group, blob) in list(pool.items()):
        base = name in samples
        truncate = group in EXACT_GROUPS or name.startswith(TAIL_PREFIXES)
        if truncate and (base or rng.random() < 0.12):
            for tname, (g, b) in truncations(name, group, blob).items():
                add(tname, g, b, mutation=True)
        if (
            group in EXACT_GROUPS
            and len(blob) <= 4096
            and (base or rng.random() < 0.25)
        ):
            for mname, (g, b) in mutations(rng, name, group, blob).items():
                add(mname, g, b, mutation=True)
    for name, (group, blob) in garbage(rng).items():
        add(name, group, blob, mutation=True)
    add("stream-no-name", "png", samples["png-RGB"][1], filename=None)
    add("path-name", "png", samples["png-RGB"][1], filename="chart.PNG")
    return cases


def extended_cases(seed: int, per_sample: int):
    """Many more mutations of every sample: for ad-hoc differential runs, not committed."""
    rng = random.Random(seed)
    samples = sample_images()
    pool = dict(samples)
    pool.update(variants(samples))
    pool.update(extra_samples(samples))
    cases = []
    for name, (group, blob) in pool.items():
        if (group not in EXACT_GROUPS and group not in APPROX_GROUPS) or len(
            blob
        ) > 4096:
            continue
        for i in range(per_sample):
            data = bytearray(blob)
            for _ in range(rng.choice((1, 2, 3, 6))):
                kind = rng.random()
                pos = rng.randrange(len(data)) if data else 0
                if kind < 0.5 and data:
                    data[pos] = rng.choice(
                        (0, 1, 2, 0x7F, 0x80, 0xFF, rng.randrange(256))
                    )
                elif kind < 0.7 and data:
                    del data[pos : pos + rng.choice((1, 2, 4))]
                elif kind < 0.85:
                    data[pos:pos] = bytes(
                        rng.randrange(256) for _ in range(rng.choice((1, 2, 4)))
                    )
                elif data:
                    data = data[: rng.randrange(len(data) + 1)]
            cases.append(
                {
                    "id": f"{name}~x{seed}.{i}",
                    "group": group,
                    "blob": bytes(data),
                    "ref": None,
                    "filename": None,
                    "mutation": True,
                }
            )
    return cases


def run_oracle(cases):
    payload = json.dumps(
        [{"hex": c["blob"].hex(), "filename": c["filename"]} for c in cases]
    )
    done = subprocess.run(
        [sys.executable, "-I", __file__, "--worker"],
        input=payload,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)


def main() -> None:
    import PIL
    import pptx

    assert PIL.__version__ == "13.0.0", PIL.__version__
    assert pptx.__version__ == "1.0.2", pptx.__version__
    extended = "--extended" in sys.argv
    if extended:
        out_path = Path(sys.argv[sys.argv.index("--extended") + 1])
        seed = (
            int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else 1
        )
        count = (
            int(sys.argv[sys.argv.index("--count") + 1])
            if "--count" in sys.argv
            else 20
        )
        cases = extended_cases(seed, count)
    else:
        cases = build_cases()
    results = run_oracle(cases)
    records = []
    for case, result in zip(cases, results, strict=True):
        exact = case["group"] in EXACT_GROUPS or (
            extended and "--approx" in sys.argv and case["group"] in APPROX_GROUPS
        )
        valid = "open_error" not in result
        compare = (
            "exact"
            if exact
            else ("format" if valid and not case["mutation"] else "none")
        )
        record = {
            "id": case["id"],
            "group": case["group"],
            "compare": compare,
            "filename": case["filename"],
            **result,
        }
        if case["ref"]:
            record.update(case["ref"])
        if not (case["ref"] and "path" in case["ref"]):
            record["hex"] = case["blob"].hex()
        records.append(record)
    document = {
        "pillow": PIL.__version__,
        "python_pptx": pptx.__version__,
        "python": ".".join(sys.version.split(".")[:2]),
        "cases": records,
    }
    text = json.dumps(document, separators=(",", ":"), sort_keys=True) + "\n"
    if extended:
        out_path.write_text(text)
        print(f"wrote {len(records)} cases to {out_path}")
        return
    if "--check" in sys.argv:
        sys.exit(
            0
            if OUT.exists() and OUT.read_text() == text
            else "image_expected.json is stale"
        )
    OUT.write_text(text)
    print(f"wrote {len(records)} cases to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    worker() if "--worker" in sys.argv else main()
