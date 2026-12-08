"""Shared by the slide-operation tests: the decks, ZIP and XML readers that stand apart from the
code under test, and the checks that a package is whole."""

from __future__ import annotations

import copy
import itertools
import pathlib
import posixpath
import subprocess
import zipfile
from xml.etree import ElementTree as ET

from tests.fast import support

MAKE = support.REPO / "tests" / "fast" / "make_slide_fixtures.py"

PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
RT_SLIDE = RT + "slide"
RT_MASTER = RT + "slideMaster"
RT_LAYOUT = RT + "slideLayout"
RT_NOTES = RT + "notesSlide"
RT_NOTES_MASTER = RT + "notesMaster"
RT_IMAGE = RT + "image"
RT_PACKAGE = RT + "package"
RT_THEME = RT + "theme"
RT_COMMENTS = RT + "comments"
RT_AUTHORS = RT + "commentAuthors"
RT_CUSTOM_XML = RT + "customXml"
RT_VIEW_PROPS = RT + "viewProps"
RT_OFFICE_DOCUMENT = RT + "officeDocument"
RT_CUSTOM_XML_PROPS = RT + "customXmlProps"
RT_THUMBNAIL = (
    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"
)

CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
CT_COMMENTS = (
    "application/vnd.openxmlformats-officedocument.presentationml.comments+xml"
)
CT_AUTHORS = (
    "application/vnd.openxmlformats-officedocument.presentationml.commentAuthors+xml"
)
CT_CUSTOM_XML_PROPS = (
    "application/vnd.openxmlformats-officedocument.customXmlProperties+xml"
)


def build_decks(directory, *, sdk_clean=False) -> dict[str, pathlib.Path]:
    flags = ["--sdk-clean"] if sdk_clean else []
    subprocess.run(
        [support.oracle_python(), "-I", str(MAKE), str(directory), *flags], check=True
    )
    return {p.stem: p for p in pathlib.Path(directory).glob("*.pptx")}


class Pkg:
    """A package read with `zipfile` and ElementTree only."""

    def __init__(self, path):
        self.path = path
        with zipfile.ZipFile(path) as z:
            self.infos = z.infolist()
            self.members = {i.filename: z.read(i) for i in self.infos}
        self.names = [i.filename for i in self.infos]
        types = ET.fromstring(self.members["[Content_Types].xml"])
        self.defaults = {
            d.get("Extension").lower(): d.get("ContentType")
            for d in types.findall(CT + "Default")
        }
        self.overrides = {
            o.get("PartName"): o.get("ContentType")
            for o in types.findall(CT + "Override")
        }

    def parts(self):
        return [
            "/" + n
            for n in self.names
            if n != "[Content_Types].xml" and not n.endswith(".rels")
        ]

    def ctype(self, part):
        if part in self.overrides:
            return self.overrides[part]
        ext = posixpath.splitext(part)[1][1:].lower()
        return self.defaults.get(ext)

    def rels_name(self, owner):
        if owner == "/":
            return "_rels/.rels"
        folder, name = posixpath.split(owner)
        return posixpath.join(folder, "_rels", name + ".rels")[1:]

    def rels(self, owner):
        """`[(rid, type, target, external)]` with the internal target as an absolute partname."""
        name = self.rels_name(owner)
        if name not in self.members:
            return []
        base = "/" if owner == "/" else posixpath.dirname(owner)
        out = []
        for rel in ET.fromstring(self.members[name]):
            external = rel.get("TargetMode") == "External"
            target = rel.get("Target")
            if not external:
                target = posixpath.normpath(posixpath.join(base, target))
            out.append((rel.get("Id"), rel.get("Type"), target, external))
        return out

    def related(self, owner, reltype):
        return [t for _, ty, t, ext in self.rels(owner) if ty == reltype and not ext]

    def xml(self, part):
        return ET.fromstring(self.members[part[1:]])

    def presentation(self):
        (target,) = [
            t for _, ty, t, _ in self.rels("/") if ty.endswith("/officeDocument")
        ]
        return target

    def slides(self):
        """The slide partnames in presentation order."""
        pres = self.presentation()
        by_rid = {rid: t for rid, _, t, _ in self.rels(pres)}
        lst = self.xml(pres).find(P + "sldIdLst")
        return (
            [by_rid[s.get(R + "id")] for s in lst.findall(P + "sldId")]
            if lst is not None
            else []
        )

    def slide_ids(self):
        lst = self.xml(self.presentation()).find(P + "sldIdLst")
        return [int(s.get("id")) for s in lst] if lst is not None else []

    def masters(self):
        pres = self.presentation()
        by_rid = {rid: t for rid, _, t, _ in self.rels(pres)}
        lst = self.xml(pres).find(P + "sldMasterIdLst")
        return [by_rid[s.get(R + "id")] for s in lst]

    def layouts(self, master):
        by_rid = {rid: t for rid, _, t, _ in self.rels(master)}
        lst = self.xml(master).find(P + "sldLayoutIdLst")
        return [by_rid[s.get(R + "id")] for s in lst]


