"""Mutants of real corpus decks: each must fail strict comparison for one named reason.

A builder takes a deck's bytes and returns mutated bytes. A ``prepare`` step, where
present, first adds a construct the corpus lacks (a comment, an ``mc:Ignorable``)
so the builder has something to break.
"""

from __future__ import annotations

import io
import pathlib
import posixpath
import re
import zipfile
from dataclasses import dataclass
from typing import Callable

from lxml import etree

from ..canon.compare import (
    MC_CHOICE,
    MC_NS,
    PREFIX_LIST_ATTRS,
    QNAME_LIST_ATTRS,
    XSI_TYPE,
)

CORPUS = pathlib.Path(__file__).resolve().parents[2] / "corpus" / "upstream"
CT = "[Content_Types].xml"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
P14_NS = "http://schemas.microsoft.com/office/powerpoint/2010/main"

Build = Callable[[bytes], bytes]


def read(deck: str) -> bytes:
    return (CORPUS / deck).read_bytes()


def members(data: bytes) -> list[tuple[zipfile.ZipInfo, bytes]]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return [(info, zf.read(info)) for info in zf.infolist()]


def member(data: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return zf.read(name)


def pack(entries: list[tuple[zipfile.ZipInfo, bytes]]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for info, payload in entries:
            zf.writestr(info, payload)
    return out.getvalue()


def edit(data: bytes, changes: dict[str, bytes | None]) -> bytes:
    """Replace (bytes), delete (None) or append (new name) members, keeping order."""
    pending = dict(changes)
    entries = []
    for info, payload in members(data):
        if info.filename in pending:
            payload = pending.pop(info.filename)
            if payload is None:
                continue
        entries.append((info, payload))
    for name, payload in pending.items():
        assert payload is not None, f"cannot delete absent member {name}"
        entries.append((zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0)), payload))
    for info, _ in entries:
        info.compress_type = zipfile.ZIP_DEFLATED
    return pack(entries)


def replace(data: bytes, name: str, old: bytes, new: bytes) -> bytes:
    payload = member(data, name)
    assert old in payload, f"{old!r} not in {name}"
    return edit(data, {name: payload.replace(old, new, 1)})


def rename_part(data: bytes, old: str, new: str) -> bytes:
    """Rename a part, its rels member, its content-type override and every rel to it."""
    old_rels = posixpath.join(
        posixpath.dirname(old), "_rels", posixpath.basename(old) + ".rels"
    )
    new_rels = posixpath.join(
        posixpath.dirname(new), "_rels", posixpath.basename(new) + ".rels"
    )
    entries = []
    for info, payload in members(data):
        name = info.filename
        if name.endswith(".rels"):
            payload = _retarget(name, payload, "/" + old, "/" + new)
        if name == CT:
            payload = payload.replace(
                f'PartName="/{old}"'.encode(), f'PartName="/{new}"'.encode()
            )
        if name in (old, old_rels):
            info = _copy_info(info, new if name == old else new_rels)
        entries.append((info, payload))
    return pack(entries)


def _copy_info(info: zipfile.ZipInfo, name: str) -> zipfile.ZipInfo:
    copy = zipfile.ZipInfo(name, info.date_time)
    copy.compress_type = info.compress_type
    return copy


def _source(rels_name: str) -> str:
    folder = posixpath.dirname(posixpath.dirname(rels_name))
    return posixpath.join("/", folder, posixpath.basename(rels_name)[: -len(".rels")])


def _retarget(rels_name: str, payload: bytes, old: str, new: str) -> bytes:
    source_dir = posixpath.dirname(_source(rels_name))
    root = etree.fromstring(payload)
    changed = False
    for rel in root:
        if rel.get("TargetMode") == "External":
            continue
        target = posixpath.normpath(posixpath.join(source_dir, rel.get("Target")))
        if target == old:
            rel.set("Target", posixpath.relpath(new, source_dir))
            changed = True
    if not changed:
        return payload
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


@dataclass(frozen=True)
class Mutant:
    deck: str
    build: Build
    prepare: Build | None = None
    generated: frozenset[str] = frozenset()

    def pair(self) -> tuple[bytes, bytes]:
        base = read(self.deck)
        if self.prepare is not None:
            base = self.prepare(base)
        return base, self.build(base)


SLIDE1 = "ppt/slides/slide1.xml"
SLIDE1_RELS = "ppt/slides/_rels/slide1.xml.rels"
SLIDE2_RELS = "ppt/slides/_rels/slide2.xml.rels"
CHART1 = "ppt/charts/chart1.xml"
EMBEDDED_XLSX = "ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"
COMMENT = b"<!--rusty-pptx canon probe-->"
P14_DECL = f' xmlns:p14="{P14_NS}"'.encode()


