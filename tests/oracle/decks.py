"""Deck variants built from corpus decks by editing their ZIP members: standard library only,
so a scenario can run on either side of the differential."""

from __future__ import annotations

import re
import zipfile

CORE_REL = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
MAIN_CT = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
)
TEMPLATE_CT = (
    "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml"
)
SLIDESHOW_CT = (
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow.main+xml"
)
WORD_CT = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)


def members(path: str) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as z:
        return {i.filename: z.read(i.filename) for i in z.infolist()}


def write(path: str, parts: dict[str, bytes]) -> str:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, blob in parts.items():
            z.writestr(name, blob)
    return path


def without_core_properties(src: str, dst: str) -> str:
    parts = members(src)
    parts.pop("docProps/core.xml", None)
    rels = parts["_rels/.rels"].decode()
    rels = re.sub(rf'<Relationship [^>]*Type="{re.escape(CORE_REL)}"[^>]*/>', "", rels)
    parts["_rels/.rels"] = rels.encode()
    ct = parts["[Content_Types].xml"].decode()
    ct = re.sub(r'<Override PartName="/docProps/core.xml"[^>]*/>', "", ct)
    parts["[Content_Types].xml"] = ct.encode()
    return write(dst, parts)


def with_main_type(src: str, dst: str, content_type: str) -> str:
    parts = members(src)
    parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(
        MAIN_CT.encode(), content_type.encode()
    )
    return write(dst, parts)


def with_presentation_xml(src: str, dst: str, edit) -> str:
    parts = members(src)
    parts["ppt/presentation.xml"] = edit(
        parts["ppt/presentation.xml"].decode()
    ).encode()
    return write(dst, parts)


def drop_slide_size(src: str, dst: str) -> str:
    return with_presentation_xml(
        src, dst, lambda xml: re.sub(r"<p:sldSz[^>]*/>", "", xml)
    )


def slide_size_attrs(src: str, dst: str, attrs: str) -> str:
    return with_presentation_xml(
        src, dst, lambda xml: re.sub(r"<p:sldSz[^>]*/>", f"<p:sldSz {attrs}/>", xml)
    )


def docx(dst: str) -> str:
    return write(
        dst,
        {
            "[Content_Types].xml": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                f'<Override PartName="/word/document.xml" ContentType="{WORD_CT}"/>'
                "</Types>"
            ).encode(),
            "_rels/.rels": (
                b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                b"</Relationships>"
            ),
            "word/document.xml": (
                b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>'
            ),
        },
    )


def extracted(src: str, dst: str) -> str:
    with zipfile.ZipFile(src) as z:
        z.extractall(dst)
    return dst


SLD_ID = re.compile(r'<p:sldId id="\d+"')


def with_slide_ids(src: str, dst: str, ids) -> str:
    """Rewrite the ids of the slides in the order they are listed in the presentation."""
    parts = members(src)
    xml = parts["ppt/presentation.xml"].decode()
    it = iter(ids)
    xml = SLD_ID.sub(lambda _m: f'<p:sldId id="{next(it)}"', xml)
    parts["ppt/presentation.xml"] = xml.encode()
    return write(dst, parts)


def with_renamed_slide(src: str, dst: str, old: str, new: str) -> str:
    """Rename slide part `/ppt/slides/<old>.xml` to `<new>.xml` everywhere it is named."""
    parts = members(src)
    out = {}
    for name, blob in parts.items():
        name = name.replace(f"slides/{old}.xml", f"slides/{new}.xml")
        name = name.replace(
            f"slides/_rels/{old}.xml.rels", f"slides/_rels/{new}.xml.rels"
        )
        if name.endswith((".rels", "[Content_Types].xml")):
            blob = blob.replace(
                f"slides/{old}.xml".encode(), f"slides/{new}.xml".encode()
            )
        out[name] = blob
    return write(dst, out)
