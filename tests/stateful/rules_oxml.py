"""Raw element edits through the oxml helpers: attributes, children, moves across parts and
packages, deep nesting, and the usual ways of deleting a slide or a shape."""

from __future__ import annotations

import copy

from tests.stateful import targets
from tests.stateful.ops import INDEX, TEXT, VALUE, Rules, Skip, choice

RULES = Rules("oxml")

PATHS = (
    ".//a:t",
    ".//p:cNvPr",
    "p:cSld/p:spTree/*",
    ".//a:off | .//a:ext",
    "//p:sp[1]",
    ".//@id",
    "count(.//*)",
    "string(.//a:t)",
    "boolean(.//c:chart)",
    ".//a:p[last()]",
    ".//*[local-name()='sp'][position()>1]",
    "./ancestor-or-self::*",
    ".//a:t/text()",
    ".//*[",
    "unknown:x",
    "id('x')",
    "",
)
TAGS = (
    "a:t",
    "a:p",
    "a:solidFill",
    "a:ln",
    "p:sp",
    "p:extLst",
    "a:srgbClr",
    "r:id",
    "zz:q",
    "a",
    "",
)
ATTRS = (
    "id",
    "name",
    "descr",
    "hidden",
    "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id",
    "mc:Ignorable",
    "{urn:probe}x",
    "xml:space",
    "{http://www.w3.org/XML/1998/namespace}space",
    "bad name",
    "",
)
FRAGMENTS = (
    '<a:solidFill {a}><a:srgbClr val="00FF00"/></a:solidFill>',
    "<a:t {a}> </a:t>",
    '<p:extLst {p}><p:ext uri="{{u}}"><!--c--><?pi d?></p:ext></p:extLst>',
    '<a:ln {a} w="0"><a:noFill/>tail</a:ln>',
    "<a:t {a}>&amp;&#10;&#x1F600;</a:t>",
    '<q:e xmlns:q="urn:q" q:a="1"><q:f/>x</q:e>',
    '<mc:AlternateContent xmlns:mc="urn:mc" xmlns:v="urn:v" mc:Ignorable="v"/>',
    "<a:p {a}><a:r><a:t>raw</a:t></a:r></a:p>",
    "<a:p>",
    "<!DOCTYPE a [<!ENTITY e 'x'>]><a>&e;</a>",
    "",
)


def _element(ctx, slide, path, at):
    """An element of the slide: the `at`-th descendant of a random shape or of the slide."""
    sld = targets.slide(ctx, slide)
    root = ctx.get("element", lambda: sld.element)
    return ctx.pick("xpath", lambda: root.xpath(path), at)


ANY = "descendant-or-self::*"
SHAPE = "p:cSld/p:spTree//*"


@RULES.op(slide=INDEX, at=VALUE, path=choice(*PATHS))
def query(ctx, slide, at, path):
    element = _element(ctx, slide, ANY, at if type(at) is int else 0)
    ok, found = ctx.call("xpath", lambda: element.xpath(path))
    # A string result has no parent here (DIV-070), so only elements are asked for one.
    if ok and isinstance(found, list):
        ctx.call(
            "parents",
            lambda: [
                x.getparent()
                for x in found[:20]
                if not isinstance(x, (str, float, int))
            ],
        )


@RULES.op(slide=INDEX, at=INDEX, name=choice(*ATTRS), value=TEXT)
def set_attribute(ctx, slide, at, name, value):
    element = _element(ctx, slide, SHAPE, at * 5)
    ctx.call("set", lambda: element.set(name, value))
    ctx.call("get", lambda: element.get(name))
    ctx.call("items", lambda: sorted(element.attrib.items()))


@RULES.op(slide=INDEX, at=INDEX, which=INDEX)
def delete_attribute(ctx, slide, at, which):
    element = _element(ctx, slide, SHAPE, at * 3)
    keys = ctx.get("keys", lambda: list(element.attrib.keys()))
    if not keys:
        raise Skip
    key = keys[which % len(keys)]
    ctx.call("del", lambda: element.attrib.__delitem__(key))
    ctx.call("get", lambda: element.get(key, "gone"))


@RULES.op(slide=INDEX, at=INDEX, value=TEXT, field=choice("text", "tail"))
def set_text(ctx, slide, at, value, field):
    element = _element(ctx, slide, ".//a:t | .//a:p | .//p:cNvPr", at)
    ctx.call("set", lambda: setattr(element, field, value))
    ctx.call("get", lambda: getattr(element, field))


@RULES.op(
    slide=INDEX,
    at=INDEX,
    tag=choice(*TAGS),
    how=choice("append", "insert", "addnext", "addprevious"),
    position=VALUE,
)
def new_element(ctx, slide, at, tag, how, position):
    element = _element(ctx, slide, SHAPE, at * 7)
    make = ctx.imp("oxml.xmlchemy").OxmlElement
    child = ctx.get("OxmlElement", lambda: make(tag))
    if how == "insert":
        ctx.call(how, lambda: element.insert(position, child))
    else:
        ctx.call(how, lambda: getattr(element, how)(child))
    ctx.call("len", lambda: len(element))
    ctx.call("child", lambda: (child.tag, child.getparent() is None))