def reachable(pkg: Pkg) -> set[str]:
    seen: set[str] = set()
    todo = ["/"]
    while todo:
        owner = todo.pop()
        for _, _, target, external in pkg.rels(owner):
            if not external and target not in seen:
                seen.add(target)
                todo.append(target)
    return seen


def is_xml(part: str) -> bool:
    return part.endswith((".xml", ".rels", ".vml"))


def check_package(pkg: Pkg, *, expect_min_master_id=None) -> dict[str, int]:
    """Every way a package can be torn that a reader of the ZIP can see; returns counts the
    callers use to show the check looked at something."""
    counts = {"rels": 0, "targets": 0, "references": 0, "backlinks": 0}
    assert len(pkg.names) == len({n.lower() for n in pkg.names}), "duplicate member"
    assert pkg.names[0] == "[Content_Types].xml"
    assert "/docProps/thumbnail.jpeg" not in pkg.parts()
    live = reachable(pkg)
    assert set(pkg.parts()) == live, (
        f"orphans {sorted(set(pkg.parts()) - live)} missing {sorted(live - set(pkg.parts()))}"
    )
    for part in pkg.parts():
        assert pkg.ctype(part), f"no content type for {part}"
    for owner in ["/", *pkg.parts()]:
        rels = pkg.rels(owner)
        rids = [r[0] for r in rels]
        assert len(rids) == len(set(rids)), f"duplicate rId in {owner}"
        counts["rels"] += len(rels)
        for _, _, target, external in rels:
            if not external:
                counts["targets"] += 1
                assert target in pkg.parts(), f"{owner} -> missing {target}"
        if owner != "/" and owner.endswith(".xml") or owner.endswith(".vml"):
            known = set(rids)
            for el in pkg.xml(owner).iter():
                for key, value in el.attrib.items():
                    if key.startswith(R) and value:
                        counts["references"] += 1
                        assert value in known, (
                            f"{owner}: {key}={value} has no relationship"
                        )
    for rels_name in [n for n in pkg.names if n.endswith(".rels")]:
        owner = (
            "/"
            if rels_name == "_rels/.rels"
            else "/"
            + posixpath.join(
                posixpath.dirname(posixpath.dirname(rels_name)),
                posixpath.basename(rels_name)[: -len(".rels")],
            )
        )
        assert owner == "/" or owner in pkg.parts(), f"orphan relationships {rels_name}"

    pres = pkg.presentation()
    registry = pkg.xml(pres).find(P + "notesMasterIdLst")
    registered = [] if registry is None else [e.get(R + "id") for e in registry]
    related = [rid for rid, ty, _, _ in pkg.rels(pres) if ty == RT_NOTES_MASTER]
    assert registered == related and len(related) <= 1, (registered, related)

    slides = pkg.slides()
    assert len(slides) == len(set(slides))
    ids = pkg.slide_ids()
    assert len(ids) == len(set(ids)) and all(256 <= i < 2**31 for i in ids)
    layout_set = set()
    lst = pkg.xml(pkg.presentation()).find(P + "sldMasterIdLst")
    master_ids = [int(m.get("id")) for m in lst]
    for master in pkg.masters():
        assert pkg.ctype(master).endswith("slideMaster+xml")
        by_rid = {r[0]: r[2] for r in pkg.rels(master)}
        for entry in pkg.xml(master).find(P + "sldLayoutIdLst"):
            layout = by_rid[entry.get(R + "id")]
            layout_set.add(layout)
            master_ids.append(int(entry.get("id")))
            assert pkg.related(layout, RT_MASTER) == [master]
            counts["backlinks"] += 1
    assert len(master_ids) == len(set(master_ids)), "master and layout ids collide"
    assert all(i >= 2**31 for i in master_ids)
    if expect_min_master_id is not None:
        assert min(master_ids) >= expect_min_master_id
    for slide in slides:
        (layout,) = pkg.related(slide, RT_LAYOUT)
        assert layout in layout_set, f"{slide} uses an unlisted layout"
        for notes in pkg.related(slide, RT_NOTES):
            assert slide in pkg.related(notes, RT_SLIDE), "notes without a backlink"
            (nm,) = pkg.related(notes, RT_NOTES_MASTER)
            assert nm in pkg.related(pkg.presentation(), RT_NOTES_MASTER)
            counts["backlinks"] += 1
        for jump in pkg.related(slide, RT_SLIDE):
            assert jump in slides, f"{slide} jumps to the dropped {jump}"
    for part in pkg.parts():
        if pkg.ctype(part).endswith("notesSlide+xml"):
            owners = [s for s in slides if part in pkg.related(s, RT_NOTES)]
            assert len(owners) == 1, f"{part} has {len(owners)} owners"
            for jump in pkg.related(part, RT_SLIDE):
                assert jump in slides
    return counts


