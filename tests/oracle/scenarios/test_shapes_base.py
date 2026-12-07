"""`pptx.shapes.base` (`BaseShape`, `_PlaceholderFormat` as reached from a shape) and the shapes the
factories make: position, size, rotation, name, id, placeholder facts, equality and hashing."""

# (the lambdas handed to `m.attempt` run inside the loop that makes them)

from tests.oracle.harness import scenario

DECKS = [
    "shp-common-props.pptx",
    "shp-shapes.pptx",
    "shp-groupshape.pptx",
    "lyt-shapes.pptx",
    "mst-shapes.pptx",
    "shp-autoshape-adjustments.pptx",
    "shp-pos-and-size.pptx",
    "shp-connector-props.pptx",
    "shp-picture.pptx",
    "shp-access-chart.pptx",
    "shp-movie-props.pptx",
    "shp-access-ole-object.pptx",
    "shp-freeform.pptx",
]


def walk(shapes, depth=0):
    for shape in shapes:
        yield shape
        if type(shape).__name__ == "GroupShape" and depth < 4:
            yield from walk(shape.shapes, depth + 1)


def every_shape(m, fixtures=DECKS):
    """(label, shape) for each shape of each slide, layout and master of the decks, in order."""
    found = []
    for name in fixtures:
        prs = m.root.Presentation(m.fixture(name))
        for i, slide in enumerate(prs.slides):
            for j, shape in enumerate(walk(slide.shapes)):
                found.append((f"{name} slide {i} shape {j}", shape))
        for i, layout in enumerate(prs.slide_layouts):
            for j, shape in enumerate(walk(layout.shapes)):
                found.append((f"{name} layout {i} shape {j}", shape))
        for j, shape in enumerate(walk(prs.slide_master.shapes)):
            found.append((f"{name} master shape {j}", shape))
    return found


def read(m, label, shape, names):
    for attr in names:
        m.attempt(f"{label} {attr}", getattr, shape, attr)


OWN = ("Shape", "GroupShape", "BaseShape")
"""The shape classes this task ports; the others (pictures, connectors, graphic frames and the
placeholders) come with their own tasks and answer from `BaseShape` only where they do not
override it."""

READ = (
    "name",
    "shape_id",
    "left",
    "top",
    "width",
    "height",
    "rotation",
    "is_placeholder",
    "has_chart",
    "has_table",
    "has_text_frame",
)
COMMON = ("name", "shape_id", "rotation", "is_placeholder")
GEOMETRY = ("left", "top", "width", "height")


def names_for(shape):
    if type(shape).__name__ in OWN:
        return READ
    if shape.is_placeholder:
        return COMMON
    return COMMON + GEOMETRY


def writable(shape):
    return not shape.is_placeholder


@scenario
def scn_shape_properties_read(m, out):
    for label, shape in every_shape(m):
        m.record(f"{label} class", type(shape))
        read(m, label, shape, names_for(shape))
        if type(shape).__name__ in OWN:
            m.attempt(f"{label} shape_type", getattr, shape, "shape_type")
        m.record(f"{label} element tag", shape.element.tag)
        m.record(f"{label} element is _element", shape.element is shape._element)
        m.record(f"{label} part", [type(shape.part), str(shape.part.partname)])
        m.attempt(
            f"{label} placeholder_format", lambda s=shape: s.placeholder_format.type
        )


@scenario
def scn_shape_properties_write(m, out):
    values = (0, 1, 914400, -914400, 27273042316900, -27273042329600)
    for fixture in ("shp-common-props.pptx", "shp-shapes.pptx", "shp-groupshape.pptx"):
        prs = m.root.Presentation(m.fixture(fixture))
        for i, slide in enumerate(prs.slides):
            for j, shape in enumerate(slide.shapes):
                label = f"{fixture} {i}.{j}"
                if not writable(shape):
                    continue
                for k, value in enumerate(values):
                    m.attempt(f"{label} v{k} left", setattr, shape, "left", value)
                    m.attempt(f"{label} v{k} top", setattr, shape, "top", value)
                    m.attempt(f"{label} v{k} width", setattr, shape, "width", value)
                    m.attempt(f"{label} v{k} height", setattr, shape, "height", value)
                    read(m, f"{label} v{k}", shape, ("left", "top", "width", "height"))
        prs.save(f"{out}/{fixture}")


