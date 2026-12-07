"""Oracle side of the FP6 differential test: what python-pptx 1.0.2 and `zipfile` report of a deck.

Runs as `.venv-oracle/bin/python -I tests/fast/oracle_fp6.py OUT PATH...` and writes, for every
PATH, a JSON object with `inventory`, `metadata`, `thumbnail` (base64 or null), `media_bytes`
(sha256 of each media member) and `changed_parts` (what the reads did to the package). It imports
python-pptx and the standard library only. No accessor that creates an element is called:
`prs.core_properties` only on a package that already has the part, `prs.slides` never.

    python -I tests/fast/oracle_fp6.py --probe-missing-core PATH

prints what python-pptx does to a deck without core properties when `core_properties` is read.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import pathlib
import sys
import zipfile

from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.table import Table

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("oracle_tree", HERE / "oracle_tree.py")
tree = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tree)

MEDIA_TYPES = ("image/", "audio/", "video/")
MEDIA_RELS = {RT.IMAGE, RT.AUDIO, RT.VIDEO, RT.MEDIA}
EMPTY_PROPERTIES = {
    **dict.fromkeys(
        (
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
        ),
        "",
    ),
    "revision": 0,
    "created": None,
    "modified": None,
    "last_printed": None,
}


def frame_fonts(tx_body, fonts):
    for p in tx_body.findall(qn("a:p")):
        for r in p.findall(qn("a:r")):
            rPr = r.find(qn("a:rPr"))
            latin = None if rPr is None else rPr.find(qn("a:latin"))
            face = None if latin is None else latin.get("typeface")
            if face:
                fonts.add(face)


def walk(shapes, kinds, fonts, walker):
    for shape in shapes:
        kind = walker.kind(shape)
        kinds[kind] = kinds.get(kind, 0) + 1
        el = shape._element
        if el.tag == qn("p:sp") and el.txBody is not None:
            frame_fonts(el.txBody, fonts)
        elif el.tag == qn("p:graphicFrame"):
            tbl = el.xpath("./a:graphic/a:graphicData/a:tbl")
            if tbl:
                for row in Table(tbl[0], shape).rows:
                    for cell in row.cells:
                        if cell._tc.txBody is not None:
                            frame_fonts(cell._tc.txBody, fonts)
        elif el.tag == qn("p:grpSp"):
            walk(shape.shapes, kinds, fonts, walker)


def is_thumbnail_name(name):
    head, _, tail = name.partition("/docProps/thumbnail.")
    return head == "" and tail != "" and "/" not in tail


def media_parts(pkg):
    wanted = {}
    thumbnails = set()
    parts = list(pkg.iter_parts())
    holders = [pkg._rels.values()] + [part.rels.values() for part in parts]
    for rels in holders:
        for rel in rels:
            if rel.is_external:
                continue
            if rel.reltype in MEDIA_RELS:
                wanted[str(rel.target_part.partname)] = rel.target_part
            elif rel.reltype == RT.THUMBNAIL:
                thumbnails.add(str(rel.target_part.partname))
    for part in parts:
        name = str(part.partname)
        if part.content_type.lower().startswith(MEDIA_TYPES):
            wanted[name] = part
    return [
        wanted[name]
        for name in sorted(wanted)
        if name not in thumbnails and not is_thumbnail_name(name)
    ]


def inventory_of(path, prs):
    walker = tree.Walker(prs, [])
    pkg = prs.part.package
    kinds, fonts, layouts = {}, set(), set()
    slides = notes = 0
    sld_id_lst = prs.part._element.sldIdLst
    for entry in [] if sld_id_lst is None else sld_id_lst:
        if entry.rId not in prs.part.rels:
            continue
        slide = prs.part.related_part(entry.rId).slide
        slides += 1
        walk(slide.shapes, kinds, fonts, walker)
        try:
            layout = slide.slide_layout
            layouts.add((str(layout.part.partname), layout.name))
        except KeyError:
            pass
        notes += bool(slide.has_notes_slide)
    links = set()
    for rels in [pkg._rels.values()] + [p.rels.values() for p in pkg.iter_parts()]:
        links.update(rel.target_ref for rel in rels if rel.is_external)
    sizes = {}
    selected = media_parts(pkg)
    with zipfile.ZipFile(path) as z:
        for part in selected:
            info = z.getinfo(str(part.partname).lstrip("/"))
            sizes[str(part.partname)] = (info.compress_size, info.file_size)
    sld_sz = prs.part._element.sldSz
    return {
        "slide_count": slides,
        "slide_width": None if sld_sz is None else int(sld_sz.cx),
        "slide_height": None if sld_sz is None else int(sld_sz.cy),
        "layouts_used": [list(pair) for pair in sorted(layouts)],
        "fonts_used": sorted(fonts),
        "shape_counts": [[k, kinds[k]] for k in sorted(kinds)],
        "media": [
            {
                "partname": str(part.partname),
                "content_type": part.content_type,
                "compressed_size": sizes[str(part.partname)][0],
                "stored_size": sizes[str(part.partname)][1],
                "output_name": None,
            }
            for part in selected
        ],
        "external_links": sorted(links),
        "has_notes_count": notes,
    }


def metadata_of(prs):
    pkg = prs.part.package
    if not any(rel.reltype == RT.CORE_PROPERTIES for rel in pkg._rels.values()):
        return dict(EMPTY_PROPERTIES)
    found = tree.core_tree(prs)
    found.pop("_")
    return found


def thumbnail_of(path):
    with zipfile.ZipFile(path) as z:
        names = [
            n
            for n in z.namelist()
            if n.startswith("docProps/thumbnail.") and "/" not in n[len("docProps/") :]
        ]
        if not names:
            return None
        assert len(names) == 1, names
        return base64.b64encode(z.read(names[0])).decode("ascii")


def media_hashes(path, inventory):
    out = {}
    with zipfile.ZipFile(path) as z:
        for item in inventory["media"]:
            out[item["partname"]] = hashlib.sha256(
                z.read(item["partname"].lstrip("/"))
            ).hexdigest()
    return out


def report(path):
    prs = Presentation(path)
    before = tree.snapshot(prs)
    inventory = inventory_of(path, prs)
    metadata = metadata_of(prs)
    after = tree.snapshot(prs)
    return {
        "inventory": inventory,
        "metadata": metadata,
        "thumbnail": thumbnail_of(path),
        "media_bytes": media_hashes(path, inventory),
        "changed_parts": tree.changes(before, after),
        "renamed_parts": tree.renames(before, after),
    }


def probe_missing_core(path):
    prs = Presentation(path)
    pkg = prs.part.package
    had = any(rel.reltype == RT.CORE_PROPERTIES for rel in pkg._rels.values())
    cp = prs.core_properties
    has = any(rel.reltype == RT.CORE_PROPERTIES for rel in pkg._rels.values())
    return {
        "had_part": had,
        "has_part_after_read": has,
        "title": cp.title,
        "last_modified_by": cp.last_modified_by,
        "revision": cp.revision,
        "modified_is_set": cp.modified is not None,
    }


if __name__ == "__main__":
    if sys.argv[1] == "--probe-missing-core":
        print(json.dumps(probe_missing_core(sys.argv[2])))
        sys.exit(0)
    result = {}
    for path in sys.argv[2:]:
        try:
            result[path] = report(path)
        except Exception as exc:  # noqa: BLE001 - one bad deck is reported, not fatal
            result[path] = {"error": f"{type(exc).__name__}: {exc}"}
    with open(sys.argv[1], "w") as sink:
        json.dump(result, sink, allow_nan=False)
