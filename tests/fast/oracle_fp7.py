"""Oracle side of the FP7 differential tests: what python-pptx 1.0.2 reports for chart caches and for
run fonts.

Runs as `.venv-oracle/bin/python -I tests/fast/oracle_fp7.py MODE PATH OUT`, with MODE one of

- `charts`: every chart frame, addressed, with its plots, series, X and size caches and the raw
  number formats of its caches;
- `fonts`: every run of every shape, table cell and notes slide with the size and Latin typeface
  it has once paragraph defaults apply;
- `mutation`: what `run.font` and `paragraph.font` do to a package, which the walks never call.

The slide list is read from `prs.part._element.sldIdLst` and `related_part(rId).slide`, so
`prs.slides` never renames a part. A read goes through nodes that exist.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from oracle_tree import changes, chart_title, collapsed, renames, snapshot
from pptx import Presentation
from pptx.chart.plot import PlotFactory
from pptx.exc import InvalidXmlError
from pptx.oxml.ns import qn
from pptx.table import Table
from pptx.text.text import Font

UNREADABLE = (ValueError, TypeError, InvalidXmlError)
FORMAT_CODE = "./c:numRef/c:numCache/c:formatCode|./c:numLit/c:formatCode"


def slides(prs, listed_ids=False):
    """`(index, slide_id, slide)` read through the slide list. `listed_ids` takes each id from
    its own entry, for a measurement; `slide.slide_id` searches the list again per slide."""
    lst = prs.part._element.sldIdLst
    if lst is None:
        return
    for index, entry in enumerate(lst):
        slide = prs.part.related_part(entry.rId).slide
        yield index, entry.id if listed_ids else slide.slide_id, slide


def frames(shapes, path):
    for idx, shape in enumerate(shapes):
        here = [*path, idx]
        element = shape._element
        if element.tag == qn("p:grpSp"):
            yield from frames(shape.shapes, here)
        elif element.tag == qn("p:graphicFrame") and element.xpath(
            "./a:graphic/a:graphicData/c:chart"
        ):
            yield shape, here


def format_of(source):
    """The text of the first cache format code under `source`; `None` when it has none."""
    if source is None:
        return None
    found = source.xpath(FORMAT_CODE)
    return None if not found else (found[0].text or "")


def number_format(path, source, code, source_linked=None):
    return {
        "_": "ChartNumberFormat",
        "path": path,
        "source": source,
        "code": code,
        "source_linked": source_linked,
    }


def label_formats(owner, path):
    """The `c:numFmt`s of the owner's `c:dLbls` in document order, from the XML."""
    labels = owner.find(qn("c:dLbls"))
    out = []
    own = None if labels is None else labels.find(qn("c:numFmt"))
    for child in () if labels is None else labels:
        at, source, found = path, "dLbls", child
        if child.tag == qn("c:dLbl"):
            found = child.find(qn("c:numFmt"))
            idx = child.find(qn("c:idx"))
            text = None if idx is None else idx.get("val")
            if found is None or text is None or not text.isdigit():
                continue
            at, source = [*path, int(text)], "dLbl"
        elif child is not own:
            continue
        code = found.get("formatCode")
        if code is not None:
            linked = {"1": True, "true": True, "0": False, "false": False}
            flag = linked.get(collapsed(found.get("sourceLinked")))
            out.append(number_format(at, source, code, flag))
    return out


def points(holder, errors, where, kind):
    """`ptCount_val` slots through `pt_v`, the way `series.values` reads them. A point
    python-pptx cannot read is `None` here and an entry in `errors`."""
    out = []
    for idx in range(holder.ptCount_val):
        try:
            out.append(holder.pt_v(idx))
        except UNREADABLE as error:
            out.append(None)
            errors.append(
                {
                    "where": where,
                    "kind": kind,
                    "index": idx,
                    "error": type(error).__name__,
                }
            )
    return out


def series_tree(ser, is_xy, address, errors, verify):
    element = ser._element
    own = element.yVal if is_xy else element.val
    values = None
    try:
        values = list(ser.values)
    except UNREADABLE:
        values = None
    if values is None:
        values = [] if own is None else points(own, errors, address, "y")
    elif verify and own is not None:
        scratch = []
        assert values == points(own, scratch, address, "y")
    x_holder = element.find(qn("c:xVal"))
    size_holder = element.find(qn("c:bubbleSize"))
    return {
        "_": "Series",
        **address_fields(address),
        "name": ser.name,
        "index": ser.index,
        "values": values,
        "x_values": None
        if x_holder is None
        else points(x_holder, errors, address, "x"),
        "bubble_sizes": None
        if size_holder is None
        else points(size_holder, errors, address, "size"),
    }


def address_fields(address):
    return {
        "slide_index": address["slide_index"],
        "slide_id": address["slide_id"],
        "path": address["path"],
    }