@scenario
def scn_shape_setter_failures(m, out):
    prs = m.root.Presentation(m.fixture("shp-common-props.pptx"))
    shapes = list(prs.slides[0].shapes)
    bad = [
        "text",
        "1",
        None,
        1.5,
        2**70,
        -(2**70),
        10**5000,
        27273042316901,
        True,
        [],
        b"1",
        1j,
        float("nan"),
        float("inf"),
    ]
    for si in (0, 3, 4, 5):
        shape = shapes[si]
        for attr in ("left", "top", "width", "height", "rotation", "name"):
            before = str(shape.element.xml)
            for k, value in enumerate(bad):
                m.attempt(f"s{si} {attr} bad{k}", setattr, shape, attr, value)
            m.record(
                f"s{si} {attr} xml {'changed' if str(shape.element.xml) != before else 'same'}",
                str(shape.element.xml),
            )
    for attr in (
        "shape_id",
        "has_text_frame",
        "shape_type",
        "part",
        "element",
        "is_placeholder",
    ):
        m.attempt(f"read-only {attr}", setattr, shapes[0], attr, 1)
    m.attempt("delete left", delattr, shapes[0], "left")


@scenario
def scn_pos_size_rotation(m, out):
    prs = m.root.Presentation(m.fixture("shp-pos-and-size.pptx"))
    for i, slide in enumerate(prs.slides):
        shape = slide.shapes[0]
        for value in (
            0.0,
            45.0,
            90,
            359.9999,
            360.0,
            361.5,
            -45.0,
            -360,
            725.25,
            1e-7,
            -1e-7,
            3.14159,
        ):
            m.attempt(f"s{i} rot {value}", setattr, shape, "rotation", value)
            read(m, f"s{i} after rot {value}", shape, ("rotation",))
            m.record(
                f"s{i} xfrm rot {value}",
                [e.get("rot") for e in shape.element.xpath(".//a:xfrm")],
            )
        m.attempt(f"s{i} rot str", setattr, shape, "rotation", "45")
        m.attempt(f"s{i} rot None", setattr, shape, "rotation", None)
        m.attempt(f"s{i} rot huge", setattr, shape, "rotation", 10**30)
        m.record(f"s{i} xml", str(shape.element.xml))
    prs.save(f"{out}/pos-and-size.pptx")


@scenario
def scn_shape_without_transform(m, out):
    prs = m.root.Presentation(m.fixture("shp-shapes.pptx"))
    group = prs.slides[1].shapes[3]
    bare = group.shapes.add_textbox(0, 0, 10, 10)
    xfrm = bare.element.xpath("./p:spPr/a:xfrm")[0]
    xfrm.getparent().remove(xfrm)
    m.record("no xfrm", [bare.left, bare.top, bare.width, bare.height, bare.rotation])
    bare.left = 100
    m.record("after left", [bare.left, bare.top, bare.width, bare.height])
    m.record("xml", str(bare.element.xml))
    bare.rotation = -90
    bare.height = 5
    m.record("xml 2", str(bare.element.xml))
    prs.save(f"{out}/no-transform.pptx")


@scenario
def scn_shape_name_write(m, out):
    prs = m.root.Presentation(m.fixture("shp-common-props.pptx"))
    for k, shape in enumerate(prs.slides[0].shapes):
        old = shape.name
        shape.name = f"Renamed {k}"
        m.record(f"shape {k}", [old, shape.name, shape.shape_id])
    shape = prs.slides[0].shapes[0]
    for value in ("", "a&b", "<x>", 'q"uote', "tab\t", "unié中", "x" * 1000):
        m.attempt(f"name {value[:8]!r}", setattr, shape, "name", value)
        m.record(f"name {value[:8]!r} read", shape.name)
    m.record("xml", str(shape.element.xml)[:600])
    prs.save(f"{out}/names.pptx")


