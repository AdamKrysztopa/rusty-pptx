"""Helpers for the DrawingML scenarios: a slide with one rectangle whose fill or line the scenario
writes as XML, so every colour and fill choice is reachable on either side of the differential."""

from __future__ import annotations

RECTANGLE = 1
EMU = 914400


def fresh(m, shapes=1):
    """A new presentation, its blank slide and the first of `shapes` rectangles."""
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    made = [
        slide.shapes.add_shape(RECTANGLE, i * EMU, 0, EMU, EMU) for i in range(shapes)
    ]
    return prs, slide, made[0]


def sp_pr(shape):
    return shape.element.xpath("p:spPr")[0]


def xml(element):
    return str(element.xml)


def parse(m, text):
    """The element `text` holds, with `{ns}` standing for the declarations of `a` and `p`."""
    nsdecls = m.imp("oxml.ns").nsdecls
    return m.imp("oxml").parse_xml(text.replace("{ns}", nsdecls("a", "p")))


def tag(m, name, body="", attrs=""):
    """`<a:name {ns} attrs>body</a:name>` as an element."""
    return parse(m, f"<a:{name} {{ns}} {attrs}>{body}</a:{name}>")


def solid(m, shape, colour_xml):
    """Append `<a:solidFill>colour_xml</a:solidFill>` to the shape's `p:spPr`."""
    sp_pr(shape).append(tag(m, "solidFill", colour_xml))
    return shape


def fill_state(shape):
    """Facts about a fill that read without changing anything."""
    fill = shape.fill
    return [type(fill).__name__, fill.type]
