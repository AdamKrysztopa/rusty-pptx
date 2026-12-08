"""Builds the FAST fixtures with python-pptx (run in `.venv-oracle`):

    python tests/fast/make_fixtures.py charts OUT.pptx
    python tests/fast/make_fixtures.py generated OUT.pptx
    python tests/fast/make_fixtures.py fp7_charts OUT.pptx
    python tests/fast/make_fixtures.py fp7_fonts OUT.pptx

`charts` is committed as `tests/fast/fixtures/charts.pptx`; the others are built by the tests.
"""

from __future__ import annotations

import datetime
import io
import sys

from lxml import etree
from pptx import Presentation
from pptx.chart.data import BubbleChartData, CategoryChartData, XyChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.text import MSO_UNDERLINE
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Inches, Pt

C = "http://schemas.openxmlformats.org/drawingml/2006/chart"


BOX = (Inches(1), Inches(1), Inches(6), Inches(4))


def blank(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def build_charts(path):
    prs = Presentation()
    box = BOX

    data = CategoryChartData()
    data.categories = ["A", "B", "C"]
    data.add_series("First", (1.0, 2.0, 3.0))
    data.add_series("Second", (4.0, 5.5, 6.0))
    bar = blank(prs).shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *box, data).chart
    first = bar._chartSpace.xpath(".//c:ser")[0]
    first.xpath("./c:val//c:pt[@idx='1']")[0].getparent().remove(
        first.xpath("./c:val//c:pt[@idx='1']")[0]
    )
    plot_area = bar._chartSpace.xpath(".//c:plotArea")[0]
    plot_area.insert(
        list(plot_area).index(plot_area.xpath("./c:barChart")[0]) + 1,
        etree.Element(f"{{{C}}}stockChart"),
    )

    data = CategoryChartData()
    usa = data.add_category("USA")
    usa.add_sub_category("CA")
    usa.add_sub_category("NY")
    uk = data.add_category("UK")
    uk.add_sub_category("LDN")
    data.add_series("Sales", (10, 20, 30))
    blank(prs).shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, *box, data)

    data = XyChartData()
    series = data.add_series("Points")
    for x, y in ((1.5, 10.0), (2.5, 20.0), (3.5, 15.5)):
        series.add_data_point(x, y)
    scatter_slide = blank(prs)
    scatter_slide.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, *box, data)

    data = BubbleChartData()
    series = data.add_series("Bubbles")
    for x, y, size in ((1.0, 2.0, 5.0), (3.0, 4.0, 9.0)):
        series.add_data_point(x, y, size)
    scatter_slide.shapes.add_chart(
        XL_CHART_TYPE.BUBBLE, Inches(1), Inches(5), Inches(6), Inches(2), data
    )

    data = CategoryChartData()
    data.categories = ["x", "y"]
    data.add_series("Area", (1.0, 2.0))
    area = blank(prs).shapes.add_chart(XL_CHART_TYPE.AREA, *box, data).chart
    area._chartSpace.xpath(".//c:areaChart")[0].tag = f"{{{C}}}area3DChart"

    prs.save(path)


def png():
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), (200, 30, 30)).save(buffer, "PNG")
    buffer.seek(0)
    return buffer


def field(paragraph):
    fld = etree.SubElement(paragraph._p, qn("a:fld"))
    fld.set("id", "{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}")
    fld.set("type", "slidenum")
    etree.SubElement(fld, qn("a:rPr")).set("lang", "en-US")
    etree.SubElement(fld, qn("a:t")).text = "7"


def string_x(chart, labels):
    """Replace the numeric X cache of the first series with a string cache."""
    x_val = chart._chartSpace.xpath(".//c:ser/c:xVal")[0]
    for child in list(x_val):
        x_val.remove(child)
    ref = etree.SubElement(x_val, f"{{{C}}}strRef")
    etree.SubElement(ref, f"{{{C}}}f").text = "Sheet1!$A$2:$A$3"
    cache = etree.SubElement(ref, f"{{{C}}}strCache")
    etree.SubElement(cache, f"{{{C}}}ptCount").set("val", str(len(labels)))
    for idx, label in enumerate(labels):
        pt = etree.SubElement(cache, f"{{{C}}}pt")
        pt.set("idx", str(idx))
        etree.SubElement(pt, f"{{{C}}}v").text = label


