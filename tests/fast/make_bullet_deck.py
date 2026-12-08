"""Builds the bullet decks (run in `.venv-oracle`):

    python tests/fast/make_bullet_deck.py OUT_DIR

Every style source of `chain.pptx` declares a marker of its own, so the marker of a paragraph
names the source that won: `P` the paragraph, `S` the text body, `L` the layout placeholder, `M`
the master placeholder, `T<level>`, `B<level>` and `O<level>` the master's title, body and other
styles, `D<level>` the presentation default. `faulty.pptx` holds what the diagnostics report.
"""

from __future__ import annotations

import io
import pathlib
import sys
import zipfile

from pptx import Presentation
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Inches

BOX = (Inches(1), Inches(1), Inches(4), Inches(1))


def char(value: str) -> str:
    return f'<a:buChar char="{value}"/>'


NONE = "<a:buNone/>"


def element(xml: str):
    return parse_xml(f"<a:root {nsdecls('a', 'p', 'r')}>{xml}</a:root>")[0]


def paragraph_xml(attrs: str, bullet: str = "") -> str:
    return f"<a:p><a:pPr {attrs}>{bullet}</a:pPr></a:p>"


def paragraph(text: str, level: int | str | None = None, bullet: str = ""):
    attr = "" if level is None else f' lvl="{level}"'
    return element(
        f"<a:p><a:pPr{attr}>{bullet}</a:pPr><a:r><a:t>{text}</a:t></a:r></a:p>"
    )


def levels(**by_level: str) -> list:
    """`lvlNpPr` elements, keyed `l<0-based level>`."""
    return [
        element(f"<a:lvl{int(k[1:]) + 1}pPr>{v}</a:lvl{int(k[1:]) + 1}pPr>")
        for k, v in sorted(by_level.items())
    ]


def set_list_style(body, children) -> None:
    style = body.find(qn("a:lstStyle"))
    if style is None:
        style = element("<a:lstStyle/>")
        body.find(qn("a:bodyPr")).addnext(style)
    for old in list(style):
        style.remove(old)
    style.extend(children)


def every_level(letter: str) -> list:
    return [element('<a:defPPr><a:buChar char="X"/></a:defPPr>')] + levels(
        **{f"l{n}": char(f"{letter}{n}") for n in range(9)}
    )


def styles(prs) -> None:
    """Replaces every style source of the default template."""
    master = prs.slide_master
    tx = master._element.find(qn("p:txStyles"))
    for name, letter in (("titleStyle", "T"), ("bodyStyle", "B"), ("otherStyle", "O")):
        style = tx.find(qn(f"p:{name}"))
        for old in list(style):
            style.remove(old)
        style.extend(every_level(letter))
    default = prs.part._element.find(qn("p:defaultTextStyle"))
    for old in list(default):
        default.remove(old)
    default.extend(every_level("D"))
    for owner in (master, *prs.slide_layouts):
        for ph in owner.placeholders:
            body = ph._element.find(qn("p:txBody"))
            if body is not None:
                set_list_style(body, [])


def placeholder_of(owner, ph_type: str | None = None, idx: int | None = None):
    for ph in owner.placeholders:
        raw = ph._element.xpath("./*[1]/p:nvPr/p:ph")[0]
        if ph_type is not None and raw.get("type", "obj") != ph_type:
            continue
        if idx is not None and int(raw.get("idx", "0")) != idx:
            continue
        return ph._element
    raise LookupError((ph_type, idx))


def fill(body, paragraphs) -> None:
    for old in body.findall(qn("a:p")):
        body.remove(old)
    body.extend(paragraphs)


def add_placeholder(slide, ident: int, attrs: str, paragraphs) -> None:
    sp = parse_xml(
        f"<p:sp {nsdecls('a', 'p', 'r')}><p:nvSpPr>"
        f'<p:cNvPr id="{ident}" name="ph {ident}"/><p:cNvSpPr/>'
        f"<p:nvPr><p:ph {attrs}/></p:nvPr></p:nvSpPr><p:spPr/>"
        "<p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>"
    )
    fill(sp.txBody, paragraphs)
    slide.shapes._spTree.append(sp)


def ladder(n: int = 9) -> list:
    return [paragraph(f"level {i}", i) for i in range(n)]


