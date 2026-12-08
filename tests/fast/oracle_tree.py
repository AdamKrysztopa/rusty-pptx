"""Oracle side of the FAST differential test: the deck tree python-pptx 1.0.2 reports.

Runs as `.venv-oracle/bin/python -I tests/fast/oracle_tree.py PATH [OUT]` and prints JSON (to OUT when given). It imports
python-pptx and the standard library only. Every read here avoids a python-pptx accessor that
creates a missing element (`prs.core_properties`, `shape.text_frame` on a body-less shape,
`run.font`, `paragraph.level`); `main` snapshots every part before the walk and after it and
reports the parts that changed.
"""

from __future__ import annotations

import json
import sys

from pptx import Presentation
from pptx.chart.plot import PlotFactory
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.table import Table
from pptx.text.text import TextFrame

NOT_UP = "__oracle_error__"

BULLETS = {
    qn("a:buNone"): None,
    qn("a:buChar"): "char",
    qn("a:buAutoNum"): "autonum",
    qn("a:buBlip"): "blip",
}
PLACEHOLDER_TYPES = frozenset(
    [
        "body",
        "chart",
        "clipArt",
        "ctrTitle",
        "dgm",
        "dt",
        "ftr",
        "hdr",
        "media",
        "obj",
        "pic",
        "sldImg",
        "sldNum",
        "subTitle",
        "tbl",
        "title",
    ]
)
# the master placeholder a layout placeholder of each type inherits from
MASTER_TYPE = {
    **dict.fromkeys(
        ["body", "chart", "clipArt", "dgm", "media", "obj", "pic", "subTitle", "tbl"],
        "body",
    ),
    "ctrTitle": "title",
    "title": "title",
    "dt": "dt",
    "ftr": "ftr",
    "sldNum": "sldNum",
}
TX_STYLE = {
    **dict.fromkeys(("title", "ctrTitle"), "p:titleStyle"),
    **dict.fromkeys(("dt", "ftr", "sldNum", "hdr"), "p:otherStyle"),
}


def rel_signature(rels):
    return sorted(
        (
            rel.rId,
            rel.reltype,
            bool(rel.is_external),
            rel.target_ref if rel.is_external else id(rel.target_part),
        )
        for rel in rels
    )


def snapshot(prs):
    """Every part's name, bytes and relationships, and the package relationships."""
    pkg = prs.part.package
    return {
        "parts": {
            id(part): (str(part.partname), part.blob, rel_signature(part.rels.values()))
            for part in pkg.iter_parts()
        },
        "package": rel_signature(pkg._rels.values()),
    }


def changes(before, after):
    """What a walk did to the package: parts added or removed, bytes or relationships changed, and
    package relationships changed. A rename is reported by `renames`."""
    old, new = before["parts"], after["parts"]
    found = {f"added {new[k][0]}" for k in new if k not in old}
    found |= {f"removed {old[k][0]}" for k in old if k not in new}
    for key in old.keys() & new.keys():
        if old[key][1] != new[key][1]:
            found.add(f"bytes {old[key][0]}")
        if old[key][2] != new[key][2]:
            found.add(f"relationships {old[key][0]}")
    if before["package"] != after["package"]:
        found.add("package relationships")
    return sorted(found)


def renames(before, after):
    old, new = before["parts"], after["parts"]
    return sorted(old[k][0] for k in old.keys() & new.keys() if old[k][0] != new[k][0])


def rel_tree(part_or_pkg_rels):
    out = []
    for rel in part_or_pkg_rels:
        target = rel.target_ref if rel.is_external else str(rel.target_part.partname)
        out.append(
            {
                "_": "Relationship",
                "r_id": rel.rId,
                "reltype": rel.reltype,
                "target": target,
                "is_external": bool(rel.is_external),
            }
        )
    return out