def zip_edit(src, dst, *, replace=None, add=None, remove=()):
    """`src` rewritten with members replaced (by name, to new bytes), added or removed. Used
    for what python-pptx cannot make: comments, custom XML, a changed master."""
    replace = replace or {}
    add = add or {}
    with (
        zipfile.ZipFile(src) as zin,
        zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout,
    ):
        for info in zin.infolist():
            if info.filename in remove:
                continue
            zout.writestr(info.filename, replace.get(info.filename, zin.read(info)))
        for name, data in add.items():
            zout.writestr(name, data)
    return dst


def add_relationship(
    pkg_bytes: dict, owner_rels: str, rid: str, reltype: str, target: str
):
    """`pkg_bytes[owner_rels]` with one more relationship appended."""
    text = pkg_bytes[owner_rels].decode()
    rel = f'<Relationship Id="{rid}" Type="{reltype}" Target="{target}"/>'
    return text.replace("</Relationships>", rel + "</Relationships>").encode()


def add_override(content_types: bytes, part: str, ctype: str) -> bytes:
    text = content_types.decode()
    item = f'<Override PartName="{part}" ContentType="{ctype}"/>'
    return text.replace("</Types>", item + "</Types>").encode()


COMMENT_AUTHORS = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<p:cmAuthorLst xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    b'<p:cmAuthor id="0" name="A Person" initials="AP" lastIdx="1" clrIdx="0"/></p:cmAuthorLst>'
)
COMMENTS = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<p:cmLst xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    b'<p:cm authorId="0" dt="2020-01-02T03:04:05.000" idx="1"><p:pos x="10" y="10"/>'
    b"<p:text>remark</p:text></p:cm></p:cmLst>"
)
CUSTOM_ITEM = (
    b'<?xml version="1.0" encoding="UTF-8"?><data xmlns="urn:fp12"><v>1</v></data>'
)


def item_props(item_id: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<ds:datastoreItem xmlns:ds="http://schemas.openxmlformats.org/officeDocument/2006/customXml" '
        f'ds:itemID="{item_id}"><ds:schemaRefs/></ds:datastoreItem>'
    ).encode()


def rewrite_members(src, dst, members: dict) -> None:
    """`src` with `members` (name to bytes) in place of its own: new names added, names `members`
    no longer holds removed."""
    with zipfile.ZipFile(src) as z:
        present = set(z.namelist())
    zip_edit(
        src,
        dst,
        replace={n: b for n, b in members.items() if n in present},
        add={n: b for n, b in members.items() if n not in present},
        remove=present - set(members),
    )


def read_members(src) -> dict:
    with zipfile.ZipFile(src) as z:
        return {n: z.read(n) for n in z.namelist()}


