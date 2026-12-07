"""Helpers for the `fit_text` scenarios."""

from __future__ import annotations

import contextlib
import importlib.util
import os
import pathlib
import shutil
import struct
import tempfile

FONTS = pathlib.Path(__file__).resolve().parents[1] / "corpus" / "fonts"
DEJAVU = str(FONTS / "DejaVuSans.ttf")
OBLIQUE = str(FONTS / "DejaVuSans-Oblique.ttf")
CARLITO = str(FONTS / "Carlito-Regular.ttf")
NOTO_ITALIC = str(FONTS / "NotoSans-Italic.ttf")

SENTENCE = "Hello brave new world of text fitting"
EXTENTS = (1828800, 914400)

# Pillow shapes with RAQM wherever it finds FriBiDi, rusty_pptx with the BASIC profile only
# (DIV-002); the variable keeps RAQM to see the differences.
if importlib.util.find_spec("PIL") and "RUSTY_PPTX_RAQM_LANE" not in os.environ:
    from PIL import ImageFont

    ImageFont.core.HAVE_RAQM = False


class Bound:
    """An extent that records every measured value compared with it."""

    def __init__(self, name, limit, log):
        self.name, self.limit, self.log = name, limit, log

    def __ge__(self, value):
        self.log.append((self.name, value))
        return value <= self.limit


def traced(m, label, fit, text, width, height, max_size, font):
    """`best_fit_font_size` with every width and height it compares, in order."""
    log: list = []
    extents = (Bound("w", width, log), Bound("h", height, log))
    m.attempt(f"{label} size", fit, text, extents, max_size, font)
    m.record(f"{label} compared", log)


def sfnt(tables):
    """A font file with the given `(tag, body)` tables."""
    offset = 12 + 16 * len(tables)
    records = body = b""
    for tag, data in tables:
        records += struct.pack(">4sLLL", tag, 0, offset + len(body), len(data))
        body += data
    return struct.pack(">4sHHHH", b"\0\1\0\0", len(tables), 0, 0, 0) + records + body


def name_table(records, count=None, strings=None):
    """A `name` table of `(platform, encoding, name id, raw bytes)` records."""
    heads = text = b""
    for platform, encoding, name_id, raw in records:
        heads += struct.pack(
            ">HHHHHH", platform, encoding, 0, name_id, len(raw), len(text)
        )
        text += raw
    count = len(records) if count is None else count
    strings = 6 + 12 * len(records) if strings is None else strings
    return struct.pack(">HHH", 0, count, strings) + heads + text


def head_table(mac_style):
    return bytes(44) + struct.pack(">H", mac_style) + bytes(8)


def family(text):
    return name_table([(3, 1, 1, text.encode("utf-16-be"))])


def styled(name, mac_style):
    return sfnt([(b"name", family(name)), (b"head", head_table(mac_style))])


@contextlib.contextmanager
def scratch():
    """A temporary directory, removed afterwards."""
    path = os.path.realpath(tempfile.mkdtemp(prefix="t22g-"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def write(directory, relative, data):
    target = pathlib.Path(directory, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return str(target)


@contextlib.contextmanager
def environment(**values):
    """`os.environ` with the given values; `None` removes a variable."""
    before = {name: os.environ.get(name) for name in values}
    try:
        for name, value in values.items():
            _set(name, value)
        yield
    finally:
        for name, value in before.items():
            _set(name, value)


def _set(name, value):
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value


def relative(value, directory):
    """The text of `value` with the temporary directory's path taken out."""
    return str(value).replace(directory, "<dir>")
