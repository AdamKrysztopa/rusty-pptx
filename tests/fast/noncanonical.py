"""A deck whose first slide part is not named `slide1.xml`, and the oracle script that reads
`prs.slides` (which renames it)."""

from __future__ import annotations

import io
import pathlib
import zipfile

OLD = "ppt/slides/slide1.xml"
NEW = "ppt/slides/custom-name.xml"
ORACLE_RENAMED = "/ppt/slides/custom-name.xml"


def deck_with_a_custom_slide_name(source: pathlib.Path, target: pathlib.Path):
    """`source` with the slide part `OLD` stored as `NEW`, in the content types and in every
    relationship that points at it."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(source) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        names = src.namelist()
        assert OLD in names
        for info in src.infolist():
            data = src.read(info.filename)
            name = info.filename
            if name.endswith((".rels", "[Content_Types].xml")):
                data = data.replace(b"slides/slide1.xml", b"slides/custom-name.xml")
            name = name.replace("slides/slide1.xml", "slides/custom-name.xml")
            name = name.replace("_rels/slide1.xml.rels", "_rels/custom-name.xml.rels")
            dst.writestr(name, data)
    target.write_bytes(out.getvalue())
    return target


def reading_slides(script: pathlib.Path, target: pathlib.Path, anchor: str):
    """`script` with `prs.slides` read straight after `anchor`, which must occur once."""
    source = script.read_text("utf-8")
    assert source.count(anchor) == 1, anchor
    target.write_text(source.replace(anchor, anchor + "    prs.slides\n"), "utf-8")
    return target