def with_comments(src, dst, slide=1):
    """`src` with a legacy comment on slide number `slide` and its author registry."""
    members = read_members(src)
    members["ppt/commentAuthors.xml"] = COMMENT_AUTHORS
    members["ppt/comments/comment1.xml"] = COMMENTS
    pres = "ppt/_rels/presentation.xml.rels"
    members[pres] = add_relationship(
        members, pres, "rId90", RT_AUTHORS, "commentAuthors.xml"
    )
    rels = f"ppt/slides/_rels/slide{slide}.xml.rels"
    members[rels] = add_relationship(
        members, rels, "rId91", RT_COMMENTS, "../comments/comment1.xml"
    )
    ct = add_override(
        members["[Content_Types].xml"], "/ppt/commentAuthors.xml", CT_AUTHORS
    )
    members["[Content_Types].xml"] = add_override(
        ct, "/ppt/comments/comment1.xml", CT_COMMENTS
    )
    rewrite_members(src, dst, members)
    return dst


def with_custom_xml(
    src,
    dst,
    *,
    item_id="{11111111-1111-1111-1111-111111111111}",
    owner="presentation",
    slide=1,
):
    """`src` with a custom XML store hung from the presentation or from slide number `slide`."""
    members = read_members(src)
    members["customXml/item1.xml"] = CUSTOM_ITEM
    members["customXml/itemProps1.xml"] = item_props(item_id)
    members["customXml/_rels/item1.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{RT_CUSTOM_XML_PROPS}" Target="itemProps1.xml"/></Relationships>'
    ).encode()
    if owner == "presentation":
        rels, target = "ppt/_rels/presentation.xml.rels", "../customXml/item1.xml"
    else:
        rels, target = (
            f"ppt/slides/_rels/slide{slide}.xml.rels",
            "../../customXml/item1.xml",
        )
    members[rels] = add_relationship(members, rels, "rId92", RT_CUSTOM_XML, target)
    members["[Content_Types].xml"] = add_override(
        members["[Content_Types].xml"], "/customXml/itemProps1.xml", CT_CUSTOM_XML_PROPS
    )
    rewrite_members(src, dst, members)
    return dst


def oracle_source(path) -> dict:
    """python-pptx's tree of an input, from a walk that changed and renamed nothing."""
    result = support.oracle(pathlib.Path(path))
    assert result["changed_parts"] == [] and result["renamed_parts"] == [], path
    return result["tree"]