def package_tree(prs):
    """Parts and package relationships, read before `prs.slides` renames any slide part."""
    pkg = prs.part.package
    parts = []
    for part in pkg.iter_parts():
        parts.append(
            {
                "_": "Part",
                "partname": str(part.partname),
                "content_type": part.content_type,
                "relationships": rel_tree(part.rels.values()),
            }
        )
    return parts, rel_tree(pkg._rels.values())


def core_tree(prs):
    pkg = prs.part.package
    if not any(r.reltype == RT.CORE_PROPERTIES for r in pkg._rels.values()):
        return None
    cp = prs.core_properties

    def stamp(value):
        return None if value is None else value.isoformat()

    return {
        "_": "CoreProperties",
        "title": cp.title,
        "subject": cp.subject,
        "author": cp.author,
        "keywords": cp.keywords,
        "comments": cp.comments,
        "category": cp.category,
        "last_modified_by": cp.last_modified_by,
        "content_status": cp.content_status,
        "identifier": cp.identifier,
        "language": cp.language,
        "version": cp.version,
        "revision": cp.revision,
        "created": stamp(cp.created),
        "modified": stamp(cp.modified),
        "last_printed": stamp(cp.last_printed),
    }


# ---- bullets: python-pptx has no accessor for them, so this reads the XML as the file has it


def integer(text, default=None):
    try:
        return int(text)
    except (TypeError, ValueError):
        return default


def bullet_element(holder):
    """The first of the four bullet elements `holder` declares, else None."""
    if holder is None:
        return None
    return next((child for child in holder if child.tag in BULLETS), None)


def bullet_of(p, styles):
    """The marker of paragraph `p`: its own `a:pPr` decides, else the first of `styles` that
    declares one at the paragraph's level. `a:buNone` decides as much as a marker does."""
    pPr = p.pPr
    found = bullet_element(pPr)
    if found is None:
        level = 0 if pPr is None else integer(pPr.get("lvl"), 0)
        tag = qn(f"a:lvl{min(max(level, 0), 8) + 1}pPr")
        for style in styles:
            found = None if style is None else bullet_element(style.find(tag))
            if found is not None:
                break
    if found is None or BULLETS[found.tag] is None:
        return None
    kind = BULLETS[found.tag]
    numbered = kind == "autonum"
    return {
        "_": "Bullet",
        "kind": kind,
        "char": found.get("char") if kind == "char" else None,
        "scheme": found.get("type") if numbered else None,
        "start_at": integer(found.get("startAt")) if numbered else None,
    }


def list_style(shape_element):
    body = None if shape_element is None else shape_element.find(qn("p:txBody"))
    return None if body is None else body.find(qn("a:lstStyle"))


def ph_of(element):
    first = next((c for c in element if isinstance(c.tag, str)), None)
    return None if first is None else first.find(f"{qn('p:nvPr')}/{qn('p:ph')}")


def ph_type(ph):
    kind = ph.get("type", "obj")
    return kind if kind in PLACEHOLDER_TYPES else "obj"


def related(part, reltype):
    try:
        return part.part_related_by(reltype)
    except (KeyError, ValueError):
        return None


