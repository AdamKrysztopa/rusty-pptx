"""Builds the section decks (run in `.venv-oracle`):

    python tests/fast/make_section_deck.py OUT_DIR

Four slides, ids 256-259, in `clean.pptx`, `faulty.pptx`, `lexical.pptx`, `none.pptx` and
`foreign.pptx`.
"""

from __future__ import annotations

import pathlib
import sys

from lxml import etree
from pptx import Presentation
from pptx.oxml.ns import qn

P14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"

# neither the prefix nor `ext/@uri` is the one PowerPoint writes
FOREIGN_EXT = (
    f'<p:ext xmlns:p="{P}" uri="{{521415D9-36F7-43E2-AB2F-B90AF26B5E84}}">'
    '<z:sectionLst xmlns:z="urn:not-powerpoint"><z:section name="decoy" id="decoy">'
    '<z:sldIdLst><z:sldId id="256"/></z:sldIdLst></z:section></z:sectionLst></p:ext>'
)


def ids(*values: str) -> str:
    return "".join(
        "<x:sldId/>" if v is None else f'<x:sldId id="{v}"/>' for v in values
    )


def section(attributes: str, *members) -> str:
    return (
        f"<x:section {attributes}><x:sldIdLst>{ids(*members)}</x:sldIdLst></x:section>"
    )


def section_ext(*sections: str) -> str:
    return (
        f'<p:ext xmlns:p="{P}" uri="{{00000000-0000-0000-0000-000000000000}}">'
        f'<x:sectionLst xmlns:x="{P14}">{"".join(sections)}</x:sectionLst></p:ext>'
    )


DECKS = {
    "clean": (
        FOREIGN_EXT,
        section_ext(
            section('name="Intro" id="{A}"', "257", "256"),
            section('name="Empty" id="{B}"'),
            '<x:section name="No list" id="{C}"/>',
            section("", "258"),
            section('name="" id=""'),
        ),
    ),
    "faulty": (
        section_ext(
            section('name="One" id="{A}"', "256", "999", "256"),
            section('name="Two" id="{B}"', "257", "256", None, "x", "999"),
        ),
    ),
    # xsd:int takes a sign and surrounding white space
    "lexical": (
        section_ext(
            section('name="Signed" id="{A}"', "+256", " 257 ", "&#9;258&#10;"),
        ),
    ),
    "none": (),
    "foreign": (FOREIGN_EXT,),
}


def build(out: pathlib.Path) -> None:
    for name, extensions in DECKS.items():
        prs = Presentation()
        for _ in range(4):
            prs.slides.add_slide(prs.slide_layouts[6])
        root = prs.part._element
        for old in root.findall(qn("p:extLst")):
            root.remove(old)
        if extensions:
            ext_lst = etree.SubElement(root, qn("p:extLst"))
            for text in extensions:
                ext_lst.append(etree.fromstring(text))
        prs.save(out / f"{name}.pptx")


if __name__ == "__main__":
    build(pathlib.Path(sys.argv[1]))