@RULES.op(
    slide=INDEX,
    at=INDEX,
    fragment=choice(*range(len(FRAGMENTS))),
    how=choice("append", "addnext", "replace", "setitem"),
)
def parse_fragment(ctx, slide, at, fragment, how):
    element = _element(ctx, slide, SHAPE, at * 3)
    nsdecls = ctx.imp("oxml.ns").nsdecls
    text = FRAGMENTS[fragment].replace("{a}", nsdecls("a")).replace("{p}", nsdecls("p"))
    parse = ctx.imp("oxml").parse_xml
    child = ctx.get("parse_xml", lambda: parse(text))
    ctx.call(
        "parsed", lambda: (child.tag, len(child), child.xpath("string()"), child.text)
    )
    if "<!ENTITY" in text:
        # Moving the entity reference into the slide is DIV-014: the candidate refuses it.
        return
    if how == "replace":
        ctx.call(how, lambda: element.getparent().replace(element, child))
    elif how == "setitem":
        ctx.call(how, lambda: element.__setitem__(0, child))
    else:
        ctx.call(how, lambda: getattr(element, how)(child))
    ctx.call("namespaces", lambda: child.xpath("namespace-uri(.)"))
    _slide_xml(ctx, slide)


def _slide_xml(ctx, slide):
    """`.xml` of the slide root, a class upstream registers (other elements: DIV-073)."""
    sld = targets.slide(ctx, slide)
    ctx.call("slide xml", lambda: sld.element.xml)


@RULES.op(
    slide=INDEX,
    at=INDEX,
    how=choice("remove", "delete", "clear", "slice", "remove_all"),
    index=VALUE,
)
def remove_element(ctx, slide, at, how, index):
    element = _element(ctx, slide, SHAPE, at * 3)
    parent = ctx.get("getparent", element.getparent)
    if parent is None:
        raise Skip
    if how == "remove":
        ctx.call(how, lambda: parent.remove(element))
    elif how == "delete":
        ctx.call(how, lambda: parent.__delitem__(index))
    elif how == "clear":
        ctx.call(how, element.clear)
    elif how == "slice":
        ctx.call(how, lambda: parent.__delitem__(slice(0, 2, 1)))
    else:
        spPr = _element(ctx, slide, "p:cSld/p:spTree/p:sp/p:spPr", at)
        ctx.call(how, lambda: spPr.remove_all("a:solidFill", "a:ln", "a:prstGeom"))
    ctx.call(
        "detached", lambda: (element.getparent() is None, element.tag, len(element))
    )
    _slide_xml(ctx, slide)


@RULES.op(slide=INDEX, shape=INDEX, other=INDEX, deep=choice(True, False))
def move_shape(ctx, slide, shape, other, deep):
    """Move (or copy) a shape element into another slide's tree, keeping the old proxy."""
    found = targets.shape(ctx, slide, shape)
    destination = targets.slide(ctx, other)
    element = ctx.get("element", lambda: found.element)
    moved = ctx.get("copy", lambda: copy.deepcopy(element)) if deep else element
    tree = ctx.get("spTree", lambda: destination.element.xpath("p:cSld/p:spTree")[0])
    ctx.call("append", lambda: tree.insert_element_before(moved, "p:extLst"))
    ctx.call("old proxy", lambda: (found.name, found.left, str(found.part.partname)))
    ctx.call("destination", lambda: [s.name for s in destination.shapes])
    ctx.m.relate(f"{ctx.step}:moved", moved, element)


@RULES.op(slide=INDEX, shape=INDEX, back=choice(True, False))
def adopt_into_other_package(ctx, slide, shape, back):
    found = targets.shape(ctx, slide, shape)
    if "second" not in ctx.state:
        pptx = ctx.m.root
        second = ctx.get("second", pptx.Presentation)
        layout = ctx.get("layout", lambda: second.slide_layouts[6])
        ctx.get("second slide", lambda: second.slides.add_slide(layout))
        ctx.state["second"] = second
    second = ctx.state["second"]
    tree = ctx.get("tree", lambda: second.slides[0].element.xpath("p:cSld/p:spTree")[0])
    element = ctx.get("element", lambda: found.element)
    ctx.call("adopt", lambda: tree.append(element))
    ctx.call("old", lambda: (found.name, str(found.part.partname)))
    ctx.call("other", lambda: [s.name for s in second.slides[0].shapes])
    if back:
        home = targets.slide(ctx, slide)
        ctx.call(
            "back",
            lambda: home.element.xpath("p:cSld/p:spTree")[0].append(element),
        )
    ctx.call("other xml", lambda: second.slides[0].element.xml)