class Walker:
    def __init__(self, prs, slide_partnames):
        self.prs = prs
        self.slide_partnames = slide_partnames
        self.placeholders = {}

    # ---- style chains

    def placeholders_of(self, part):
        found = self.placeholders.get(part)
        if found is None:
            tree = part._element.find(f"{qn('p:cSld')}/{qn('p:spTree')}")
            shapes = () if tree is None else tree.iter_shape_elms()
            pairs = ((shape, ph_of(shape)) for shape in shapes)
            found = [
                (integer(ph.get("idx"), 0), ph_type(ph), shape)
                for shape, ph in pairs
                if ph is not None
            ]
            self.placeholders[part] = found
        return found

    def inherited_styles(self, element, part):
        """What a slide shape's paragraphs inherit from after its own list style."""
        ph = ph_of(element)
        if ph is None:
            return (self.prs.part._element.find(qn("p:defaultTextStyle")),)
        layout = related(part, RT.SLIDE_LAYOUT)
        if layout is None:
            return ()
        master = related(layout, RT.SLIDE_MASTER)
        idx, kind = integer(ph.get("idx"), 0), ph_type(ph)
        styles = []
        match = next((e for e in self.placeholders_of(layout) if e[0] == idx), None)
        if match is not None:
            _, kind, shape = match
            styles.append(list_style(shape))
            wanted = MASTER_TYPE.get(kind)
            if wanted and master is not None:
                base = next(
                    (s for _, t, s in self.placeholders_of(master) if t == wanted), None
                )
                styles.append(list_style(base))
        if master is not None:
            name = TX_STYLE.get(kind, "p:bodyStyle")
            styles.append(master._element.find(f"{qn('p:txStyles')}/{qn(name)}"))
        return tuple(styles)

    # ---- text

    def run_tree(self, run, addr, part):
        r = run._r
        rPr = r.rPr
        bold = italic = size = font_name = hyperlink = None
        underline = None
        if rPr is not None:
            bold, italic = rPr.b, rPr.i
            u = rPr.get("u")
            underline = (
                None
                if u is None
                else False
                if u == "none"
                else True
                if u == "sng"
                else u
            )
            sz = rPr.sz
            size = None if sz is None else int(sz) * 127
            latin = rPr.latin
            font_name = None if latin is None else latin.typeface
            hlink = rPr.hlinkClick
            if hlink is not None:
                rid = hlink.rId
                if rid and rid in part.rels:
                    rel = part.rels[rid]
                    hyperlink = (
                        rel.target_ref
                        if rel.is_external
                        else str(rel.target_part.partname)
                    )
        return {
            "_": "Run",
            **addr,
            "text": run.text,
            "bold": bold,
            "italic": italic,
            "underline": underline,
            "size": size,
            "font_name": font_name,
            "hyperlink": hyperlink,
        }

    def frame_tree(self, tf, addr, part, inherited=()):
        own = tf._txBody.find(qn("a:lstStyle"))
        styles = (own, *inherited)
        paragraphs = []
        for p_idx, para in enumerate(tf.paragraphs):
            p = para._p
            pPr = p.pPr
            level = 0 if pPr is None else pPr.lvl
            p_addr = {**addr, "path": [*addr["path"], p_idx]}
            runs = [
                self.run_tree(run, {**p_addr, "path": [*p_addr["path"], r_idx]}, part)
                for r_idx, run in enumerate(para.runs)
            ]
            paragraphs.append(
                {
                    "_": "Paragraph",
                    **p_addr,
                    "level": level,
                    "text": para.text,
                    "runs": runs,
                    "bullet": bullet_of(p, styles),
                }
            )
        return {"_": "TextFrame", "paragraphs": paragraphs}

    # ---- shapes

    def kind(self, shape):
        try:
            st = shape.shape_type
        except NotImplementedError:
            return "UNKNOWN"
        if st is None:
            return "UNKNOWN"
        return MSO_SHAPE_TYPE(st).name

    def picture_tree(self, shape, part):
        blip = shape._element.xpath("./p:blipFill/a:blip")
        r_id = blip[0].get(qn("r:embed")) if blip else None
        partname = content_type = None
        if r_id is not None and r_id in part.rels:
            rel = part.rels[r_id]
            if not rel.is_external:
                partname = str(rel.target_part.partname)
                content_type = rel.target_part.content_type
        return {
            "_": "Picture",
            "r_id": r_id,
            "partname": partname,
            "content_type": content_type,
        }

    def table_tree(self, tbl_el, shape, addr, part):
        table = Table(tbl_el, shape)
        rows = []
        for r_idx, row in enumerate(table.rows):
            cells = []
            for c_idx, cell in enumerate(row.cells):
                tc = cell._tc
                c_addr = {**addr, "path": [*addr["path"], r_idx, c_idx]}
                tf = None
                if tc.txBody is not None:
                    tf = self.frame_tree(cell.text_frame, c_addr, part)
                cells.append(
                    {
                        "_": "Cell",
                        **c_addr,
                        "text_frame": tf,
                        "is_merge_origin": bool(cell.is_merge_origin),
                        "is_spanned": bool(cell.is_spanned),
                        "span_height": cell.span_height,
                        "span_width": cell.span_width,
                    }
                )
            rows.append({"_": "Row", "height": int(row.height), "cells": cells})
        return {
            "_": "Table",
            "column_widths": [int(col.width) for col in table.columns],
            "rows": rows,
        }

    def chart_tree(self, shape, addr, part):
        chart_el = shape._element.xpath("./a:graphic/a:graphicData/c:chart")
        if not chart_el:
            return None
        r_id = chart_el[0].get(qn("r:id"))
        if r_id is None or r_id not in part.rels:
            return None
        chart_part = part.rels[r_id].target_part
        chart = chart_part.chart
        try:
            chart_type = chart.chart_type.name
        except (ValueError, IndexError, NotImplementedError):
            chart_type = None
        plots = []
        plot_area = chart._chartSpace.chart.plotArea
        for x_chart in plot_area.iter_xCharts():
            try:
                plot = PlotFactory(x_chart, chart)
            except ValueError:
                continue
            p_addr = {**addr, "path": [*addr["path"], len(plots)]}
            cats = plot.categories
            categories = {
                "_": "Categories",
                "labels": [c.label for c in cats],
                "depth": cats.depth,
                "flattened_labels": [list(t) for t in cats.flattened_labels],
            }
            series = []
            try:
                sers = list(plot.series)
            except NotImplementedError:
                sers = []
            for s_idx, ser in enumerate(sers):
                s_addr = {**p_addr, "path": [*p_addr["path"], s_idx]}
                series.append(
                    {
                        "_": "Series",
                        **s_addr,
                        "name": ser.name,
                        "index": ser.index,
                        "values": numbers(list(ser.values)),
                        "x_values": numbers(cache_values(ser._element, "c:xVal")),
                        "bubble_sizes": numbers(
                            cache_values(ser._element, "c:bubbleSize")
                        ),
                    }
                )
            plots.append(
                {
                    "_": "Plot",
                    **p_addr,
                    "kind": type(plot).__name__,
                    "categories": categories,
                    "series": series,
                }
            )
        return {
            "_": "Chart",
            "partname": str(chart_part.partname),
            "chart_type": chart_type,
            "plots": plots,
            "title": chart_title(chart),
        }

    def shape_tree(self, shape, addr, part, inherit):
        el = shape._element
        ph = None
        if el.has_ph_elm:
            fmt = shape.placeholder_format
            ph = {"_": "Placeholder", "type": fmt.type.name, "idx": fmt.idx}
        tf = None
        if el.tag == qn("p:sp") and el.txBody is not None:
            inherited = self.inherited_styles(el, part)
            tf = self.frame_tree(shape.text_frame, addr, part, inherited)
        table = None
        chart = None
        picture = None
        children = []
        if el.tag == qn("p:graphicFrame"):
            tbl = el.xpath("./a:graphic/a:graphicData/a:tbl")
            if tbl:
                table = self.table_tree(tbl[0], shape, addr, part)
            chart = self.chart_tree(shape, addr, part)
        elif el.tag == qn("p:pic"):
            picture = self.picture_tree(shape, part)
        elif el.tag == qn("p:grpSp"):
            for idx, child in enumerate(shape.shapes):
                children.append(
                    self.shape_tree(
                        child, {**addr, "path": [*addr["path"], idx]}, part, inherit
                    )
                )
        rot = shape.rotation
        return {
            "_": "Shape",
            **addr,
            "shape_id": shape.shape_id,
            "name": shape.name,
            "kind": self.kind(shape),
            "left": inherit(shape, "left"),
            "top": inherit(shape, "top"),
            "width": inherit(shape, "width"),
            "height": inherit(shape, "height"),
            "rotation": rot,
            "placeholder": ph,
            "text_frame": tf,
            "table": table,
            "chart": chart,
            "picture": picture,
            "shapes": children,
            **attributes_of(el),
        }

    # ---- slides

    def notes_tree(self, slide, index, slide_id):
        if not slide.has_notes_slide:
            return None
        ns = slide.notes_slide
        tf = None
        ph = ns.notes_placeholder
        if ph is not None:
            spTree = ns._element.cSld.spTree
            path = [list(spTree.iter_shape_elms()).index(ph._element)]
            addr = {"slide_index": index, "slide_id": slide_id, "path": path}
            if ph._element.txBody is None:
                tf = empty_frame(addr)
            else:
                tf = self.frame_tree(ph.text_frame, addr, ns.part)
        return {"_": "Notes", "partname": str(ns.part.partname), "text_frame": tf}

    def slide_tree(self, index, slide, slide_id=None):
        if slide_id is None:
            slide_id = slide.slide_id
        part = slide.part
        shapes = []
        for idx, shape in enumerate(slide.shapes):
            addr = {"slide_index": index, "slide_id": slide_id, "path": [idx]}
            shapes.append(self.shape_tree(shape, addr, part, effective))
        try:
            layout = slide.slide_layout
            layout_partname, layout_name = str(layout.part.partname), layout.name
        except KeyError:
            layout_partname = layout_name = None
        return {
            "_": "Slide",
            "index": index,
            "slide_id": slide_id,
            "partname": self.slide_partnames[index],
            "name": slide.name,
            "layout_partname": layout_partname,
            "layout_name": layout_name,
            "shapes": shapes,
            "notes": self.notes_tree(slide, index, slide_id),
            "relationships": rel_tree(part.rels.values()),
            "hidden": is_hidden_slide(slide),
        }