@scenario
def scn_shape_equality_and_hash(m, out):
    prs = m.root.Presentation(m.fixture("shp-common-props.pptx"))
    slide = prs.slides[0]
    first, again = slide.shapes[0], slide.shapes[0]
    other = slide.shapes[1]
    m.record(
        "same element proxies",
        [
            first == again,
            first != again,
            first is again,
            first == other,
            first != other,
        ],
    )
    m.record(
        "vs non shapes",
        [first == 1, first != 1, first == None, first != None, first == first.element],
    )
    m.record("element identity", first.element is again.element)
    m.record("slide 2 same name", prs.slides[1].shapes[0] == first)
    m.attempt("hash", hash, first)
    m.attempt("set", set, [first])
    m.attempt("dict key", lambda: {first: 1})
    m.record(
        "hash attr",
        type(type(first).__dict__.get("__hash__", 0)).__name__
        if "__hash__" in type(first).__dict__
        else "inherited",
    )
    m.record(
        "proxy lists", [a == b for a, b in zip(list(slide.shapes), list(slide.shapes))]
    )
    m.record(
        "group child",
        [s == t for s, t in zip(slide.shapes[3].shapes, slide.shapes[3].shapes)],
    )
    m.attempt("repr", lambda: repr(first).split(" at ")[0])
    m.record("in list", [first in [again], other in [again]])


@scenario
def scn_shape_construction(m, out):
    base = m.imp("shapes.base")
    autoshape = m.imp("shapes.autoshape")
    prs = m.root.Presentation(m.fixture("shp-common-props.pptx"))
    sp = prs.slides[0].shapes[0].element
    m.attempt("BaseShape()", base.BaseShape)
    m.attempt("BaseShape(1)", base.BaseShape, 1)
    m.attempt("BaseShape(1,2,3)", base.BaseShape, 1, 2, 3)
    m.attempt(
        "BaseShape kw", lambda: base.BaseShape(shape_elm=sp, parent=None).element is sp
    )
    m.attempt("BaseShape wrong kw", lambda: base.BaseShape(shape=sp, parent=None))
    bare = base.BaseShape(sp, prs.slides[0].shapes)
    m.record(
        "bare",
        [
            bare.left,
            bare.name,
            bare.shape_id,
            bare.is_placeholder,
            bare.has_text_frame,
            bare.has_chart,
            bare.has_table,
        ],
    )
    m.attempt("bare shape_type", getattr, bare, "shape_type")
    m.record("bare part", bare.part is prs.slides[0].part)
    m.record(
        "bare eq", [bare == prs.slides[0].shapes[0], prs.slides[0].shapes[0] == bare]
    )
    m.attempt("Shape()", autoshape.Shape)
    m.attempt(
        "Shape(None, None).has_text_frame",
        lambda: autoshape.Shape(None, None).has_text_frame,
    )
    m.attempt("Shape(None, None).left", lambda: autoshape.Shape(None, None).left)
    m.attempt("Shape(sp)", autoshape.Shape, sp)
    m.record(
        "subclass",
        [issubclass(autoshape.Shape, base.BaseShape), autoshape.Shape.__mro__[1:3]],
    )

    class Mine(autoshape.Shape):
        pass

    mine = Mine(sp, prs.slides[0].shapes)
    m.record(
        "subclass instance",
        [
            type(mine).__mro__[1],
            mine.left,
            mine == prs.slides[0].shapes[0],
            mine._sp is sp,
        ],
    )
    mine.extra = 5
    m.record("instance dict", mine.extra)


@scenario
def scn_shape_placeholder_format(m, out):
    prs = m.root.Presentation(m.fixture("shp-shapes.pptx"))
    for i, shape in enumerate(prs.slides[0].shapes):
        m.attempt(
            f"s0 {i} ph type",
            lambda s=shape: [
                s.placeholder_format.idx,
                s.placeholder_format.type,
                s.placeholder_format.element.tag,
                type(s.placeholder_format),
            ],
        )
        m.record(f"s0 {i} is_placeholder", shape.is_placeholder)
    for i, shape in enumerate(prs.slide_layouts[0].shapes):
        m.attempt(
            f"layout {i} ph",
            lambda s=shape: [s.placeholder_format.idx, s.placeholder_format.type],
        )
    for i, shape in enumerate(prs.slide_master.shapes):
        m.attempt(
            f"master {i} ph",
            lambda s=shape: [s.placeholder_format.idx, s.placeholder_format.type],
        )
    ph = prs.slides[0].shapes[0].placeholder_format
    m.record(
        "equality",
        [
            ph == prs.slides[0].shapes[0].placeholder_format,
            ph != prs.slides[0].shapes[0].placeholder_format,
            ph == 1,
        ],
    )
    m.attempt("hash", hash, ph)
    m.attempt("set idx", setattr, ph, "idx", 3)
    m.attempt("set type", setattr, ph, "type", 3)
    m.attempt("construct", lambda: type(ph)(None).idx)
    m.attempt("construct no args", type(ph))
    m.record("ph element", ph.element is ph._element)