@RULES.op(
    slide=INDEX,
    shape=INDEX,
    depth=choice(2, 250, 260, 3000),
    copy_it=choice(True, False),
)
def deep_nesting(ctx, slide, shape, depth, copy_it):
    found = targets.shape(ctx, slide, shape)
    element = ctx.get("element", lambda: found.element)
    make = ctx.imp("oxml.xmlchemy").OxmlElement

    def chain():
        top = leaf = make("a:extLst")
        for _ in range(depth - 1):
            child = make("a:ext")
            leaf.append(child)
            leaf = child
        leaf.text = "leaf"
        return top

    top = ctx.get("chain", chain)
    ctx.call("append", lambda: element.append(top))
    ctx.call("count", lambda: top.xpath("count(descendant::*)"))
    ctx.call("string", lambda: top.xpath("string()"))
    if copy_it:
        ok, twin = ctx.call("deepcopy", lambda: copy.deepcopy(top))
        if ok:
            ctx.call("twin", lambda: twin.xpath("count(descendant::*)"))
    ctx.call("shape name", lambda: found.name)
    ctx.call("remove", lambda: element.remove(top))


@RULES.op(slide=INDEX, shape=INDEX, depth=choice(2, 250, 3000))
def deep_text(ctx, slide, shape, depth):
    """Leave a deep tree in the slide, so save and reopen meet it."""
    found = targets.shape(ctx, slide, shape)
    element = ctx.get("element", lambda: found.element)
    make = ctx.imp("oxml.xmlchemy").OxmlElement
    top = leaf = ctx.get("top", lambda: make("p:extLst"))
    for n in range(depth - 1):
        child = make("p:ext")
        leaf.append(child)
        leaf = child
    ctx.call("append", lambda: element.append(top))


@RULES.op(slide=INDEX)
def delete_slide(ctx, slide):
    found = targets.slide(ctx, slide)
    ids = ctx.get("sldIdLst", lambda: list(ctx.prs.element.xpath("p:sldIdLst/p:sldId")))
    at = slide % len(ids) if ids else None
    if at is None:
        raise Skip
    entry = ids[at]
    rid = ctx.get("rId", lambda: entry.rId)
    ctx.call("remove", lambda: entry.getparent().remove(entry))
    ctx.call("drop_rel", lambda: ctx.prs.part.drop_rel(rid))
    ctx.call("kept", lambda: (found.slide_layout.name, len(ctx.prs.slides)))


@RULES.op(slide=INDEX, shape=INDEX, keep=choice(True, False))
def delete_shape(ctx, slide, shape, keep):
    found = targets.shape(ctx, slide, shape)
    if keep:
        ctx.stash.append(("shape", found))
    element = ctx.get("element", lambda: found.element)
    ctx.call("remove", lambda: element.getparent().remove(element))
    ctx.call("after", lambda: (found.name, found.shape_id))


@RULES.op(
    slide=INDEX, shape=INDEX, value=choice("rId2", "rId3", "rId1", "rId999", "", "x")
)
def break_reference(ctx, slide, shape, value):
    """Point a picture, chart or hyperlink at another relationship id, then read through it."""
    found = targets.shape(ctx, slide, shape)
    holders = ctx.get(
        "holders",
        lambda: found.element.xpath(".//a:blip | .//c:chart | .//a:hlinkClick"),
    )
    if not holders:
        raise Skip
    name = ctx.imp("oxml.ns").qn(
        "r:embed" if holders[0].tag.endswith("blip") else "r:id"
    )
    ctx.call("set", lambda: holders[0].set(name, value))
    if type(found).__name__ in ("Picture", "PlaceholderPicture"):
        ctx.call("image", lambda: found.image.sha1)
    elif type(found).__name__ == "GraphicFrame":
        ctx.call("chart", lambda: found.chart.chart_type)
    ctx.call("address", lambda: found.click_action.hyperlink.address)


@RULES.op(reads="pure", slide=INDEX, at=INDEX)
def walk(ctx, slide, at):
    element = _element(ctx, slide, SHAPE, at * 3)
    qn = ctx.imp("oxml.ns").qn
    ctx.call(
        "walk",
        lambda: (
            element.tag,
            element.text,
            element.tail,
            len(element),
            [c.tag for c in element],
            [c.tag for c in element.iterchildren()],
            sorted(element.attrib.items()),
            element.find(qn("a:t")) is None,
            len(element.findall(qn("a:p"))),
        ),
    )
    ctx.call(
        "around",
        lambda: [
            None if x is None else x.tag
            for x in (element.getparent(), element.getnext(), element.getprevious())
        ],
    )
    ctx.call("iter", lambda: [x.tag for x in element.iter()])
    _slide_xml(ctx, slide)