def sections(prs):
    """Two PowerPoint sections, the second empty."""
    p14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
    members = "".join(f'<p14:sldId id="{s.slide_id}"/>' for s in prs.slides)
    ext = parse_xml(
        '<p:ext xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
        f' xmlns:p14="{p14}" uri="{{521415D9-36F7-43E2-AB2F-B90AF26B5E84}}"><p14:sectionLst>'
        f'<p14:section name="All" id="{{A}}"><p14:sldIdLst>{members}</p14:sldIdLst></p14:section>'
        '<p14:section name="None" id="{B}"><p14:sldIdLst/></p14:section>'
        "</p14:sectionLst></p:ext>"
    )
    etree.SubElement(prs.part._element, qn("p:extLst")).append(ext)


def build_generated(path):
    prs = Presentation()
    props = prs.core_properties
    props.title = "Generated"
    props.author = "A Person"
    props.revision = 10**20
    props.created = datetime.datetime(2020, 1, 2, 3, 4, 5)

    first = prs.slides.add_slide(prs.slide_layouts[1])
    first.shapes.title.text_frame.text = "Title"
    body = first.placeholders[1].text_frame
    body.text = "level zero"
    p = body.add_paragraph()
    p.level = 2
    for text, underline in (
        ("single", True),
        ("none", False),
        ("double", MSO_UNDERLINE.DOUBLE_LINE),
    ):
        run = p.add_run()
        run.text = text
        run.font.underline = underline
        run.font.bold = True
        run.font.italic = False
        run.font.size = Pt(18)
        run.font.name = "Calibri"
    p.add_line_break()
    p.add_run().text = "after break"
    field(p)
    linked = body.add_paragraph()
    run = linked.add_run()
    run.text = "link"
    run.hyperlink.address = "https://example.com/x"

    box = first.shapes.add_textbox(Inches(1), Inches(5), Inches(2), Inches(1))
    box.text_frame.text = "rotated"
    box.rotation = 30
    numbered = box.text_frame.paragraphs[0]._p.get_or_add_pPr()
    numbered.append(
        parse_xml(f'<a:buAutoNum {nsdecls("a")} type="arabicPeriod" startAt="3"/>')
    )
    body.paragraphs[0]._p.get_or_add_pPr().append(
        parse_xml(f'<a:buChar {nsdecls("a")} char="-"/>')
    )
    other = first.shapes.add_textbox(Inches(4), Inches(5), Inches(2), Inches(1))
    other._element.nvSpPr.cNvPr.set("id", str(box.shape_id))

    second = blank(prs)
    outer = second.shapes.add_group_shape()
    inner = outer.shapes.add_group_shape()
    leaf = inner.shapes.add_textbox(Inches(1), Inches(1), Inches(1), Inches(1))
    leaf.text_frame.text = "deep"
    outer.shapes.add_textbox(
        Inches(2), Inches(2), Inches(1), Inches(1)
    ).text_frame.text = "shallow"
    second.shapes.add_picture(png(), Inches(1), Inches(1))
    table = second.shapes.add_table(
        3, 3, Inches(1), Inches(3), Inches(6), Inches(2)
    ).table
    table.cell(0, 0).merge(table.cell(1, 1))
    table.cell(2, 2).text = "cell"
    second.notes_slide.notes_text_frame.text = "speaker notes"

    third = blank(prs)
    third.notes_slide.notes_text_frame.text = ""

    blank(prs)

    grouped = prs.slides.add_slide(prs.slide_layouts[8])
    picture = grouped.placeholders[1].insert_picture(png())
    group = grouped.shapes.add_group_shape()
    group._element.append(grouped.shapes.title._element)
    group._element.append(picture._element)

    scatter = blank(prs)
    for labels in (("1", "2"), ("January", "2")):
        data = XyChartData()
        series = data.add_series("Strings")
        series.add_data_point(1.0, 10.0)
        series.add_data_point(2.0, 20.0)
        chart = scatter.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, *BOX, data).chart
        string_x(chart, labels)

    lines = blank(prs)
    data = CategoryChartData()
    data.categories = ["a", "b"]
    data.add_series("Line 1\nLine 2", (1.0, 2.0))
    lines.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *BOX, data)
    run = (
        lines.shapes.add_textbox(Inches(1), Inches(5), Inches(2), Inches(1))
        .text_frame.paragraphs[0]
        .add_run()
    )
    run.text = "link"
    run.hyperlink.address = "https://example.com/a\nb"

    no_body = blank(prs).notes_slide.notes_placeholder._element
    no_body.remove(no_body.txBody)
    no_placeholder = blank(prs).notes_slide.notes_placeholder._element
    no_placeholder.getparent().remove(no_placeholder)
    sections(prs)
    prs.save(path)