def chain(out: pathlib.Path) -> None:
    prs = Presentation()
    styles(prs)
    master = prs.slide_master
    content_layout = prs.slide_layouts[1]
    # a second declaration in an inherited source is not the deck's own fault: silent
    set_list_style(
        placeholder_of(content_layout, idx=1).find(qn("p:txBody")),
        levels(l1=char("L") + NONE, l2=NONE),
    )
    set_list_style(
        placeholder_of(master, "body").find(qn("p:txBody")),
        levels(l2=char("M2"), l3=char("M"), l4=NONE),
    )
    set_list_style(
        placeholder_of(master, "dt").find(qn("p:txBody")), levels(l1=char("MD"))
    )
    set_list_style(
        placeholder_of(prs.slide_layouts[0], "subTitle").find(qn("p:txBody")),
        levels(l1=NONE),
    )

    one = prs.slides.add_slide(content_layout)
    fill(one.shapes[0]._element.txBody, [paragraph("title")])
    fill(
        one.shapes[1]._element.txBody,
        [*ladder(), paragraph("own none", 0, NONE), paragraph("own", 3, char("P"))],
    )

    two = prs.slides.add_slide(content_layout)
    body = two.shapes[1]._element.txBody
    set_list_style(body, levels(l6=char("S"), l7=NONE))
    fill(
        body,
        [
            paragraph("body style", 6),
            paragraph("body none", 7),
            paragraph(
                "from three", 1, '<a:buAutoNum type="arabicPeriod" startAt="3"/>'
            ),
            paragraph("no start", 1, '<a:buAutoNum type="alphaLcParenR"/>'),
            paragraph("picture", 0, '<a:buBlip><a:blip r:embed="rId1"/></a:buBlip>'),
            paragraph("no char", 0, "<a:buChar/>"),
            paragraph("empty char", 0, char("")),
            paragraph("private use", 0, char("&#61623;")),
        ],
    )

    three = prs.slides.add_slide(prs.slide_layouts[0])
    fill(three.shapes[0]._element.txBody, [paragraph("centre title")])
    fill(three.shapes[1]._element.txBody, ladder(2))

    blank = prs.slide_layouts[6]
    four = prs.slides.add_slide(blank)
    for ident, (attrs, paragraphs) in enumerate(
        (
            ('type="dt" sz="half" idx="10"', ladder(2)),
            ('type="ftr" sz="quarter" idx="11"', ladder(1)),
            ('type="sldNum" sz="quarter" idx="12"', ladder(1)),
            ('idx="42"', [paragraph("orphan 0", 0), paragraph("orphan 3", 3)]),
            ('type="title"', ladder(1)),
            ('type="dt" idx="77"', ladder(2)),
            ('type="hdr" idx="78"', ladder(1)),
            ('type="subTitle" idx="79"', ladder(1)),
        ),
        start=20,
    ):
        add_placeholder(four, ident, attrs, paragraphs)
    box = four.shapes.add_textbox(*BOX)
    fill(box._element.txBody, [paragraph("box 0"), paragraph("box 4", 4)])
    own = four.shapes.add_textbox(*BOX)
    set_list_style(own._element.txBody, levels(l0=char("S")))
    fill(own._element.txBody, [paragraph("styled"), paragraph("off", 0, NONE)])
    auto = four.shapes.add_shape(1, *BOX)
    fill(auto._element.txBody, [paragraph("auto")])
    group = four.shapes.add_group_shape()
    inner = group.shapes.add_textbox(*BOX)
    fill(inner._element.txBody, [paragraph("grouped")])

    table = four.shapes.add_table(1, 3, *BOX).table
    fill(table.cell(0, 0)._tc.txBody, [paragraph("cell plain")])
    fill(table.cell(0, 1)._tc.txBody, [paragraph("cell own", 0, char("P"))])
    set_list_style(table.cell(0, 2)._tc.txBody, levels(l0=char("C")))
    fill(table.cell(0, 2)._tc.txBody, [paragraph("cell styled")])

    notes = four.notes_slide.notes_placeholder._element
    set_list_style(notes.txBody, levels(l1=char("N")))
    fill(
        notes.txBody,
        [
            paragraph("notes plain", 0),
            paragraph("notes styled", 1),
            paragraph("notes own", 0, char("P")),
        ],
    )

    five = prs.slides.add_slide(prs.slide_layouts[3])
    fill(
        five.shapes[2]._element.txBody,
        [paragraph("second column 0", 0), paragraph("second column 3", 3)],
    )

    prs.save(out / "chain.pptx")