def swapped_image_same_xml(data: bytes) -> bytes:
    return replace(
        data,
        SLIDE1_RELS,
        b'Target="../media/image1.png"',
        b'Target="../media/image2.png"',
    )


def broken_sharing(data: bytes) -> bytes:
    data = edit(data, {"ppt/media/image2.jpeg": member(data, "ppt/media/image1.jpeg")})
    return replace(data, SLIDE2_RELS, b"../media/image1.jpeg", b"../media/image2.jpeg")


def changed_external_url(data: bytes) -> bytes:
    url = b"https://github.com/scanny/python-pptx"
    return replace(data, SLIDE1_RELS, b'"' + url + b'"', b'"' + url + b'-fork"')


def duplicate_rel(data: bytes) -> bytes:
    rels = member(data, SLIDE1_RELS)
    rel = re.search(rb'<Relationship Id="rId2"[^>]*/>', rels)
    assert rel is not None
    return replace(data, SLIDE1_RELS, rel.group(0), rel.group(0) * 2)


def dangling_rel(data: bytes) -> bytes:
    return replace(
        data,
        SLIDE1_RELS,
        b'Target="../media/image1.png"',
        b'Target="../media/image9.png"',
    )


def extra_unreachable_member(data: bytes) -> bytes:
    return edit(
        data, {"ppt/media/unreachable1.jpeg": member(data, "docProps/thumbnail.jpeg")}
    )


def dropped_space_run(data: bytes) -> bytes:
    return replace(data, SLIDE1, b"<a:t> </a:t>", b"<a:t/>")


def with_ignorable(data: bytes) -> bytes:
    decl = f' xmlns:mc="{MC_NS}"'.encode() + P14_DECL + b' mc:Ignorable="p14"'
    return replace(data, SLIDE1, b"<p:sld ", b"<p:sld" + decl + b" ")


def lost_ignorable_binding(data: bytes) -> bytes:
    return replace(data, SLIDE1, P14_DECL, b"")


def with_comment(data: bytes) -> bytes:
    return replace(data, SLIDE1, b"<p:spTree>", b"<p:spTree>" + COMMENT)


def dropped_comment(data: bytes) -> bytes:
    return replace(data, SLIDE1, COMMENT, b"")


def changed_opaque_xml(data: bytes) -> bytes:
    return replace(data, "ppt/presProps.xml", b"><p:extLst>", b">\n  <p:extLst>")


def changed_workbook_formula(data: bytes) -> bytes:
    workbook = member(data, EMBEDDED_XLSX)
    sheet = "xl/worksheets/sheet1.xml"
    cell = b'<c r="B2"><v>4.3</v></c>'
    inner = replace(workbook, sheet, cell, b'<c r="B2"><f>4.2+0.1</f><v>4.3</v></c>')
    return edit(data, {EMBEDDED_XLSX: inner})


def rewritten_passthrough_workbook(data: bytes) -> bytes:
    inner = members(member(data, EMBEDDED_XLSX))
    return edit(data, {EMBEDDED_XLSX: pack(list(reversed(inner)))})


def altered_chart_range(data: bytes) -> bytes:
    return replace(
        data, CHART1, b"<c:f>Sheet1!$B$2:$B$5</c:f>", b"<c:f>Sheet1!$B$2:$B$4</c:f>"
    )


def coordinated_rename(data: bytes) -> bytes:
    data = rename_part(data, SLIDE1, "ppt/slides/slide9.xml")
    data = replace(data, "ppt/_rels/presentation.xml.rels", b'Id="rId2"', b'Id="rId99"')
    return replace(data, "ppt/presentation.xml", b'r:id="rId2"', b'r:id="rId99"')


MUTANTS: dict[str, Mutant] = {
    "swapped_image_same_xml": Mutant("shp-picture.pptx", swapped_image_same_xml),
    "broken_sharing": Mutant("shp-common-props.pptx", broken_sharing),
    "changed_external_url": Mutant("ext-rels.pptx", changed_external_url),
    "duplicate_rel": Mutant("ext-rels.pptx", duplicate_rel),
    "dangling_rel": Mutant("shp-picture.pptx", dangling_rel),
    "extra_unreachable_member": Mutant("sld-slide.pptx", extra_unreachable_member),
    "dropped_space_run": Mutant("txt-text.pptx", dropped_space_run),
    "lost_ignorable_binding": Mutant(
        "txt-text.pptx", lost_ignorable_binding, with_ignorable
    ),
    "dropped_comment": Mutant("txt-text.pptx", dropped_comment, with_comment),
    "changed_opaque_xml": Mutant("cht-charts.pptx", changed_opaque_xml),
    "changed_workbook_formula": Mutant(
        "cht-charts.pptx",
        changed_workbook_formula,
        generated=frozenset({EMBEDDED_XLSX}),
    ),
    "rewritten_passthrough_workbook": Mutant(
        "cht-charts.pptx", rewritten_passthrough_workbook
    ),
    "altered_chart_range": Mutant("cht-charts.pptx", altered_chart_range),
    "coordinated_rename": Mutant("sld-slides.pptx", coordinated_rename),
}