def retarget(node, *, index, slide_id, rename, dropped):
    """`node` as it reads once its slide is slide `index` of the output under `slide_id`:
    partnames through `rename`, links to `dropped` partnames gone."""
    keep = {"index": index, "slide_id": slide_id, "rename": rename, "dropped": dropped}
    if isinstance(node, list):
        return [retarget(n, **keep) for n in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key == "slide_index" or (key == "index" and node.get("_") == "Slide"):
            out[key] = index
        elif key == "slide_id":
            out[key] = slide_id
        elif key == "hyperlink":
            out[key] = None if value in dropped else rename.get(value, value)
        elif key in ("partname", "layout_partname", "target") and isinstance(
            value, str
        ):
            out[key] = rename.get(value, value)
        elif key == "relationships":
            out[key] = [
                retarget(r, **keep)
                for r in value
                if not (r["reltype"] == RT_SLIDE and r["target"] in dropped)
            ]
        else:
            out[key] = retarget(value, **keep)
    return out


def presentation_of(tree: dict) -> str:
    (name,) = [
        r["target"] for r in tree["relationships"] if r["reltype"] == RT_OFFICE_DOCUMENT
    ]
    return name


def planned_tree(sources, picks, *, renames=None, merge=False) -> dict:
    """What the output that takes the slides `picks[i]` of `sources[i]` (python-pptx trees) must
    read as. `renames[i]` says where a part of source i lands when not under its own name:
    renamed, or the retained part it shares."""
    renames = renames or [{} for _ in sources]
    pres = presentation_of(sources[0])
    first = {p["partname"]: p for p in sources[0]["parts"]}
    used = {r["r_id"] for r in first[pres]["relationships"]}
    parts: dict[str, dict | None] = {pres: None}
    pres_rels: list[dict] = []
    slides: list[dict] = []
    notes_master = None

    def related(reltype, target):
        rid = next(f"rId{n}" for n in itertools.count(1) if f"rId{n}" not in used)
        used.add(rid)
        return {
            "_": "Relationship",
            "r_id": rid,
            "reltype": reltype,
            "target": target,
            "is_external": False,
        }

    for at, (tree, chosen, rename) in enumerate(zip(sources, picks, renames)):
        by_name = {p["partname"]: p for p in tree["parts"]}
        names = [tree["slides"][i]["partname"] for i in chosen]
        own = by_name[presentation_of(tree)]["relationships"]
        todo = []
        if at == 0:
            todo += [
                r["target"]
                for r in tree["relationships"]
                if r["reltype"] not in (RT_THUMBNAIL, RT_OFFICE_DOCUMENT)
                and not r["is_external"]
            ]
            for rel in own:
                if not rel["is_external"]:
                    if rel["reltype"] in (RT_VIEW_PROPS, RT_NOTES_MASTER):
                        continue
                    if rel["reltype"] == RT_SLIDE and rel["target"] not in names:
                        continue
                    todo.append(rel["target"])
                pres_rels.append(rel)
        else:
            for rel in own:
                target = rename.get(rel["target"], rel["target"])
                if rel["reltype"] == RT_MASTER and target not in parts:
                    pres_rels.append(related(RT_MASTER, target))
                    todo.append(rel["target"])
            for name in names:
                pres_rels.append(related(RT_SLIDE, rename.get(name, name)))
                todo.append(name)
        while todo:
            name = todo.pop()
            out = rename.get(name, name)
            if out in parts:
                continue
            rels = []
            for rel in by_name[name]["relationships"]:
                if not rel["is_external"]:
                    target = rel["target"]
                    if rel["reltype"] == RT_SLIDE and target not in names:
                        continue
                    if rel["reltype"] == RT_NOTES_MASTER and notes_master is None:
                        notes_master = (at, rename.get(target, target))
                    todo.append(target)
                    rel = {**rel, "target": rename.get(target, target)}
                rels.append(rel)
            parts[out] = {**by_name[name], "partname": out, "relationships": rels}
        dropped = {s["partname"] for s in tree["slides"]} - set(names)
        for i in chosen:
            slide = tree["slides"][i]
            slides.append(
                retarget(
                    copy.deepcopy(slide),
                    index=len(slides),
                    slide_id=256 + len(slides) if merge else slide["slide_id"],
                    rename=rename,
                    dropped=dropped,
                )
            )

    if notes_master is not None:
        at, target = notes_master
        rel = [
            r
            for r in first[pres]["relationships"]
            if at == 0 and r["reltype"] == RT_NOTES_MASTER
        ]
        pres_rels.append(rel[0] if rel else related(RT_NOTES_MASTER, target))
    parts[pres] = {**first[pres], "relationships": pres_rels}
    return {
        **sources[0],
        "slides": slides,
        "parts": list(parts.values()),
        "relationships": [
            r for r in sources[0]["relationships"] if r["reltype"] != RT_THUMBNAIL
        ],
    }


def assert_output(path, expected, diagnostics=()) -> dict:
    """The FAST reading of `path` is `expected`, with exactly `diagnostics`."""
    from rusty_pptx import fast

    actual = support.candidate_tree(fast.parse(path))
    assert actual["diagnostics"] == list(diagnostics)
    support.assert_same(actual, expected)
    return actual


def assert_oracle_reads(path, expected) -> None:
    """python-pptx reads the output as planned. Its walk changes nothing, and renames exactly
    the slide parts whose stored names are out of order."""
    rename = {
        slide["partname"]: f"/ppt/slides/slide{at}.xml"
        for at, slide in enumerate(expected["slides"], 1)
        if slide["partname"] != f"/ppt/slides/slide{at}.xml"
    }
    result = support.run_oracle(pathlib.Path(path))
    assert result["changed_parts"] == []
    assert result["renamed_parts"] == sorted(rename)
    view = copy.deepcopy(expected)
    for node in support.walk(view["slides"]):
        if node.get("hyperlink") in rename:
            node["hyperlink"] = rename[node["hyperlink"]]
        if node.get("_") == "Relationship" and node["target"] in rename:
            node["target"] = rename[node["target"]]
    support.assert_same(result["tree"], view)
    import rusty_pptx

    assert len(rusty_pptx.Presentation(str(path)).slides) == len(expected["slides"])