def sers(chart):
    return chart._chartSpace.xpath(".//c:ser")


def drop(element):
    element.getparent().remove(element)


def set_format(source, code):
    """Make the `c:formatCode` of a numeric source `code`, or remove it for `None`."""
    for existing in source.xpath(".//c:formatCode"):
        drop(existing)
    if code is None:
        return
    holder = source.xpath(".//c:numCache|.//c:numLit")[0]
    node = etree.Element(f"{{{C}}}formatCode")
    node.text = code or None
    holder.insert(0, node)


def replace_source(ser, tag, xml):
    """Replace the content of `c:ser/c:<tag>` with the parsed `xml` (or add the source)."""
    holder = ser.find(f"{{{C}}}{tag}")
    for child in list(holder):
        holder.remove(child)
    holder.append(parse_xml(xml))


def num_xml(kind, code, count, pts, ref=True):
    pt = "".join(f'<c:pt idx="{i}"><c:v>{v}</c:v></c:pt>' for i, v in pts)
    fmt = "" if code is None else f"<c:formatCode>{code}</c:formatCode>"
    ptc = "" if count is None else f'<c:ptCount val="{count}"/>'
    ns = f'xmlns:c="{C}"'
    if ref:
        return f"<c:numRef {ns}><c:f>S!A1</c:f><c:numCache>{fmt}{ptc}{pt}</c:numCache></c:numRef>"
    return f"<c:numLit {ns}>{fmt}{ptc}{pt}</c:numLit>"


def str_xml(count, pts):
    pt = "".join(f'<c:pt idx="{i}"><c:v>{v}</c:v></c:pt>' for i, v in pts)
    return (
        f'<c:strRef xmlns:c="{C}"><c:f>S!A1</c:f><c:strCache>'
        f'<c:ptCount val="{count}"/>{pt}</c:strCache></c:strRef>'
    )


def share_frame(slide, frame):
    """A second graphic frame naming the same chart part."""
    import copy

    twin = copy.deepcopy(frame._element)
    twin.xpath(".//p:cNvPr")[0].set(
        "id", str(max(s.shape_id for s in slide.shapes) + 50)
    )
    slide.shapes._spTree.append(twin)