def _rebuild(
    el: etree._Element,
    rename: dict[str, str],
    hoist: bool,
    parent: etree._Element | None = None,
) -> etree._Element:
    """Copy a tree with prefixes renamed (values included) and declarations moved."""
    if hoist:
        nsmap = (
            {rename.get(k, k): v for k, v in _all_ns(el).items()}
            if parent is None
            else {}
        )
    else:
        inherited = {} if el.getparent() is None else el.getparent().nsmap
        nsmap = {
            rename.get(k, k): v for k, v in el.nsmap.items() if inherited.get(k) != v
        }
    if parent is None:
        copy = etree.Element(el.tag, nsmap=nsmap)
    else:
        copy = etree.SubElement(parent, el.tag, nsmap=nsmap)
    for k, v in el.attrib.items():
        copy.set(k, _rename_value(el, k, v, rename))
    copy.text = el.text
    for child in el:
        if isinstance(child, etree._Comment):
            node = etree.Comment(child.text)
            copy.append(node)
        elif isinstance(child, etree._ProcessingInstruction):
            node = etree.ProcessingInstruction(child.target, child.text)
            copy.append(node)
        else:
            node = _rebuild(child, rename, hoist, copy)
        node.tail = child.tail
    return copy


def _all_ns(el: etree._Element) -> dict:
    found: dict = {}
    for node in el.iter(etree.Element):
        for k, v in node.nsmap.items():
            assert found.get(k, v) == v, f"prefix {k} bound twice; cannot hoist"
            found[k] = v
    return found


def _rename_value(
    el: etree._Element, key: str, value: str, rename: dict[str, str]
) -> str:
    if key in PREFIX_LIST_ATTRS or (key == "Requires" and el.tag == MC_CHOICE):
        return " ".join(rename.get(token, token) for token in value.split())
    if key in QNAME_LIST_ATTRS or key == XSI_TYPE:
        renamed = []
        for token in value.split():
            prefix, sep, local = token.rpartition(":")
            renamed.append(rename.get(prefix, prefix) + sep + local if sep else token)
        return " ".join(renamed)
    return value


def _rewrite_xml(
    data: bytes, name: str, fn: Callable[[etree._Element], etree._Element]
) -> bytes:
    root = etree.fromstring(member(data, name))
    xml = etree.tostring(
        fn(root), xml_declaration=True, encoding="UTF-8", standalone=True
    )
    assert xml != member(data, name), f"rewrite left {name} unchanged"
    return edit(data, {name: xml})


def attribute_reorder(data: bytes) -> bytes:
    def reverse(root: etree._Element) -> etree._Element:
        for el in root.iter(etree.Element):
            items = list(el.attrib.items())
            el.attrib.clear()
            for k, v in reversed(items):
                el.set(k, v)
        return root

    for name in (SLIDE1, CHART1, "ppt/presentation.xml"):
        data = _rewrite_xml(data, name, reverse)
    return data


def prefix_rename(data: bytes) -> bytes:
    renames = {
        SLIDE1: {"a": "dml", "p": "pml", "r": "rel"},
        CHART1: {"c": "chart", "c14": "c2010", "mc": "compat"},
        "docProps/core.xml": {"dcterms": "dct", "xsi": "schema"},
    }
    for name, rename in renames.items():
        data = _rewrite_xml(
            data, name, lambda root, r=rename: _rebuild(root, r, hoist=False)
        )
    return data


def declaration_placement(data: bytes) -> bytes:
    return _rewrite_xml(data, CHART1, lambda root: _rebuild(root, {}, hoist=True))


def default_vs_override(data: bytes) -> bytes:
    root = etree.fromstring(member(data, CT))
    default = root.find(f"{{{CT_NS}}}Default[@Extension='jpeg']")
    assert default is not None
    root.remove(default)
    for info, _ in members(data):
        if info.filename.endswith(".jpeg"):
            override = etree.SubElement(root, f"{{{CT_NS}}}Override")
            override.set("PartName", "/" + info.filename)
            override.set("ContentType", default.get("ContentType"))
    xml = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    return edit(data, {CT: xml})


def member_order(data: bytes) -> bytes:
    return pack(list(reversed(members(data))))


POSITIVES: dict[str, Mutant] = {
    "attribute_reorder": Mutant("cht-charts.pptx", attribute_reorder),
    "prefix_rename": Mutant("cht-charts.pptx", prefix_rename),
    "declaration_placement": Mutant("cht-charts.pptx", declaration_placement),
    "default_vs_override": Mutant("cht-charts.pptx", default_vs_override),
    "member_order": Mutant("cht-charts.pptx", member_order),
}