def chart_title(chart):
    """`chart.chart_title.text_frame.text` without the `c:tx` that read adds to a title that has
    none: `None` without a title, `""` without rich text."""
    if not chart.has_title:
        return None
    rich = chart._chartSpace.chart.title.find(f"{qn('c:tx')}/{qn('c:rich')}")
    if rich is None:
        return ""
    return TextFrame(rich, None).text


def xsd_int(text):
    """`int(str_value)`, as python-pptx's `XsdUnsignedInt` reads it; `None` where it raises."""
    try:
        return None if text is None else int(text)
    except ValueError:
        return None


def section_trees(prs):
    """`p14:sectionLst` as the file has it; python-pptx has no accessor for sections."""
    p14 = "{http://schemas.microsoft.com/office/powerpoint/2010/main}"
    lists = [
        found
        for ext in prs.part._element.findall(f"{qn('p:extLst')}/{qn('p:ext')}")
        for found in ext.findall(f"{p14}sectionLst")[:1]
    ]
    out = []
    for section in lists[0].findall(f"{p14}section") if lists else ():
        members = section.find(f"{p14}sldIdLst")
        entries = () if members is None else members.findall(f"{p14}sldId")
        texts = (entry.get("id") for entry in entries)
        slide_ids = [value for value in map(xsd_int, texts) if value is not None]
        out.append(
            {
                "_": "Section",
                "section_id": section.get("id"),
                "name": section.get("name"),
                "slide_ids": slide_ids,
            }
        )
    return out


