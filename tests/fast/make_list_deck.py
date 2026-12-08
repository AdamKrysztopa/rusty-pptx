"""Builds the deck whose Markdown is rendered to check where lists begin and end (run in
`.venv-oracle`):

    python tests/fast/make_list_deck.py OUT.pptx
"""

from __future__ import annotations

import sys

from pptx import Presentation
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Inches

NUMBER = '<a:buAutoNum type="arabicPeriod"/>'
DOT = '<a:buChar char="o"/>'
NONE = "<a:buNone/>"


def paragraph(text: str, bullet: str, level: int = 0):
    """`text` with each vertical tab as an `a:br`."""
    pieces = [
        f"<a:r><a:t>{piece}</a:t></a:r>" if piece else "" for piece in text.split("\v")
    ]
    return parse_xml(
        f'<a:p {nsdecls("a")}><a:pPr lvl="{level}">{bullet}</a:pPr>'
        f"{'<a:br/>'.join(pieces)}</a:p>"
    )


def fill(body, paragraphs) -> None:
    for old in body.findall(qn("a:p")):
        body.remove(old)
    body.extend(paragraphs)


def box(slide, *paragraphs) -> None:
    frame = slide.shapes.add_textbox(0, 0, Inches(2), Inches(1)).text_frame
    fill(frame._txBody, paragraphs)


def main(out: str) -> None:
    prs = Presentation()
    blank = prs.slide_layouts[6]

    first = prs.slides.add_slide(blank)
    box(first, paragraph("a1", NUMBER), paragraph("a2", NUMBER))
    box(first, paragraph("b1", NUMBER), paragraph("b2", NUMBER))
    box(
        first,
        paragraph("c1", NUMBER),
        paragraph("", NONE),
        paragraph("d1", NUMBER, 1),
    )

    second = prs.slides.add_slide(blank)
    box(
        second,
        paragraph("top", DOT),
        paragraph("First\v\vSecond", DOT, 1),
        paragraph("under first", DOT, 2),
        paragraph("\vleading", DOT, 1),
        paragraph("under leading", DOT, 2),
    )

    third = prs.slides.add_slide(blank)
    table = third.shapes.add_table(1, 2, 0, 0, Inches(4), Inches(1)).table
    fill(
        table.cell(0, 0).text_frame._txBody,
        [paragraph("First", NUMBER), paragraph("Second", NUMBER)],
    )
    fill(
        table.cell(0, 1).text_frame._txBody,
        [paragraph("a", DOT), paragraph("b", DOT)],
    )
    prs.save(out)


if __name__ == "__main__":
    main(sys.argv[1])