@scenario
def scn_direct_element_mutation_then_read(m, out):
    prs = m.root.Presentation(m.fixture("shp-common-props.pptx"))
    shape = prs.slides[0].shapes[0]
    m.record(
        "before", [shape.left, shape.top, shape.width, shape.height, shape.rotation]
    )
    offs = shape.element.xpath("./p:spPr/a:xfrm/a:off")[0]
    exts = shape.element.xpath("./p:spPr/a:xfrm/a:ext")[0]
    xfrm = shape.element.xpath("./p:spPr/a:xfrm")[0]
    offs.set("x", "12345")
    offs.set("y", "-5")
    exts.set("cx", "777")
    exts.set("cy", "888")
    xfrm.set("rot", "5400000")
    m.record(
        "after set", [shape.left, shape.top, shape.width, shape.height, shape.rotation]
    )
    xfrm.getparent().remove(xfrm)
    m.record(
        "after remove xfrm",
        [shape.left, shape.top, shape.width, shape.height, shape.rotation],
    )
    shape.width = 50
    m.record(
        "after write",
        [shape.left, shape.top, shape.width, shape.height, shape.rotation],
    )
    offs.set("x", "oops")
    m.attempt("bad attr", getattr, shape, "left")
    shape.element.getparent().remove(shape.element)
    m.record("detached", [shape.left, shape.name, shape.shape_id])
    m.record("remaining", [s.name for s in prs.slides[0].shapes])
    prs.save(f"{out}/mutated.pptx")


@scenario
def scn_shape_flip_and_group_transform(m, out):
    prs = m.root.Presentation(m.fixture("shp-common-props.pptx"))
    for si, slide in enumerate(prs.slides):
        for i, shape in enumerate(slide.shapes):
            if not writable(shape):
                continue
            xfrm = shape.element.xpath(".//a:xfrm | .//p:xfrm")
            m.record(
                f"s{si} {i} xfrm attrs",
                [
                    sorted(x.attrib.items()) if hasattr(x, "attrib") else None
                    for x in xfrm[:1]
                ],
            )
            m.record(f"s{si} {i} flips", [shape.element.flipH, shape.element.flipV])
            shape.element.flipH = True
            shape.element.rot = 12.5
            m.record(
                f"s{si} {i} after",
                [shape.element.flipH, shape.element.flipV, shape.rotation],
            )
    prs.save(f"{out}/flips.pptx")


@scenario
def scn_subshape(m, out):
    shapes = m.imp("shapes")
    prs = m.root.Presentation(m.fixture("shp-common-props.pptx"))
    slide = prs.slides[0]
    sub = shapes.Subshape(slide.shapes[0])
    m.record("subshape", [sub._parent is slide.shapes[0], sub.part is slide.part])
    m.attempt("part set", setattr, sub, "part", 1)
    m.attempt("no args", shapes.Subshape)
    m.attempt("two args", shapes.Subshape, 1, 2)
    m.attempt("kw", lambda: shapes.Subshape(parent=slide).part is slide.part)
    m.attempt("bad kw", lambda: shapes.Subshape(par=slide))
    m.attempt("no part", lambda: shapes.Subshape(object()).part)
    m.attempt("none parent", lambda: shapes.Subshape(None).part)
    m.attempt("hash", lambda: isinstance(hash(sub), int))
    m.attempt("repr", lambda: repr(sub).split(" at ")[0])

    class Mine(shapes.Subshape):
        pass

    mine = Mine(slide)
    mine.extra = 1
    m.record("subclass", [mine.part is slide.part, mine.extra])