def collapsed(value):
    """An attribute as `xsd:boolean` reads it, its XML white space collapsed."""
    return None if value is None else value.strip(" \t\r\n")


def is_hidden_slide(slide):
    return collapsed(slide._element.get("show")) in ("0", "false")


def attributes_of(el):
    """The shape's own `p:cNvPr` as the file has it; python-pptx has no accessor for these."""
    found = el.xpath("./*[1]/p:cNvPr")
    get = found[0].get if found else lambda name: None
    return {
        "hidden": collapsed(get("hidden")) in ("1", "true"),
        "alt_text": get("descr"),
        "alt_title": get("title"),
    }


def empty_frame(addr):
    """What `text_frame` answers for a shape with no `p:txBody`, without adding one: python-pptx
    adds `<p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody>`, a frame of one empty paragraph
    (probe: `len(paragraphs) == 1`, `text == ''`, no runs, `pPr` None)."""
    return {
        "_": "TextFrame",
        "paragraphs": [
            {
                "_": "Paragraph",
                **addr,
                "path": [*addr["path"], 0],
                "level": 0,
                "text": "",
                "runs": [],
                "bullet": None,
            }
        ],
    }


def effective(shape, attr):
    try:
        value = getattr(shape, attr)
    except KeyError:
        return None
    return None if value is None else int(value)


