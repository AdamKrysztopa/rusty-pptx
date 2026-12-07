"""Helpers for the text scenarios: a slide with a text box, XML dumps, and the hand-made elements
the oxml scenarios drive."""

from __future__ import annotations

import array

EMU = 914400


def fresh(m):
    """A new presentation, its blank slide and a text box on it."""
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide.shapes.add_textbox(0, 0, EMU, EMU)
    return prs, slide, box


def xml(element):
    return str(element.xml)


def name_of(element):
    return element.tag.rsplit("}", 1)[-1]


def body(shape):
    return shape.element.xpath("p:txBody")[0]


def parse(m, text):
    """The element `text` holds, with `{ns}` standing for the declarations of `a`, `p` and `r`."""
    nsdecls = m.imp("oxml.ns").nsdecls
    return m.imp("oxml").parse_xml(text.replace("{ns}", nsdecls("a", "p", "r")))


def tag(m, name, body="", attrs=""):
    """`<a:name {ns} attrs>body</a:name>` as an element."""
    return parse(m, f"<a:{name} {{ns}} {attrs}>{body}</a:{name}>")


class StrSub(str):
    pass


class IntSub(int):
    pass


class Falsy:
    def __bool__(self):
        return False


class Raises:
    def __bool__(self):
        raise RuntimeError("no truth")


ODD_VALUES = [
    None,
    True,
    False,
    0,
    1,
    -1,
    2,
    5,
    1.0,
    1.5,
    0.0,
    float("nan"),
    float("inf"),
    10**30,
    "",
    "x",
    "1",
    b"",
    b"x",
    bytearray(b"x"),
    [],
    [1],
    (),
    (1,),
    (1, 2),
    {},
    object(),
    StrSub("x"),
    IntSub(1),
    Falsy(),
    1j,
    memoryview(b"x"),
    array.array("b", [65]),
]
