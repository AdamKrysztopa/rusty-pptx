"""Read and edit decks authored elsewhere: walk every shape, restyle, delete and duplicate slides."""

from __future__ import annotations

import copy
import importlib

DECKS = (
    "shp-shapes",
    "shp-groupshape",
    "txt-text-frame",
    "txt-font-props",
    "tbl-cell",
    "ph-populated-placeholders",
    "dml-fill",
    "prs-notes",
)
RELATIONSHIPS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def main(pptx, out_dir, fixtures):
    def sub(name):
        return importlib.import_module(pptx.__name__ + "." + name)

    util = sub("util")
    shape_kinds = sub("enum.shapes").MSO_SHAPE_TYPE
    dml_color = sub("dml.color")
    lines = []
    outputs = []

    def walk(shapes):
        for shape in shapes:
            yield shape
            if shape.shape_type == shape_kinds.GROUP:
                yield from walk(shape.shapes)

    def frame_text(frame):
        return " / ".join(p.text for p in frame.paragraphs)

    def read(label, slide):
        for shape in walk(slide.shapes):
            kind = shape.shape_type
            parts = [
                "%s | id=%s name=%s kind=%s" % (label, shape.shape_id, shape.name, kind)
            ]
            if shape.is_placeholder:
                parts.append(
                    "ph=%s idx=%s"
                    % (shape.placeholder_format.type, shape.placeholder_format.idx)
                )
            if shape.has_text_frame and shape.text_frame.text:
                parts.append("text=%r" % frame_text(shape.text_frame))
                sizes = [
                    r.font.size for p in shape.text_frame.paragraphs for r in p.runs
                ]
                parts.append("sizes=%s" % sizes)
            if getattr(shape, "has_table", False) and shape.has_table:
                cells = [c.text for row in shape.table.rows for c in row.cells]
                parts.append("cells=%s" % cells)
            if getattr(shape, "has_chart", False) and shape.has_chart:
                parts.append("chart=%s" % shape.chart.chart_type)
            lines.append(" ; ".join(parts))
        if slide.has_notes_slide:
            lines.append(
                "%s | notes=%r" % (label, slide.notes_slide.notes_text_frame.text)
            )

    def restyle(slide, serial):
        for shape in walk(slide.shapes):
            serial += 1
            if shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    for run in paragraph.runs:
                        run.font.name = "Arial"
                        run.font.size = util.Pt(12 + serial % 6)
                        run.font.bold = bool(serial % 2)
                        run.font.color.rgb = dml_color.RGBColor(0x1F, 0x4E, 0x79)
            kind = shape.shape_type
            if kind in (shape_kinds.AUTO_SHAPE, shape_kinds.TEXT_BOX):
                shape.fill.solid()
                shape.fill.fore_color.rgb = dml_color.RGBColor(0xFF, 0xF2, 0xCC)
                shape.line.width = util.Pt(1.5)
                shape.line.color.rgb = dml_color.RGBColor(0xC0, 0x50, 0x4D)
            if (
                not shape.is_placeholder
                and shape.left is not None
                and kind != shape_kinds.GROUP
            ):
                shape.left = shape.left + util.Inches(0.1)
                shape.top = shape.top + util.Inches(0.05)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        cell.fill.solid()
                        cell.fill.fore_color.rgb = dml_color.RGBColor(0xDD, 0xEB, 0xF7)

    def delete_slide(prs, index):
        slide_ids = prs.slides._sldIdLst
        target = list(slide_ids)[index]
        prs.part.drop_rel(target.rId)
        slide_ids.remove(target)

    def duplicate_slide(prs, source):
        clone = prs.slides.add_slide(source.slide_layout)
        tree = clone.shapes._spTree
        for shape in list(clone.shapes):
            tree.remove(shape._element)
        rids = {}
        for rid, rel in source.part.rels.items():
            if rel.reltype.endswith("/notesSlide") or rel.reltype.endswith(
                "/slideLayout"
            ):
                continue
            if rel.is_external:
                rids[rid] = clone.part.rels.get_or_add_ext_rel(
                    rel.reltype, rel.target_ref
                )
            else:
                rids[rid] = clone.part.rels.get_or_add(rel.reltype, rel.target_part)
        for shape in source.shapes:
            element = copy.deepcopy(shape._element)
            for node in element.iter():
                for key, value in list(node.attrib.items()):
                    if key.startswith(RELATIONSHIPS) and value in rids:
                        node.set(key, rids[value])
            tree.insert_element_before(element, "p:extLst")
        return clone

    for stem in DECKS:
        prs = pptx.Presentation(str(fixtures[stem]))
        lines.append(
            "== %s slides=%d layouts=%d"
            % (stem, len(prs.slides), len(prs.slide_layouts))
        )
        for number, slide in enumerate(prs.slides, 1):
            read("%s#%d" % (stem, number), slide)
        for number, slide in enumerate(prs.slides, 1):
            restyle(slide, number)
        original = len(prs.slides)
        if original:
            duplicate_slide(prs, prs.slides[0])
            duplicate_slide(prs, prs.slides[original - 1])
        if original > 2:
            delete_slide(prs, 1)
        for number, slide in enumerate(prs.slides, 1):
            read("%s edited#%d" % (stem, number), slide)
        path = out_dir / ("%s_edited.pptx" % stem)
        prs.save(str(path))
        outputs.append(path)

    report = out_dir / "read_report.txt"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    outputs.append(report)
    return outputs