def build_fp7_charts(path):
    prs = Presentation()
    box = BOX
    note = lambda slide: slide.shapes.add_textbox(
        Inches(0.2), Inches(0.2), Inches(1), Inches(0.5)
    )

    first = blank(prs)
    note(first).text_frame.text = "before the charts"
    data = CategoryChartData(number_format="0.00")
    data.categories = [
        datetime.date(2020, 1, 1),
        datetime.date(2020, 1, 2),
        datetime.date(2020, 1, 3),
    ]
    data.add_series("Revenue", (1.5, 2.5, 3.5), number_format="#,##0")
    data.add_series('Cost, "q"\nline', (4.0, 5.0, 6.0))
    data.add_series('Zażółć\r\n"q", é', (7.0, 8.0, 9.0))
    frame = first.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *box, data)
    combo = frame.chart
    one, two, three = sers(combo)
    for ser, (order, idx) in zip((one, two, three), ((2, 7), (0, 3), (1, 5))):
        ser.xpath("./c:order")[0].set("val", str(order))
        ser.xpath("./c:idx")[0].set("val", str(idx))
    drop(two.xpath("./c:val//c:pt[@idx='1']")[0])
    area = combo._chartSpace.xpath(".//c:plotArea")[0]
    bar = area.xpath("./c:barChart")[0]
    line = parse_xml(
        f'<c:lineChart xmlns:c="{C}"><c:grouping val="standard"/><c:ser><c:idx val="0"/>'
        '<c:order val="0"/><c:tx><c:strRef><c:f>S!B1</c:f><c:strCache><c:ptCount val="1"/>'
        '<c:pt idx="0"><c:v>Line</c:v></c:pt></c:strCache></c:strRef></c:tx>'
        f"<c:cat>{str_xml(2, [(0, 'u'), (1, 'v')])}</c:cat>"
        f"<c:val>{num_xml('lit', '0.0%', 3, [(0, '0.25'), (2, '0.75')], ref=False)}</c:val>"
        "</c:ser></c:lineChart>"
    )
    area.insert(list(area).index(bar), line)
    area.insert(list(area).index(bar) + 1, etree.Element(f"{{{C}}}stockChart"))
    share_frame(first, frame)

    group = first.shapes.add_group_shape()
    group.shapes.add_textbox(Inches(1), Inches(1), Inches(1), Inches(1))
    multi = CategoryChartData()
    usa = multi.add_category("USA")
    usa.add_sub_category("CA")
    usa.add_sub_category("NY")
    multi.add_category("UK").add_sub_category("LDN")
    multi.add_series("Sales", (10, 20, 30))
    group.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, *box, multi)

    second = blank(prs)
    note(second)
    xy = XyChartData(number_format="0.5")
    series = xy.add_series("Points", number_format="0.000")
    for x, y in ((1.5, 10.0), (2.5, 20.0), (3.5, 15.5)):
        series.add_data_point(x, y)
    xy.add_series("Other").add_data_point(9.0, 8.0)
    second.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, *box, xy)
    bubble = BubbleChartData()
    series = bubble.add_series("Bubbles")
    for x, y, size in ((1.0, 2.0, 5.0), (3.0, 4.0, 9.0)):
        series.add_data_point(x, y, size)
    bubbles = second.shapes.add_chart(
        XL_CHART_TYPE.BUBBLE, Inches(1), Inches(5), Inches(6), Inches(2), bubble
    ).chart
    (bser,) = sers(bubbles)
    for tag, code in (("xVal", "X"), ("yVal", "Y"), ("bubbleSize", "S")):
        set_format(bser.find(f"{{{C}}}{tag}"), code)

    third = blank(prs)
    for labels in (
        [(0, "1.25"), (1, "-2.5e1"), (3, "word"), (4, "1,25"), (5, " 7 ")],
        [(0, "1"), (1, "2")],
    ):
        data = XyChartData()
        sr = data.add_series("StringX")
        for i in range(max(i for i, _ in labels) + 1):
            sr.add_data_point(float(i), float(i) * 2)
        chart = third.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, *BOX, data).chart
        (ser,) = sers(chart)
        replace_source(ser, "xVal", str_xml(max(i for i, _ in labels) + 1, labels))
    malformed = XyChartData()
    sr = malformed.add_series("BadY")
    for i in range(3):
        sr.add_data_point(float(i), float(i))
    chart = third.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, *BOX, malformed).chart
    (ser,) = sers(chart)
    replace_source(
        ser, "yVal", num_xml("n", "General", 3, [(0, "1"), (1, "n/a"), (2, "3")])
    )

    fourth = blank(prs)
    edge = XyChartData()
    sr = edge.add_series("Edge")
    for i in range(3):
        sr.add_data_point(float(i), float(i))
    edge.add_series("Absent").add_data_point(1.0, 1.0)
    chart = fourth.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, *BOX, edge).chart
    edge_one, edge_two = sers(chart)
    replace_source(
        edge_one, "xVal", num_xml("n", "", 3, [(0, "1"), (0, "2"), (2, "3")])
    )
    replace_source(edge_one, "yVal", num_xml("n", None, 0, []))
    holder = edge_two.find(f"{{{C}}}xVal")
    for child in list(holder):
        holder.remove(child)
    holder.append(parse_xml(f'<c:numRef xmlns:c="{C}"><c:f>S!A1</c:f></c:numRef>'))
    drop(edge_two.find(f"{{{C}}}yVal"))
    last = CategoryChartData()
    last.categories = ["only"]
    last.add_series("Cat", (1.0,))
    cat_chart = fourth.shapes.add_chart(XL_CHART_TYPE.LINE, *BOX, last).chart
    (cat_ser,) = sers(cat_chart)
    replace_source(cat_ser, "val", num_xml("n", "0", 0, []))
    prs.save(path)