def chart_frame(slide, index, slide_id, shape, path, verify):
    rid = shape._element.xpath("./a:graphic/a:graphicData/c:chart")[0].get(qn("r:id"))
    chart_part = slide.part.related_part(rid)
    chart = chart_part.chart
    try:
        chart_type = chart.chart_type.name
    except (ValueError, IndexError, NotImplementedError):
        chart_type = None
    errors = []
    string_x = []
    formats = []
    plots = []
    for x_chart in chart._chartSpace.chart.plotArea.iter_xCharts():
        try:
            plot = PlotFactory(x_chart, chart)
        except ValueError:
            continue
        p_path = [*path, len(plots)]
        p_addr = {"slide_index": index, "slide_id": slide_id, "path": p_path}
        cats = plot.categories
        categories = {
            "_": "Categories",
            "labels": [c.label for c in cats],
            "depth": cats.depth,
            "flattened_labels": [list(t) for t in cats.flattened_labels],
        }
        first_cat = x_chart.find(qn("c:ser") + "/" + qn("c:cat"))
        code = format_of(first_cat)
        if code is not None:
            formats.append(number_format(p_path, "cat", code))
        is_xy = type(plot).__name__ in ("XyPlot", "BubblePlot")
        try:
            sers = list(plot.series)
        except NotImplementedError:
            sers = []
        series = []
        for s_idx, ser in enumerate(sers):
            s_path = [*p_path, s_idx]
            s_addr = {"slide_index": index, "slide_id": slide_id, "path": s_path}
            series.append(series_tree(ser, is_xy, s_addr, errors, verify))
            element = ser._element
            if element.xpath(
                "./c:xVal/c:strRef|./c:xVal/c:strLit|./c:xVal/c:multiLvlStrRef"
            ):
                string_x.append(s_path)
            for source, tag in (
                ("yVal" if is_xy else "val", "yVal" if is_xy else "val"),
                ("xVal", "xVal"),
                ("bubbleSize", "bubbleSize"),
            ):
                code = format_of(element.find(qn(f"c:{tag}")))
                if code is not None:
                    formats.append(number_format(s_path, source, code))
        # the labels do not wait for a series reader
        try:
            elements = sorted(
                x_chart.findall(qn("c:ser")),
                key=lambda s: int(s.find(qn("c:order")).get("val")),
            )
        except (AttributeError, TypeError, ValueError):
            elements = []
        # XPath returns the union in document order
        for dlbls in x_chart.xpath("./c:dLbls | ./c:ser/c:dLbls"):
            owner = dlbls.getparent()
            if owner.find(qn("c:dLbls")) is not dlbls:
                continue
            if owner is x_chart:
                formats.extend(label_formats(owner, p_path))
            elif owner in elements:
                formats.extend(label_formats(owner, [*p_path, elements.index(owner)]))
        plots.append(
            {
                "_": "Plot",
                **address_fields(p_addr),
                "kind": type(plot).__name__,
                "categories": categories,
                "series": series,
            }
        )
    return {
        "_": "ChartData",
        "slide_index": index,
        "slide_id": slide_id,
        "path": path,
        "partname": str(chart_part.partname),
        "chart_type": chart_type,
        "plots": plots,
        "number_formats": formats,
        "title": chart_title(chart),
        "errors": errors,
        "string_x": string_x,
    }


def walk(prs, verify=False, listed_ids=False):
    """The chart records of an open presentation, no snapshot. `verify` reads every value cache a
    second time through `points()` and asserts it equals `series.values`; timed callers leave it
    off."""
    found = []
    for index, slide_id, slide in slides(prs, listed_ids):
        for shape, shape_path in frames(slide.shapes, []):
            found.append(chart_frame(slide, index, slide_id, shape, shape_path, verify))
    return found


def charts(path):
    prs = Presentation(path)
    before = snapshot(prs)
    found = walk(prs, verify=True)
    after = snapshot(prs)
    return {
        "charts": found,
        "changed_parts": changes(before, after),
        "renamed_parts": renames(before, after),
    }


def projection(chart):
    """The CSV text of a chart record: a header and one row per series point, written by
    `csv.writer` (comma, minimal quoting, CRLF)."""
    plots = chart["plots"]
    width = max(
        (len(row) for p in plots for row in p["categories"]["flattened_labels"]),
        default=0,
    )
    sink = io.StringIO(newline="")
    out = csv.writer(sink)
    out.writerow(
        [
            "plot_index",
            "plot_kind",
            "series_position",
            "series_index",
            "series_name",
            "point_index",
            *(f"category_{n}" for n in range(1, width + 1)),
            "x",
            "value",
            "bubble_size",
        ]
    )
    for plot_at, plot in enumerate(plots):
        labels = plot["categories"]["flattened_labels"]
        for series_at, series in enumerate(plot["series"]):
            vectors = [
                series["x_values"] or [],
                series["values"],
                series["bubble_sizes"] or [],
            ]
            for point in range(max(len(labels), *map(len, vectors))):
                cats = list(labels[point]) if point < len(labels) else []
                cats += [""] * (width - len(cats))
                numbers = [v[point] if point < len(v) else None for v in vectors]
                out.writerow(
                    [
                        plot_at,
                        plot["kind"],
                        series_at,
                        series["index"],
                        series["name"],
                        point,
                        *cats,
                        *numbers,
                    ]
                )
    return sink.getvalue()


