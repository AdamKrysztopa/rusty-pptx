"""Shared by the FP6 tests: the oracle run over every input, the candidate's answers in the same
shape, and helpers that rewrite an archive member by member."""

from __future__ import annotations

import base64
import dataclasses
import datetime
import functools
import io
import json
import pathlib
import tempfile
import zipfile

from rusty_pptx import fast

from tests import child_watch
from tests.fast import support

ORACLE_SCRIPT = support.REPO / "tests" / "fast" / "oracle_fp6.py"
MAKE_DECK = support.REPO / "tests" / "fast" / "make_fp6_deck.py"

PROPERTY_FIELDS = (
    "title",
    "subject",
    "author",
    "keywords",
    "comments",
    "category",
    "last_modified_by",
    "content_status",
    "identifier",
    "language",
    "version",
    "revision",
    "created",
    "modified",
    "last_printed",
)


def run_oracle(paths: list[pathlib.Path]) -> dict[str, dict]:
    with tempfile.TemporaryDirectory() as scratch:
        out = pathlib.Path(scratch) / "fp6.json"
        verdict = child_watch.run(
            [
                support.oracle_python(),
                "-I",
                str(ORACLE_SCRIPT),
                str(out),
                *map(str, paths),
            ],
            support.ORACLE_TIMEOUT * 4,
        )
        assert verdict.kind == "ok", f"{verdict.kind} {verdict.stderr[-2000:]}"
        return json.loads(out.read_text("utf-8"))


@functools.cache
def oracle_all(paths: tuple[pathlib.Path, ...]) -> dict[str, dict]:
    return run_oracle(list(paths))


def media_dict(item) -> dict:
    return {
        "partname": item.partname,
        "content_type": item.content_type,
        "compressed_size": item.compressed_size,
        "stored_size": item.stored_size,
        "output_name": item.output_name,
    }


def inventory_dict(inv) -> dict:
    return {
        "slide_count": inv.slide_count,
        "slide_width": inv.slide_width,
        "slide_height": inv.slide_height,
        "layouts_used": [list(pair) for pair in inv.layouts_used],
        "fonts_used": list(inv.fonts_used),
        "shape_counts": [list(pair) for pair in inv.shape_counts],
        "media": [media_dict(m) for m in inv.media],
        "external_links": list(inv.external_links),
        "has_notes_count": inv.has_notes_count,
    }


TIMESTAMPS = ("created", "modified", "last_printed")


def metadata_dict(props) -> dict:
    out = {}
    for field in PROPERTY_FIELDS:
        value = getattr(props, field)
        if field in TIMESTAMPS:
            if value is None:
                out[field] = None
            elif type(value) is datetime.datetime:
                out[field] = value.isoformat()
            else:
                out[field] = {"not a datetime": type(value).__name__}
        else:
            out[field] = value
    return out


def candidate_report(path) -> dict:
    thumb = fast.thumbnail(path)
    return {
        "inventory": inventory_dict(fast.inventory(path)),
        "metadata": metadata_dict(fast.metadata(path)),
        "thumbnail": None if thumb is None else base64.b64encode(thumb).decode("ascii"),
    }


COMPARED = ("inventory", "metadata", "thumbnail")
ABSENT = object()


@dataclasses.dataclass
class Comparison:
    differences: list[str]
    compared: int


def compare(path, want, plant=None) -> Comparison:
    """The one assertion path every FP6 comparison goes through: the candidate's report for `path`
    against the oracle's `want`, field by field. A plant edits the candidate's report first, so a
    test that expects a difference runs the code a passing test runs. `compared` counts the
    fields both sides were actually looked at for."""
    assert set(COMPARED) <= set(want), sorted(want)
    got = candidate_report(path)
    if plant is not None:
        plant(got)
    differences, compared = [], 0
    for key in COMPARED:
        found = support.first_difference(got.get(key, ABSENT), want[key], key)
        compared += 1
        if found is not None:
            differences.append(found)
    return Comparison(differences, compared)


def rewrite(source, edit) -> bytes:
    """`source` (a path or bytes) with every member passed through `edit(info, data)`, which
    returns `None` to drop it or `(info, data)`; members come back in order."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(
            io.BytesIO(source) if isinstance(source, bytes) else source
        ) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            edited = edit(info, src.read(info.filename))
            if edited is not None:
                dst.writestr(*edited)
    return out.getvalue()


def with_extra(source, members: dict[str, bytes]) -> bytes:
    """`source` with `members` appended."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(
            io.BytesIO(source) if isinstance(source, bytes) else source
        ) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            dst.writestr(info, src.read(info.filename))
        for name, data in members.items():
            dst.writestr(zipfile.ZipInfo(name), data)
    return out.getvalue()


def minimal_deck(media: dict[str, bytes], *, method=zipfile.ZIP_DEFLATED) -> bytes:
    """A package whose presentation relates an image to each member of `media`; names are
    member names and may not be safe ones."""
    from xml.sax.saxutils import quoteattr

    rels = "".join(
        f'<Relationship Id="rId{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        f'relationships/image" Target={quoteattr("/" + name)}/>'
        for n, name in enumerate(media, 1)
    )
    overrides = "".join(
        f'<Override PartName={quoteattr("/" + name)} ContentType="image/png"/>'
        for name in media
    )
    ns = "http://schemas.openxmlformats.org/package/2006/"
    members = {
        "[Content_Types].xml": (
            f'<Types xmlns="{ns}content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
            f"{overrides}</Types>"
        ),
        "_rels/.rels": (
            f'<Relationships xmlns="{ns}relationships"><Relationship Id="rId1" Type="http://'
            'schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="ppt/presentation.xml"/></Relationships>'
        ),
        "ppt/presentation.xml": (
            '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
            ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<p:sldSz cx="9144000" cy="6858000"/></p:presentation>'
        ),
        "ppt/_rels/presentation.xml.rels": f'<Relationships xmlns="{ns}relationships">{rels}</Relationships>',
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in members.items():
            z.writestr(name, body)
        for name, body in media.items():
            z.writestr(zipfile.ZipInfo(name), body, compress_type=method)
    return out.getvalue()


def media_name(path: pathlib.Path) -> str:
    return next(
        m.partname for m in fast.inventory(path).media if "video" in m.content_type
    )


def corrupt_payload(path: pathlib.Path, partname: str) -> bytes:
    """`path` with the first bytes of the member's payload flipped, headers untouched."""
    data = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as z:
        info = z.getinfo(partname.lstrip("/"))
    name_len = int.from_bytes(
        data[info.header_offset + 26 : info.header_offset + 28], "little"
    )
    extra_len = int.from_bytes(
        data[info.header_offset + 28 : info.header_offset + 30], "little"
    )
    start = info.header_offset + 30 + name_len + extra_len
    for at in range(start, start + 16):
        data[at] ^= 0xFF
    return bytes(data)