def build_fp7_fonts(path):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    title = slide.shapes.title.text_frame
    title.text = "Title"
    body = slide.placeholders[1].text_frame
    ns = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'

    def defaults(paragraph, size=None, face=None):
        attrs = "" if size is None else f' sz="{size}"'
        latin = "" if face is None else f'<a:latin typeface="{face}"/>'
        paragraph._p.insert(
            0, parse_xml(f"<a:pPr {ns}><a:defRPr{attrs}>{latin}</a:defRPr></a:pPr>")
        )

    p = body.paragraphs[0]
    defaults(p, 2300, "Example")
    inherits = p.add_run()
    inherits.text = "inherits both"
    sized = p.add_run()
    sized.text = "own size"
    sized.font.size = Pt(10)
    named = p.add_run()
    named.text = "own face"
    named.font.name = "Own"
    both = p.add_run()
    both.text = "own both"
    both.font.size = Pt(11)
    both.font.name = "Theme"
    bold = p.add_run()
    bold.text = "bold only"
    bold.font.bold = True
    theme = body.add_paragraph()
    defaults(theme, None, "+mn-lt")
    theme.add_run().text = "theme face"
    size_only = body.add_paragraph()
    defaults(size_only, 900, None)
    size_only.add_run().text = "size only"
    plain = body.add_paragraph()
    plain.add_run().text = "no defaults"
    empty = body.add_paragraph()
    empty._p.insert(0, parse_xml(f"<a:pPr {ns}/>"))
    empty.add_run().text = "pPr without defRPr"

    box = slide.shapes.add_textbox(Inches(1), Inches(5), Inches(3), Inches(1))
    defaults(box.text_frame.paragraphs[0], 1400, "Boxed")
    box.text_frame.paragraphs[0].add_run().text = "in a box"

    table = slide.shapes.add_table(
        1, 2, Inches(1), Inches(3), Inches(4), Inches(1)
    ).table
    cell = table.cell(0, 0).text_frame.paragraphs[0]
    defaults(cell, 1200, "Cell")
    cell.add_run().text = "in a cell"
    table.cell(0, 1).text_frame.paragraphs[0].add_run().text = "plain cell"

    notes = slide.notes_slide.notes_text_frame.paragraphs[0]
    defaults(notes, 800, "Notes")
    notes.add_run().text = "in the notes"

    second = prs.slides.add_slide(prs.slide_layouts[6])
    holder = second.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
    defaults(holder.text_frame.paragraphs[0], 1000, "Moved")
    holder.text_frame.paragraphs[0].add_run().text = "second"
    prs.save(path)


if __name__ == "__main__":
    {
        "charts": build_charts,
        "generated": build_generated,
        "fp7_charts": build_fp7_charts,
        "fp7_fonts": build_fp7_fonts,
    }[sys.argv[1]](sys.argv[2])