def matched(out: pathlib.Path) -> None:
    """A slide `obj` matched to a layout centred title, and a text placeholder matched to a
    layout picture: what the match is, not what the slide says, picks the master sources."""
    prs = Presentation()
    styles(prs)
    set_list_style(
        placeholder_of(prs.slide_master, "body").find(qn("p:txBody")),
        levels(l0=char("M")),
    )
    layout = prs.slide_layouts[6]
    add_placeholder(layout, 20, 'type="ctrTitle" idx="5"', [])
    layout.shapes._spTree.append(
        parse_xml(
            f"<p:pic {nsdecls('a', 'p', 'r')}><p:nvPicPr>"
            '<p:cNvPr id="21" name="picture"/><p:cNvPicPr/>'
            '<p:nvPr><p:ph type="pic" idx="6"/></p:nvPr></p:nvPicPr>'
            "<p:blipFill/><p:spPr/></p:pic>"
        )
    )
    slide = prs.slides.add_slide(layout)
    for shape in list(slide.shapes):
        slide.shapes._spTree.remove(shape._element)
    add_placeholder(slide, 30, 'type="obj" idx="5"', ladder(1))
    add_placeholder(slide, 31, 'idx="6"', ladder(2))
    prs.save(out / "matched.pptx")


def unreadable(out: pathlib.Path) -> None:
    """A master that is not XML, under a slide whose placeholders have their own geometry."""
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "heading"
    slide.placeholders[1].text = "item"
    for shape in slide.placeholders:
        shape.left, shape.top, shape.width, shape.height = 1, 1, 1, 1
    whole = io.BytesIO()
    prs.save(whole)
    target = out / "unreadable.pptx"
    with zipfile.ZipFile(whole) as source, zipfile.ZipFile(target, "w") as copy:
        for member in source.infolist():
            data = source.read(member)
            if member.filename == "ppt/slideMasters/slideMaster1.xml":
                data = data[: len(data) // 2]
            copy.writestr(member, data)


def long_marker(out: pathlib.Path, name: str, paragraphs: int) -> None:
    """One 50,000-character marker in a list style, taken by every paragraph."""
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    body = slide.shapes.add_textbox(0, 0, Inches(1), Inches(1)).text_frame._txBody
    set_list_style(body, levels(l0=char("x" * 50_000)))
    for old in body.findall(qn("a:p")):
        body.remove(old)
    body.extend(element("<a:p/>") for _ in range(paragraphs))
    prs.save(out / f"{name}.pptx")


def faulty(out: pathlib.Path) -> None:
    prs = Presentation()
    styles(prs)
    box = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_textbox(*BOX)
    body = box._element.txBody
    set_list_style(
        body, levels(l1=char("S") + '<a:buBlip><a:blip r:embed="rId1"/></a:buBlip>')
    )
    fill(
        body,
        [
            paragraph("marker first", 0, char("P") + NONE),
            paragraph("none first", 0, NONE + '<a:buAutoNum type="arabicPeriod"/>'),
            paragraph("too deep", 9),
            paragraph("negative", -1),
            paragraph("not a number", "x"),
            paragraph("bad start", 0, '<a:buAutoNum type="arabicPeriod" startAt="y"/>'),
            paragraph("styled", 1),
            paragraph("past the integers", 9223372036854775808),
            paragraph("below the integers", -9223372036854775809),
        ],
    )
    prs.save(out / "faulty.pptx")


STRICT = {
    "level": ("", paragraph_xml('lvl="9"')),
    "conflict": ("", paragraph_xml("", NONE + char("x"))),
    "unused": (NONE + char("x"), paragraph_xml("")),
    "start": ("", paragraph_xml("", '<a:buAutoNum type="arabicPeriod" startAt="y"/>')),
}


def one_fault(out: pathlib.Path) -> None:
    """One deck per fault that a strict parse records."""
    for name, (fifth_level, xml) in STRICT.items():
        prs = Presentation()
        box = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_textbox(*BOX)
        if fifth_level:
            set_list_style(box._element.txBody, levels(l4=fifth_level))
        fill(box._element.txBody, [element(xml)])
        prs.save(out / f"{name}.pptx")


if __name__ == "__main__":
    target = pathlib.Path(sys.argv[1])
    chain(target)
    faulty(target)
    one_fault(target)
    matched(target)
    unreadable(target)
    long_marker(target, "repeated", 121)
    long_marker(target, "oversized", 11_000)