def effective(run_element, paragraph_element):
    """Size and Latin typeface of a run: its own, then its paragraph's `a:pPr/a:defRPr`,
    one property at a time, through `Font` over nodes that exist."""
    size = name = None
    r_pr = run_element.rPr
    own_face = False
    if r_pr is not None:
        font = Font(r_pr)
        size = font.size
        own_face = r_pr.latin is not None
        name = font.name if own_face else None
    p_pr = paragraph_element.pPr
    default = None if p_pr is None else p_pr.defRPr
    if default is not None:
        base = Font(default)
        if size is None:
            size = base.size
        if not own_face:
            name = base.name
    return (None if size is None else int(size)), name


def paragraph_runs(frame_paragraphs, where, index, slide_id, path, out):
    for p_idx, paragraph in enumerate(frame_paragraphs):
        for r_idx, run in enumerate(paragraph.runs):
            size, name = effective(run._r, paragraph._p)
            out.append(
                {
                    "where": where,
                    "slide_index": index,
                    "slide_id": slide_id,
                    "path": [*path, p_idx, r_idx],
                    "size": size,
                    "font_name": name,
                }
            )


def shape_runs(shapes, path, index, slide_id, slide, out):
    for idx, shape in enumerate(shapes):
        here = [*path, idx]
        element = shape._element
        if element.tag == qn("p:grpSp"):
            shape_runs(shape.shapes, here, index, slide_id, slide, out)
        elif element.tag == qn("p:sp") and element.txBody is not None:
            paragraph_runs(
                shape.text_frame.paragraphs, "slide", index, slide_id, here, out
            )
        elif element.tag == qn("p:graphicFrame"):
            tbl = element.xpath("./a:graphic/a:graphicData/a:tbl")
            if tbl:
                table = Table(tbl[0], shape)
                for r_idx, row in enumerate(table.rows):
                    for c_idx, cell in enumerate(row.cells):
                        if cell._tc.txBody is not None:
                            paragraph_runs(
                                cell.text_frame.paragraphs,
                                "slide",
                                index,
                                slide_id,
                                [*here, r_idx, c_idx],
                                out,
                            )


def fonts(path):
    prs = Presentation(path)
    before = snapshot(prs)
    out = []
    for index, slide_id, slide in slides(prs):
        shape_runs(slide.shapes, [], index, slide_id, slide, out)
        if slide.has_notes_slide:
            notes = slide.notes_slide
            holder = notes.notes_placeholder
            if holder is not None and holder._element.txBody is not None:
                tree = notes._element.cSld.spTree
                at = list(tree.iter_shape_elms()).index(holder._element)
                paragraph_runs(
                    holder.text_frame.paragraphs, "notes", index, slide_id, [at], out
                )
    after = snapshot(prs)
    return {
        "runs": out,
        "changed_parts": changes(before, after),
        "renamed_parts": renames(before, after),
    }


def mutation(path):
    """Each probe on a fresh package: the package changes the snapshot reports."""
    report = {}
    for label in (
        "run.font",
        "paragraph.font without pPr",
        "paragraph.font without defRPr",
    ):
        prs = Presentation(path)
        before = snapshot(prs)
        touched = False
        for _, _, slide in slides(prs):
            for shape in slide.shapes:
                if shape._element.tag != qn("p:sp") or shape._element.txBody is None:
                    continue
                for paragraph in shape.text_frame.paragraphs:
                    p_pr = paragraph._p.pPr
                    if label == "run.font":
                        runs = [r for r in paragraph.runs if r._r.rPr is None]
                        if runs:
                            _ = runs[0].font
                            touched = True
                    elif label == "paragraph.font without pPr":
                        if p_pr is None:
                            _ = paragraph.font
                            touched = True
                    elif p_pr is not None and p_pr.defRPr is None:
                        _ = paragraph.font
                        touched = True
                    if touched:
                        break
                if touched:
                    break
            if touched:
                break
        after = snapshot(prs)
        report[label] = {
            "touched": touched,
            "changes": changes(before, after),
            "renames": renames(before, after),
        }
    return report


if __name__ == "__main__":
    mode, source, target = sys.argv[1:4]
    result = {"charts": charts, "fonts": fonts, "mutation": mutation}[mode](source)
    with open(target, "w") as sink:
        json.dump(result, sink, allow_nan=False)