def numbers(values):
    """A series cache as the walk reports it; a JSON measurement replaces this."""
    return values


def cache_values(ser_el, tag):
    """A series' `c:xVal` or `c:bubbleSize` cache the way `series.values` reads `c:yVal`; `None`
    when the source is absent or, for X, a string cache (plan A4: X values are numbers)."""
    holder = ser_el.find(qn(tag))
    if holder is None:
        return None
    if tag == "c:xVal" and holder.xpath("./c:strRef|./c:strLit|./c:multiLvlStrRef"):
        return None
    counts = holder.xpath(".//c:ptCount/@val")
    if not counts:
        return []
    try:
        count = int(counts[0])
    except ValueError:
        return []
    out = []
    for idx in range(count):
        pts = holder.xpath(f".//c:pt[@idx={idx}]")
        if not pts:
            out.append(None)
            continue
        v = pts[0].xpath("./c:v")
        out.append(float(v[0].text) if v else None)
    return out


def walk_deck(prs, timed=False):
    """The deck tree. Parts and relationships are read before `prs.slides` can rename a part.
    `timed` is the walk a benchmark measures: slides come straight from the slide list, so no
    part is renamed, each slide id from its `p:sldId` entry, and the tree ends in the empty
    `diagnostics` list the FAST tree has."""
    parts, relationships = package_tree(prs)
    core = core_tree(prs)
    sld_id_lst = prs.part._element.sldIdLst
    entries = [] if sld_id_lst is None else list(sld_id_lst)
    listed = [prs.part.related_part(e.rId) for e in entries]
    sldSz = prs.part._element.sldSz
    walker = Walker(prs, [str(part.partname) for part in listed])
    if sld_id_lst is None:
        slides = []
    elif timed:
        slides = [
            walker.slide_tree(i, part.slide, entry.id)
            for i, (entry, part) in enumerate(zip(entries, listed))
        ]
    else:
        slides = [walker.slide_tree(i, s, None) for i, s in enumerate(prs.slides)]
    tree = {
        "_": "Deck",
        "schema_version": 1,
        "slide_width": None if sldSz is None else int(sldSz.cx),
        "slide_height": None if sldSz is None else int(sldSz.cy),
        "core_properties": core,
        "slides": slides,
        "parts": parts,
        "relationships": relationships,
    }
    if timed:
        tree["diagnostics"] = []
    tree["sections"] = section_trees(prs)
    return tree


def tree_of(prs):
    """The deck tree of an open presentation, with no snapshot of the package around it."""
    return walk_deck(prs)


def deck_tree(path):
    prs = Presentation(path)
    before = snapshot(prs)
    tree = tree_of(prs)
    after = snapshot(prs)
    changed = changes(before, after)
    renamed = renames(before, after)
    return {"tree": tree, "changed_parts": changed, "renamed_parts": renamed}


def bench_tree(path):
    """The full tree for a measurement: no mutation snapshots."""
    return walk_deck(Presentation(path), timed=True)


if __name__ == "__main__":
    result = deck_tree(sys.argv[1])
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w") as sink:
            json.dump(result, sink, allow_nan=False)
    else:
        json.dump(result, sys.stdout, allow_nan=False)
