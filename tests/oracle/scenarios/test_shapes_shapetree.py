"""`pptx.shapes.shapetree`: the shape collections of slides, layouts, masters and groups, their
factories, the `add_*` methods this task owns, `title`, `index`, turbo-add mode and group extents."""

# ruff: noqa: B018, B023, BLE001, S112
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

import atexit
import contextlib
import gc
import hashlib
import io
import os
import pathlib
import re
import shutil
import tempfile
import zipfile

from tests.oracle import images
from tests.oracle.chart_kit import embedded_workbooks
from tests.oracle.harness import scenario

GROUP_DECK = "shp-groupshape.pptx"
SHAPES_DECK = "shp-shapes.pptx"
COMMON_DECK = "shp-common-props.pptx"


def describe(shape):
    return [type(shape), shape.name, shape.shape_id]


def geometry(shape):
    return [shape.left, shape.top, shape.width, shape.height]


def everything(m):
    """(label, shapes) for each collection of a few decks, groups included."""
    found = []
    for name in (
        SHAPES_DECK,
        COMMON_DECK,
        GROUP_DECK,
        "lyt-shapes.pptx",
        "mst-shapes.pptx",
    ):
        prs = m.root.Presentation(m.fixture(name))
        for i, slide in enumerate(prs.slides):
            found.append((f"{name} slide {i}", slide.shapes))
            for j, shape in enumerate(slide.shapes):
                if type(shape).__name__ == "GroupShape":
                    found.append((f"{name} slide {i} group {j}", shape.shapes))
        for i, layout in enumerate(prs.slide_layouts):
            found.append((f"{name} layout {i}", layout.shapes))
            found.append((f"{name} layout {i} placeholders", layout.placeholders))
        found.append((f"{name} master", prs.slide_master.shapes))
        found.append((f"{name} master placeholders", prs.slide_master.placeholders))
    return found


@scenario
def scn_shapes_sequence(m, out):
    for label, shapes in everything(m):
        n = len(shapes)
        m.record(f"{label} class", [type(shapes), n])
        m.record(f"{label} list", [describe(s) for s in shapes])
        for idx in sorted(
            {-n - 2, -n - 1, -n, -1, 0, 1, n - 1, n, n + 1, 10**6, -(10**6), 10**30}
        ):
            m.attempt(f"{label} [{idx}]", lambda i=idx: describe(shapes[i]))
        for key in ("a", None, 1.0, 0.5, True, slice(0, 1), slice(None), (0,), [0]):
            m.attempt(f"{label} [{key!r}]", lambda k=key: shapes[k])
        m.record(
            f"{label} stable",
            [shapes[0] == shapes[0], list(shapes) == list(shapes)] if n else "empty",
        )
        m.record(
            f"{label} twice",
            [[s.shape_id for s in shapes], [s.shape_id for s in shapes]],
        )
        m.record(
            f"{label} parent",
            [
                shapes.parent is not None,
                shapes.part is not None,
                shapes.element is shapes._element
                if hasattr(shapes, "element")
                else None,
            ],
        )
        if n:
            m.record(f"{label} shape parent", shapes[0].part is shapes.part)
        m.attempt(f"{label} index", lambda: [shapes.index(s) for s in shapes])
        m.attempt(f"{label} bool", bool, shapes)
        m.attempt(f"{label} hash", lambda: isinstance(hash(shapes), int))
        m.attempt(f"{label} contains", lambda: [s in shapes for s in shapes])


@scenario
def scn_shape_factories(m, out):
    for name in (
        SHAPES_DECK,
        COMMON_DECK,
        GROUP_DECK,
        "lyt-shapes.pptx",
        "mst-shapes.pptx",
        "shp-movie-props.pptx",
        "shp-picture.pptx",
        "shp-connector-props.pptx",
        "shp-access-chart.pptx",
        "shp-freeform.pptx",
        "shp-access-ole-object.pptx",
    ):
        prs = m.root.Presentation(m.fixture(name))
        for i, slide in enumerate(prs.slides):
            m.record(f"{name} slide {i}", [type(s) for s in slide.shapes])
        for i, layout in enumerate(prs.slide_layouts):
            m.record(f"{name} layout {i}", [type(s) for s in layout.shapes])
            m.record(
                f"{name} layout {i} placeholders",
                [type(s) for s in layout.placeholders],
            )
        m.record(f"{name} master", [type(s) for s in prs.slide_master.shapes])
        m.record(
            f"{name} master placeholders",
            [type(s) for s in prs.slide_master.placeholders],
        )


@scenario
def scn_factory_functions(m, out):
    shapetree = m.imp("shapes.shapetree")
    prs = m.root.Presentation(m.fixture(SHAPES_DECK))
    slide = prs.slides[0]
    layout = prs.slide_layouts[0]
    master = prs.slide_master
    group_slide = prs.slides[1]
    for label, shapes, factory in (
        ("base", slide.shapes, shapetree.BaseShapeFactory),
        ("slide", slide.shapes, shapetree.SlideShapeFactory),
        ("layout", layout.shapes, shapetree._LayoutShapeFactory),
        ("master", master.shapes, shapetree._MasterShapeFactory),
        ("slide ph", slide.shapes, shapetree._SlidePlaceholderFactory),
    ):
        for i, shape in enumerate(list(shapes) + list(group_slide.shapes)):
            element = shape.element
            parent = shapes
            m.attempt(f"{label} {i}", lambda: describe(factory(element, parent)))
            made = None
            try:
                made = factory(element, parent)
            except Exception:
                continue
            m.record(
                f"{label} {i} parent",
                [made._parent is parent, made.element is element, made == shape],
            )
    m.attempt("base no args", shapetree.BaseShapeFactory)
    m.attempt("base one arg", shapetree.BaseShapeFactory, slide.shapes[0].element)
    m.attempt("base none", shapetree.BaseShapeFactory, None, None)
    m.attempt("base str", shapetree.BaseShapeFactory, "x", None)
    m.attempt("slide none", shapetree.SlideShapeFactory, None, None)
    m.attempt(
        "base kw",
        lambda: type(
            shapetree.BaseShapeFactory(shape_elm=slide.shapes[0].element, parent=None)
        ),
    )
    m.attempt("layout none", shapetree._LayoutShapeFactory, None, None)
    m.attempt("master none", shapetree._MasterShapeFactory, None, None)
    nvpr = slide.shapes[3].element
    m.attempt(
        "pic with video",
        lambda: type(shapetree.BaseShapeFactory(prs.slides[1].shapes[1].element, None)),
    )
    m.record("tag type", [nvpr.tag])


@scenario
def scn_add_shape(m, out):
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    util = m.imp("util")
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shapes = slide.shapes
    first = shapes.add_shape(MSO_SHAPE.RECTANGLE, 10, 20, 30, 40)
    m.record(
        "first", [describe(first), geometry(first), first.shape_type, type(shapes)]
    )
    for label, args in (
        ("floats", (MSO_SHAPE.OVAL, 1.9, 2.1, 3.5, 4.5)),
        ("negative", (MSO_SHAPE.OVAL, -5, -6, 7, 8)),
        (
            "lengths",
            (MSO_SHAPE.CHEVRON, util.Inches(1), util.Cm(2), util.Pt(3), util.Mm(4)),
        ),
        ("zero", (MSO_SHAPE.PENTAGON, 0, 0, 0, 0)),
        ("big", (MSO_SHAPE.OVAL, 10**12, 10**12, 10**12, 10**12)),
        ("int value id", (1, 1, 1, 1, 1)),
        ("bools", (MSO_SHAPE.OVAL, True, False, True, False)),
    ):
        m.attempt(label, lambda a=args: describe(shapes.add_shape(*a)))
    for label, args in (
        ("str position", (MSO_SHAPE.OVAL, "1", 2, 3, 4)),
        ("none", (MSO_SHAPE.OVAL, None, 2, 3, 4)),
        ("str size", (MSO_SHAPE.OVAL, 1, 2, "3", 4)),
        ("bad id", (9999, 1, 2, 3, 4)),
        ("none id", (None, 1, 2, 3, 4)),
        ("str id", ("rect", 1, 2, 3, 4)),
        ("unhashable id", ([], 1, 2, 3, 4)),
        ("nan", (MSO_SHAPE.OVAL, float("nan"), 2, 3, 4)),
        ("inf", (MSO_SHAPE.OVAL, 1, float("inf"), 3, 4)),
        ("complex", (MSO_SHAPE.OVAL, 1j, 2, 3, 4)),
        ("too few", (MSO_SHAPE.OVAL, 1, 2, 3)),
        ("too many", (MSO_SHAPE.OVAL, 1, 2, 3, 4, 5)),
        ("negative size", (MSO_SHAPE.OVAL, 1, 2, -3, 4)),
    ):
        before = len(shapes)
        m.attempt(label, lambda a=args: shapes.add_shape(*a))
        m.record(f"{label} count", len(shapes) - before)
    m.attempt(
        "kwargs",
        lambda: describe(
            shapes.add_shape(
                autoshape_type_id=MSO_SHAPE.OVAL, left=1, top=2, width=3, height=4
            )
        ),
    )
    m.attempt(
        "kw mixed",
        lambda: describe(shapes.add_shape(MSO_SHAPE.OVAL, 1, 2, width=3, height=4)),
    )
    m.attempt("bad kw", lambda: shapes.add_shape(MSO_SHAPE.OVAL, 1, 2, 3, 4, extra=1))
    m.record("names", [s.name for s in shapes])
    m.record("ids", [s.shape_id for s in shapes])
    m.record("xml", str(shapes[1].element.xml))
    for member in (
        MSO_SHAPE.NO_SYMBOL,
        MSO_SHAPE.ACTION_BUTTON_HOME,
        MSO_SHAPE.LEFT_RIGHT_UP_ARROW,
    ):
        shape = shapes.add_shape(member, 1, 2, 3, 4)
        m.record(f"{member.name}", [shape.name, shape.auto_shape_type])
    m.attempt("repr", lambda: repr(shapes).split(" at ")[0])
    prs.save(f"{out}/add-shape.pptx")
    again = m.root.Presentation(f"{out}/add-shape.pptx")
    m.record("reopened", [[describe(s) + geometry(s) for s in again.slides[0].shapes]])


@scenario
def scn_add_textbox(m, out):
    util = m.imp("util")
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shapes = slide.shapes
    tb = shapes.add_textbox(10, 20, 30, 40)
    m.record(
        "first",
        [
            describe(tb),
            geometry(tb),
            tb.shape_type,
            tb.has_text_frame,
            str(tb.element.xml),
        ],
    )
    for label, args in (
        ("floats", (1.9, 2.1, 3.5, 4.5)),
        ("lengths", (util.Inches(1), util.Cm(2), util.Pt(3), util.Mm(4))),
        ("negative", (-1, -2, 3, 4)),
        ("big", (10**12, 10**12, 10**12, 10**12)),
        ("bools", (True, False, True, False)),
    ):
        m.attempt(label, lambda a=args: describe(shapes.add_textbox(*a)))
    for label, args in (
        ("str", ("1", 2, 3, 4)),
        ("none", (1, None, 3, 4)),
        ("nan", (1, 2, float("nan"), 4)),
        ("too few", (1, 2, 3)),
        ("too many", (1, 2, 3, 4, 5)),
        ("negative size", (1, 2, -3, 4)),
    ):
        before = len(shapes)
        m.attempt(label, lambda a=args: shapes.add_textbox(*a))
        m.record(f"{label} count", len(shapes) - before)
    m.attempt(
        "kwargs", lambda: describe(shapes.add_textbox(left=1, top=2, width=3, height=4))
    )
    m.record("names", [s.name for s in shapes])
    prs.save(f"{out}/add-textbox.pptx")
    again = m.root.Presentation(f"{out}/add-textbox.pptx")
    m.record("reopened", [[describe(s) + geometry(s) for s in again.slides[0].shapes]])


@scenario
def scn_add_to_existing_decks(m, out):
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    for name in (SHAPES_DECK, COMMON_DECK, GROUP_DECK):
        prs = m.root.Presentation(m.fixture(name))
        for i, slide in enumerate(prs.slides):
            before = [s.shape_id for s in slide.shapes]
            shape = slide.shapes.add_shape(MSO_SHAPE.OVAL, 5, 6, 7, 8)
            tb = slide.shapes.add_textbox(5, 6, 7, 8)
            group = slide.shapes.add_group_shape()
            m.record(
                f"{name} {i}",
                [
                    before,
                    describe(shape),
                    describe(tb),
                    describe(group),
                    [s.shape_id for s in slide.shapes],
                ],
            )
        prs.save(f"{out}/{name}")
    prs = m.root.Presentation(m.fixture(SHAPES_DECK))
    m.attempt(
        "layout add_shape", lambda: prs.slide_layouts[0].shapes.add_shape(1, 1, 2, 3, 4)
    )
    m.attempt(
        "layout add_textbox",
        lambda: prs.slide_layouts[0].shapes.add_textbox(1, 2, 3, 4),
    )
    m.attempt(
        "master add_textbox", lambda: prs.slide_master.shapes.add_textbox(1, 2, 3, 4)
    )
    m.attempt(
        "layout add_group_shape", lambda: prs.slide_layouts[0].shapes.add_group_shape()
    )
    m.attempt(
        "layout index",
        lambda: prs.slide_layouts[0].shapes.index(prs.slide_layouts[0].shapes[0]),
    )
    m.attempt(
        "placeholders add",
        lambda: prs.slide_layouts[0].placeholders.add_shape(1, 1, 2, 3, 4),
    )


@scenario
def scn_shape_ids_after_delete_and_reuse(m, out):
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shapes = slide.shapes
    added = [shapes.add_shape(MSO_SHAPE.OVAL, i, i, 10, 10) for i in range(5)]
    m.record("ids", [s.shape_id for s in added])
    for victim in (added[1], added[4]):
        victim.element.getparent().remove(victim.element)
    m.record("after delete", [[s.shape_id for s in shapes]])
    reuse = shapes.add_shape(MSO_SHAPE.OVAL, 9, 9, 10, 10)
    m.record("next shape", [describe(reuse), shapes._next_shape_id])
    tb = shapes.add_textbox(1, 1, 1, 1)
    group = shapes.add_group_shape()
    m.record("textbox and group", [describe(tb), describe(group)])
    group.element.getparent().remove(group.element)
    group2 = shapes.add_group_shape()
    m.record("group again", [describe(group2)])
    for s in list(shapes):
        s.element.getparent().remove(s.element)
    m.record(
        "emptied",
        [len(shapes), shapes._next_shape_id, describe(shapes.add_textbox(1, 1, 1, 1))],
    )
    child = shapes.add_group_shape()
    inner = child.shapes.add_textbox(1, 1, 1, 1)
    m.record(
        "in group",
        [
            describe(child),
            describe(inner),
            child.shapes._next_shape_id,
            shapes._next_shape_id,
        ],
    )
    prs.save(f"{out}/ids.pptx")


@scenario
def scn_turbo_add_enabled(m, out):
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    prs = m.root.Presentation(m.fixture(SHAPES_DECK))
    shapes = prs.slides[0].shapes
    m.record("default", [shapes.turbo_add_enabled, shapes._cached_max_shape_id])
    shapes.turbo_add_enabled = True
    m.record(
        "on",
        [
            shapes.turbo_add_enabled,
            shapes._cached_max_shape_id,
            shapes._next_shape_id,
            shapes._next_shape_id,
        ],
    )
    a = shapes.add_shape(MSO_SHAPE.OVAL, 1, 2, 3, 4)
    b = shapes.add_textbox(1, 2, 3, 4)
    m.record("added", [describe(a), describe(b), shapes._cached_max_shape_id])
    shapes.turbo_add_enabled = False
    m.record("off", [shapes.turbo_add_enabled, shapes._cached_max_shape_id])
    for k, value in enumerate(
        (1, 0, "x", "", [], [0], None, 0.0, object(), True, False)
    ):
        m.attempt(f"set #{k}", setattr, shapes, "turbo_add_enabled", value)
        m.record(
            f"set #{k} read", [shapes.turbo_add_enabled, shapes._cached_max_shape_id]
        )
    shapes.turbo_add_enabled = True
    shapes.turbo_add_enabled = True
    m.record("re-enable", shapes._cached_max_shape_id)
    m.attempt("delete turbo", delattr, shapes, "turbo_add_enabled")
    other = prs.slides[1].shapes
    other.turbo_add_enabled = True
    m.record("other slide", [other._cached_max_shape_id, shapes._cached_max_shape_id])
    layout = prs.slide_layouts[0].shapes
    layout.turbo_add_enabled = True
    m.record("layout", [layout.turbo_add_enabled, layout._cached_max_shape_id])
    group = prs.slides[1].shapes[3].shapes
    group.turbo_add_enabled = True
    g = group.add_textbox(1, 2, 3, 4)
    m.record("group", [describe(g), group._cached_max_shape_id])
    prs.save(f"{out}/turbo.pptx")


@scenario
def scn_turbo_multiple_handles(m, out):
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    prs = m.root.Presentation(m.fixture(SHAPES_DECK))
    first = prs.slides[0].shapes
    second = prs.slides[0].shapes
    m.record(
        "distinct handles",
        [
            first is second,
            first == second if hasattr(first, "__eq__") else None,
            first.element is second.element if hasattr(first, "element") else None,
        ],
    )
    first.turbo_add_enabled = True
    second.turbo_add_enabled = True
    a = first.add_shape(MSO_SHAPE.OVAL, 1, 1, 1, 1)
    b = second.add_shape(MSO_SHAPE.OVAL, 1, 1, 1, 1)
    c = first.add_shape(MSO_SHAPE.OVAL, 1, 1, 1, 1)
    m.record(
        "colliding ids",
        [
            a.shape_id,
            b.shape_id,
            c.shape_id,
            [s.shape_id for s in prs.slides[0].shapes],
        ],
    )
    second.turbo_add_enabled = False
    d = second.add_textbox(1, 1, 1, 1)
    e = first.add_textbox(1, 1, 1, 1)
    m.record(
        "mixed", [d.shape_id, e.shape_id, [s.shape_id for s in prs.slides[0].shapes]]
    )
    prs.save(f"{out}/turbo-multiple.pptx")


@scenario
def scn_title(m, out):
    for name in (
        SHAPES_DECK,
        COMMON_DECK,
        GROUP_DECK,
        "shp-placeholder.pptx" if False else "shp-pos-and-size.pptx",
    ):
        prs = m.root.Presentation(m.fixture(name))
        for i, slide in enumerate(prs.slides):
            title = slide.shapes.title
            m.record(
                f"{name} {i}",
                [
                    type(title),
                    None if title is None else describe(title),
                    None if title is None else title.shape_id,
                ],
            )
            m.record(
                f"{name} {i} cached",
                [slide.shapes.title == title if title is not None else "none"],
            )
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    m.record("new title slide", [describe(slide.shapes.title)])
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    m.record("blank slide", slide.shapes.title)
    body = prs.slides.add_slide(prs.slide_layouts[1])
    m.record("body slide", [describe(body.shapes.title)])
    for ph in body.shapes:
        if ph.placeholder_format.idx == 0:
            ph.element.getparent().remove(ph.element)
    m.record("title removed", body.shapes.title)
    m.attempt("set title", setattr, body.shapes, "title", 1)
    m.attempt("layout title", getattr, prs.slide_layouts[0].shapes, "title")
    m.attempt(
        "group title",
        getattr,
        m.root.Presentation(m.fixture(GROUP_DECK)).slides[0].shapes[0].shapes,
        "title",
    )
    prs.save(f"{out}/title.pptx")


@scenario
def scn_group_shape(m, out):
    prs = m.root.Presentation(m.fixture(GROUP_DECK))
    group = prs.slides[0].shapes[0]
    m.record(
        "group",
        [
            type(group),
            group.shape_type,
            group.has_text_frame,
            describe(group),
            geometry(group),
        ],
    )
    shapes = group.shapes
    m.record(
        "shapes",
        [
            type(shapes),
            shapes is group.shapes,
            shapes.parent is group,
            len(shapes),
            [describe(s) for s in shapes],
        ],
    )
    m.record(
        "shapes element",
        [
            shapes._element is group.element,
            shapes._grpSp is group.element,
            shapes._spTree is group.element,
        ],
    )
    m.attempt("set shapes", setattr, group, "shapes", 1)
    m.attempt("set has_text_frame", setattr, group, "has_text_frame", True)
    m.attempt("set shape_type", setattr, group, "shape_type", 1)
    child = shapes.add_textbox(1000, 2000, 3000, 4000)
    m.record("after add", [geometry(group), describe(child), geometry(child)])
    group2 = m.imp("shapes.group").GroupShape(group.element, prs.slides[0].shapes)
    m.record(
        "second handle",
        [
            group2 == group,
            group2.shapes is not group.shapes,
            [s.shape_id for s in group2.shapes],
        ],
    )
    m.attempt("GroupShape()", m.imp("shapes.group").GroupShape)
    m.attempt(
        "GroupShape(None, None).shapes",
        lambda: m.imp("shapes.group").GroupShape(None, None).shapes,
    )
    m.attempt(
        "GroupShape(None, None).has_text_frame",
        lambda: m.imp("shapes.group").GroupShape(None, None).has_text_frame,
    )
    GroupShapes = m.imp("shapes.shapetree").GroupShapes
    m.attempt("GroupShapes()", GroupShapes)
    m.attempt("GroupShapes(1)", GroupShapes, 1)
    m.attempt("GroupShapes(1,2).parent", lambda: GroupShapes(1, 2).parent)
    m.attempt(
        "GroupShapes(grp, parent) mro",
        lambda: [c.__name__ for c in GroupShapes.__mro__],
    )
    prs.save(f"{out}/group-shape.pptx")


@scenario
def scn_group_moves_and_extents(m, out):
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    top = slide.shapes
    group = top.add_group_shape()
    m.record("empty", [geometry(group), str(group.element.xml)])
    a = group.shapes.add_shape(MSO_SHAPE.RECTANGLE, 100, 200, 300, 400)
    m.record("one", [geometry(group), geometry(a)])
    b = group.shapes.add_shape(MSO_SHAPE.OVAL, 450, 650, 150, 250)
    m.record("two", [geometry(group), geometry(b)])
    c = group.shapes.add_textbox(-50, 10, 20, 30)
    m.record("three", [geometry(group), geometry(c)])
    a.left = 5000
    m.record("child moved, group stale", geometry(group))
    group.shapes._recalculate_extents()
    m.record("recalculated", geometry(group))
    group.left = 7
    m.record("group moved", [geometry(group), geometry(a)])
    c.element.getparent().remove(c.element)
    group.shapes._recalculate_extents()
    m.record("after removal", geometry(group))
    inner = group.shapes.add_group_shape()
    m.record("inner empty", [geometry(group), geometry(inner)])
    inner.shapes.add_shape(MSO_SHAPE.OVAL, 10000, 20000, 300, 400)
    m.record("inner populated", [geometry(inner), geometry(group)])
    innermost = inner.shapes.add_group_shape()
    innermost.shapes.add_textbox(-9000, -9000, 10, 10)
    m.record("innermost", [geometry(innermost), geometry(inner), geometry(group)])
    m.record(
        "ids",
        [
            [s.shape_id for s in group.shapes],
            [s.shape_id for s in inner.shapes],
            [s.shape_id for s in top],
        ],
    )
    m.record("xml", str(group.element.xml))
    prs.save(f"{out}/group-extents.pptx")
    again = m.root.Presentation(f"{out}/group-extents.pptx")
    g = again.slides[0].shapes[0]
    m.record(
        "reopened", [geometry(g), [type(s) for s in g.shapes], geometry(g.shapes[-1])]
    )


@scenario
def scn_add_group_shape_with_shapes(m, out):
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    other = prs.slides.add_slide(prs.slide_layouts[6])
    shapes = slide.shapes
    a = shapes.add_shape(MSO_SHAPE.RECTANGLE, 100, 200, 300, 400)
    b = shapes.add_textbox(1, 2, 3, 4)
    c = other.shapes.add_shape(MSO_SHAPE.OVAL, 5, 6, 7, 8)
    group = shapes.add_group_shape([a, b])
    m.record(
        "two",
        [
            describe(group),
            geometry(group),
            [describe(s) for s in group.shapes],
            [describe(s) for s in shapes],
        ],
    )
    gen = shapes.add_group_shape(s for s in [c])
    m.record(
        "generator, foreign slide shape",
        [
            describe(gen),
            geometry(gen),
            [describe(s) for s in other.shapes],
            [describe(s) for s in shapes],
        ],
    )
    empty = shapes.add_group_shape(())
    m.record("empty tuple", [describe(empty), geometry(empty)])
    m.record(
        "none default",
        [
            describe(shapes.add_group_shape()),
            describe(shapes.add_group_shape(shapes=[])),
        ],
    )
    nested = shapes.add_group_shape([group, empty])
    m.record(
        "nested",
        [describe(nested), geometry(nested), [describe(s) for s in nested.shapes]],
    )
    for label, arg in (
        ("int", 5),
        ("str", "ab"),
        ("list of str", ["a"]),
        ("list of none", [None]),
        ("bad then good", [object(), a]),
        ("dict", {1: 2}),
        ("self", [nested]),
    ):
        before = [len(shapes), len(other.shapes)]
        m.attempt(label, lambda x=arg: describe(shapes.add_group_shape(x)))
        m.record(f"{label} counts", [before, [len(shapes), len(other.shapes)]])
    m.attempt("kw", lambda: describe(shapes.add_group_shape(shapes=[])))
    m.attempt("too many", lambda: shapes.add_group_shape([], []))
    m.attempt("bad kw", lambda: shapes.add_group_shape(shape=[]))
    m.record("final", [[describe(s) for s in shapes]])
    prs.save(f"{out}/group-with-shapes.pptx")


@scenario
def scn_group_index_and_membership(m, out):
    prs = m.root.Presentation(m.fixture(SHAPES_DECK))
    slide = prs.slides[1]
    shapes = slide.shapes
    m.record("index of each", [shapes.index(s) for s in shapes])
    m.record(
        "index of fresh proxy", [shapes.index(shapes[2]), shapes.index(slide.shapes[3])]
    )
    other = prs.slides[0].shapes[0]
    m.attempt("foreign shape", shapes.index, other)
    m.attempt("a string", shapes.index, "x")
    m.attempt("none", shapes.index, None)
    m.attempt("no args", shapes.index)
    m.attempt("two args", shapes.index, shapes[0], 1)
    m.attempt("kw", lambda: shapes.index(shape=shapes[1]))
    m.attempt(
        "group member",
        lambda: shapes.index(shapes[3].shapes[0]) if len(shapes[3].shapes) else "empty",
    )
    group_shapes = shapes[3].shapes
    m.record("group index", [[group_shapes.index(s) for s in group_shapes]])
    m.record(
        "element lookup",
        [
            shapes.index(
                m.imp("shapes.shapetree").BaseShapeFactory(shapes[2].element, shapes)
            )
        ],
    )


@scenario
def scn_iterator_semantics(m, out):
    m.imp("enum.shapes").MSO_SHAPE
    shapetree = m.imp("shapes.shapetree")
    prs = m.root.Presentation(m.fixture(SHAPES_DECK))
    shapes = prs.slides[1].shapes
    it = iter(shapes)
    m.record("iter protocol", [iter(it) is it, it is not iter(shapes)])
    m.record("first", describe(next(it)))
    shapes.add_textbox(1, 2, 3, 4)
    rest = [describe(s) for s in it]
    m.record("sees an append", rest)
    m.attempt("exhausted", next, it)
    m.attempt("exhausted again", next, it)
    it2 = iter(shapes)
    first = next(it2)
    first.element.getparent().remove(first.element)
    m.attempt("after removal of current", lambda: [describe(s) for s in it2])
    it3 = iter(shapes)
    next(it3)
    for s in list(shapes):
        s.element.getparent().remove(s.element)
    m.attempt("after clearing", lambda: [describe(s) for s in it3])
    m.record("empty", [len(shapes), list(shapes)])
    prs2 = m.root.Presentation(m.fixture(SHAPES_DECK))
    shapes2 = prs2.slides[1].shapes

    class Reentrant(shapetree.SlideShapes):
        calls = 0

        def _shape_factory(self, shape_elm):
            Reentrant.calls += 1
            if Reentrant.calls == 2:
                next(self.holder)
            return super()._shape_factory(shape_elm)

    reentrant = Reentrant(shapes2._spTree, shapes2.parent)
    reentrant.holder = iter(reentrant)
    m.attempt("reentrant", lambda: [describe(s) for s in reentrant.holder])
    m.attempt("after reentry error", lambda: next(reentrant.holder))

    class Failing(shapetree.SlideShapes):
        def _shape_factory(self, shape_elm):
            if shape_elm.shape_name == "Picture 7":
                raise RuntimeError("boom")
            return super()._shape_factory(shape_elm)

    failing = Failing(shapes2._spTree, shapes2.parent)
    it4 = iter(failing)
    m.record("failing first", describe(next(it4)))
    m.attempt("failing second", next, it4)
    m.attempt("after failure", next, it4)
    m.attempt("list of failing", list, failing)
    m.attempt("len of failing", len, failing)
    m.attempt("getitem of failing", lambda: failing[2])
    m.attempt("getitem before failing", lambda: describe(failing[0]))
    gen = (s for s in shapes2)
    m.record("generator expression", [describe(s) for s in gen])
    m.record("zip", [[describe(a) for a in pair] for pair in zip(shapes2, shapes2)][:2])
    m.record("enumerate", [(i, s.shape_id) for i, s in enumerate(shapes2)])
    m.record("reversed", [s.shape_id for s in reversed(list(shapes2))])
    m.attempt("reversed direct", lambda: list(reversed(shapes2)))
    m.attempt(
        "sorted",
        lambda: [s.shape_id for s in sorted(shapes2, key=lambda s: -s.shape_id)],
    )


@scenario
def scn_shapes_construction_and_subclassing(m, out):
    shapetree = m.imp("shapes.shapetree")
    prs = m.root.Presentation(m.fixture(SHAPES_DECK))
    slide = prs.slides[1]
    tree = slide.shapes._spTree
    for name in (
        "_BaseShapes",
        "_BaseGroupShapes",
        "SlideShapes",
        "LayoutShapes",
        "MasterShapes",
        "GroupShapes",
        "BasePlaceholders",
    ):
        cls = getattr(shapetree, name)
        m.attempt(f"{name}()", cls)
        m.attempt(f"{name}(1)", cls, 1)
        m.attempt(f"{name}(1,2,3)", cls, 1, 2, 3)
        m.attempt(
            f"{name} kw",
            lambda c=cls: (
                [
                    type(c(spTree=tree, parent=slide)),
                    c(spTree=tree, parent=slide).parent is slide,
                ]
                if name
                in ("_BaseShapes", "LayoutShapes", "MasterShapes", "BasePlaceholders")
                else [type(c(grpSp=tree, parent=slide))]
            ),
        )
        m.attempt(
            f"{name} ok",
            lambda c=cls: [
                len(c(tree, slide)),
                c(tree, slide).parent is slide,
                c(tree, slide)._element is tree,
                c(tree, slide)._spTree is tree,
                c(tree, slide)._cached_max_shape_id,
            ],
        )
    layout = prs.slide_layouts[0]
    ls = shapetree.LayoutShapes(layout._element.spTree, layout)
    m.record(
        "layout shapes by hand", [[describe(s) for s in ls], [type(s) for s in ls]]
    )
    ms = shapetree.MasterShapes(prs.slide_master._element.spTree, prs.slide_master)
    m.record("master shapes by hand", [[type(s) for s in ms]])
    lp = shapetree.LayoutPlaceholders(layout._element.spTree, layout)
    m.record("layout placeholders by hand", [[type(s) for s in lp]])
    mp = shapetree.MasterPlaceholders(
        prs.slide_master._element.spTree, prs.slide_master
    )
    m.record("master placeholders by hand", [[type(s) for s in mp]])

    class Mine(shapetree.SlideShapes):
        pass

    mine = Mine(tree, slide)
    mine.extra = 1
    m.record(
        "subclass",
        [
            len(mine),
            mine.extra,
            [type(s) for s in mine],
            mine.add_textbox(1, 2, 3, 4).name,
        ],
    )
    m.record(
        "mro",
        [
            [c.__name__ for c in shapetree.SlideShapes.__mro__],
            [c.__name__ for c in shapetree.GroupShapes.__mro__],
            [c.__name__ for c in shapetree.LayoutPlaceholders.__mro__],
        ],
    )
    m.record(
        "static members",
        [
            shapetree._BaseShapes._is_member_elm(None),
            shapetree.BasePlaceholders._is_member_elm(slide.shapes[0].element),
        ],
    )
    m.attempt(
        "ph_basename",
        lambda: [
            slide.shapes.ph_basename(p) for p in m.imp("enum.shapes").PP_PLACEHOLDER
        ],
    )
    m.attempt("ph_basename bad", slide.shapes.ph_basename, 999)


def chart_data(m, kind="category"):
    data = m.imp("chart.data")
    cd = data.CategoryChartData()
    cd.categories = ["a", "b"]
    cd.add_series("S", (1, 2))
    return cd


@scenario
def scn_add_chart_returns_graphicframe(m, out):
    embedded_workbooks(m)
    util = m.imp("util")
    enum = m.imp("enum.chart").XL_CHART_TYPE
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shapes = slide.shapes
    for label, box in (
        ("ints", (10, 20, 300, 400)),
        ("lengths", (util.Inches(1), util.Cm(2), util.Pt(3), util.Mm(4))),
        ("negative", (-5, -6, 7, 8)),
    ):
        frame = shapes.add_chart(enum.COLUMN_CLUSTERED, *box, chart_data(m))
        m.record(
            label,
            [
                type(frame),
                frame.name,
                frame.shape_id,
                [frame.left, frame.top, frame.width, frame.height],
                [type(v) for v in (frame.left, frame.top, frame.width, frame.height)],
                frame.has_chart,
                frame.has_table,
                frame.chart_part is frame.chart_part,
                type(frame.chart).__name__,
                str(frame.chart_part.partname),
                [s.name for s in shapes],
            ],
        )
        m.record(label + " xml", str(frame.element.xml))
    m.attempt(
        "floats",
        lambda: shapes.add_chart(enum.PIE, 1.5, 2.5, 3.5, 4.5, chart_data(m)),
    )
    m.record("after floats", [s.name for s in shapes])
    m.attempt("bad geometry", shapes.add_chart, enum.PIE, "a", 0, 1, 1, chart_data(m))
    m.record("after bad", [s.name for s in shapes])
    m.attempt("bad arity", shapes.add_chart, enum.PIE, 0, 0, 1, 1)
    m.attempt("too many", shapes.add_chart, enum.PIE, 0, 0, 1, 1, chart_data(m), 7)
    m.attempt(
        "bad keyword",
        lambda: shapes.add_chart(
            enum.PIE, 0, 0, 1, 1, chart_data=chart_data(m), extra=1
        ),
    )
    m.attempt(
        "keywords",
        lambda: describe(
            shapes.add_chart(
                chart_type=enum.PIE, x=0, y=0, cx=1, cy=1, chart_data=chart_data(m)
            )
        ),
    )
    group = shapes.add_group_shape()
    inner = group.shapes.add_chart(enum.LINE, 100, 200, 300, 400, chart_data(m))
    m.record(
        "group",
        [
            describe(inner),
            geometry(inner),
            geometry(group),
            [group.left, group.top, group.width, group.height],
            [s.name for s in group.shapes],
            str(inner.chart_part.partname),
        ],
    )
    second = group.shapes.add_chart(enum.PIE, 500, 600, 50, 60, chart_data(m))
    m.record(
        "group again",
        [describe(second), geometry(group), [s.name for s in group.shapes]],
    )
    m.record("slide shapes", [s.name for s in shapes])
    m.attempt("layout shapes", lambda: prs.slide_layouts[6].shapes.add_chart)
    m.attempt("master shapes", lambda: prs.slide_master.shapes.add_chart)
    prs.save(f"{out}/add-chart.pptx")
    again = m.root.Presentation(f"{out}/add-chart.pptx")
    m.record(
        "reopened",
        [
            [(type(s).__name__, s.name, s.shape_id) for s in again.slides[0].shapes],
            sorted(
                str(p.partname)
                for p in again.part.package.iter_parts()
                if "chart" in str(p.partname)
            ),
        ],
    )
    over = m.root.Presentation(m.fixture(SHAPES_DECK))
    existing = over.slides[0].shapes
    frame = existing.add_chart(enum.BAR_CLUSTERED, 0, 0, 100, 100, chart_data(m))
    m.record("existing deck", [describe(frame), [s.shape_id for s in existing]])


def traced(blob):
    log = []

    class Trace(io.BytesIO):
        def read(self, *a):
            log.append(("read", a))
            return super().read(*a)

        def seek(self, *a):
            log.append(("seek", a))
            return super().seek(*a)

        def tell(self, *a):
            log.append(("tell", a))
            return super().tell(*a)

    return Trace(blob), log


def scratch_files(**blobs):
    base = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, base, ignore_errors=True)
    paths = {"dir": base}
    for name, blob in blobs.items():
        paths[name] = os.path.join(base, name)
        with open(paths[name], "wb") as f:
            f.write(blob)
    return paths


def rels_of(part):
    return [
        [r.rId, r.reltype.rsplit("/", 1)[1], str(r.target_part.partname)]
        for r in part.rels.values()
        if not r.is_external
    ]


def blank_slide(m):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    return prs, slide


def media_names(prs):
    pkg = prs.part.package
    return sorted(
        str(p.partname)
        for p in pkg.iter_parts()
        if str(p.partname).startswith("/ppt/media/")
    )


def movie_facts(movie):
    return [
        type(movie).__name__,
        movie.name,
        movie.shape_id,
        movie.shape_type,
        movie.media_type,
        geometry(movie),
        movie.poster_frame.sha1,
        movie.poster_frame.ext,
    ]


def timing_xml(slide):
    return [str(t.xml) for t in slide._element.xpath("p:timing")]


@scenario
def scn_add_movie_default_custom_poster(m, out):
    util = m.imp("util")
    prs, slide = blank_slide(m)
    stream, log = traced(b"MOVIEBYTES")
    movie = slide.shapes.add_movie(stream, 0, 0, util.Inches(1), util.Inches(1))
    m.record("stream calls", log)
    m.record("movie", movie_facts(movie))
    m.record("media format cached", movie.media_format is movie.media_format)
    m.record("rels", rels_of(slide.part))
    m.record(
        "media part",
        [
            type(slide.part.related_part("rId2")).__name__,
            slide.part.related_part("rId2").content_type,
        ],
    )
    m.record("pic xml", str(movie._element.xml))
    m.record("timing xml", timing_xml(slide))
    m.record("shape ids", [s.shape_id for s in slide.shapes])
    png = images.png(30, 20, phys=(3780, 3780, 1))
    paths = scratch_files(**{"poster.png": png, "clip.final.MOV": b"PATHMOVIE"})
    by_path = slide.shapes.add_movie(
        paths["clip.final.MOV"],
        100,
        200,
        300,
        400,
        poster_frame_image=paths["poster.png"],
        mime_type="video/quicktime",
    )
    m.record(
        "path movie and path poster", [movie_facts(by_path), rels_of(slide.part)[-3:]]
    )
    by_stream = slide.shapes.add_movie(
        io.BytesIO(b"THIRD"), 5, 6, 7, 8, io.BytesIO(png), "video/mp4"
    )
    m.record(
        "stream movie and stream poster",
        [movie_facts(by_stream), rels_of(slide.part)[-3:]],
    )
    again = slide.shapes.add_movie(
        io.BytesIO(b"FOURTH"), 1, 2, 3, 4, poster_frame_image=paths["poster.png"]
    )
    m.record(
        "the same poster is shared", [movie_facts(again)[1:4], rels_of(slide.part)[-3:]]
    )
    default_again = slide.shapes.add_movie(io.BytesIO(b"FIFTH"), 1, 2, 3, 4)
    m.record(
        "the default poster is shared",
        [movie_facts(default_again)[1:4], rels_of(slide.part)[-3:]],
    )
    m.record("all timing", timing_xml(slide))
    m.record("shapes", [[type(s).__name__, s.name, s.shape_id] for s in slide.shapes])
    big = slide.shapes.add_movie(io.BytesIO(b"BIG"), 10**30, -1, 10**20, 0)
    m.record(
        "huge and negative geometry", [geometry(big), str(big._element.xml)[-420:]]
    )
    keyword = slide.shapes.add_movie(
        movie_file=io.BytesIO(b"KW"),
        left=1,
        top=2,
        width=3,
        height=4,
        mime_type="video/mpeg",
    )
    m.record("keywords", [movie_facts(keyword)[1:4], rels_of(slide.part)[-2:]])
    group = slide.shapes.add_group_shape()
    m.attempt("a group has no add_movie", getattr, group.shapes, "add_movie")
    m.attempt(
        "a layout has no add_movie", getattr, prs.slide_layouts[0].shapes, "add_movie"
    )
    path = os.path.join(out, "add-movie.pptx")
    prs.save(path)
    with zipfile.ZipFile(path) as z:
        names = sorted(n for n in z.namelist() if "media" in n)
        m.record("members", names)
        m.record("blobs", [[n, hashlib.sha1(z.read(n)).hexdigest()[:8]] for n in names])
        content_types = z.read("[Content_Types].xml").decode()
        m.record(
            "content types",
            sorted(
                re.findall(
                    r'<(?:Default Extension|Override PartName)="([^"]+)" ContentType="([^"]+)"',
                    content_types,
                )
            ),
        )
    reopened = m.root.Presentation(path)
    rslide = reopened.slides[0]
    m.record(
        "reopened shapes",
        [[type(s).__name__, s.name, s.shape_id] for s in rslide.shapes],
    )
    m.record(
        "reopened movie",
        movie_facts(next(s for s in rslide.shapes if type(s).__name__ == "Movie")),
    )
    m.record("reopened rels", rels_of(rslide.part))
    m.record("reopened timing", timing_xml(rslide))
    extra = rslide.shapes.add_movie(
        io.BytesIO(b"MOVIEBYTES"), 0, 0, 1, 1, mime_type="video/avi"
    )
    m.record("reopened dedupe", [movie_facts(extra)[1:4], rels_of(rslide.part)[-3:]])


@scenario
def scn_add_movie_to_a_slide_with_timing(m, out):
    prs = m.root.Presentation(m.fixture("shp-movie-props.pptx"))
    slide = prs.slides[0]
    before = timing_xml(slide)
    m.record("before", [before, rels_of(slide.part), media_names(prs)])
    movie = slide.shapes.add_movie(
        io.BytesIO(b"ADDED"), 1, 2, 3, 4, mime_type="video/mp4"
    )
    m.record("movie", [movie_facts(movie), str(movie._element.xml)])
    m.record("timing grew", timing_xml(slide))
    m.record("rels", rels_of(slide.part))
    again = slide.shapes.add_movie(io.BytesIO(b"AGAIN"), 1, 2, 3, 4)
    m.record(
        "again", [movie_facts(again)[1:4], timing_xml(slide)[0].count("<p:video>")]
    )
    path = os.path.join(out, "movie-with-timing.pptx")
    prs.save(path)
    reopened = m.root.Presentation(path).slides[0]
    m.record(
        "reopened",
        [timing_xml(reopened) == timing_xml(slide), [s.name for s in reopened.shapes]],
    )


@scenario
def scn_video_dedupe_mime(m, out):
    prs, slide = blank_slide(m)
    first = slide.shapes.add_movie(io.BytesIO(b"MOVIEBYTES"), 0, 0, 1, 1)
    m.record("first", [first.name, rels_of(slide.part), media_names(prs)])
    wmv = slide.shapes.add_movie(
        io.BytesIO(b"MOVIEBYTES"), 0, 0, 1, 1, mime_type="video/x-ms-wmv"
    )
    m.record(
        "same bytes, other mime: no new part, name follows the mime",
        [
            wmv.name,
            wmv.shape_id,
            rels_of(slide.part),
            media_names(prs),
            str(slide._element.xml).count("<p:video>"),
        ],
    )
    mp4 = slide.shapes.add_movie(
        io.BytesIO(b"OTHER"), 0, 0, 1, 1, mime_type="video/mp4"
    )
    m.record("other bytes", [mp4.name, rels_of(slide.part)[-2:], media_names(prs)])
    for mime, ext in (
        ("video/x-msvideo", "avi"),
        ("video/avi", "avi"),
        ("video/msvideo", "avi"),
        ("video/quicktime", "mov"),
        ("video/mpeg", "mpg"),
        ("video/x-ms-asf", "asf"),
        ("application/x-shockwave-flash", "swf"),
        ("audio/mpeg", "vid"),
        ("", "vid"),
    ):
        got = slide.shapes.add_movie(
            io.BytesIO(b"B-" + mime.encode()), 0, 0, 1, 1, mime_type=mime
        )
        part = slide.part.related_part(rels_of(slide.part)[-3][0])
        m.record(f"mime {mime!r}", [got.name, str(part.partname), part.content_type])
    paths = scratch_files(
        **{
            "clip.final.MOV": b"PATHMOVIE",
            "UPPER.Mp4": b"UP",
            "noext": b"NE",
            ".hidden": b"HID",
            "trailing.": b"TR",
        }
    )
    for name in ("clip.final.MOV", "UPPER.Mp4", "noext", ".hidden", "trailing."):
        got = slide.shapes.add_movie(paths[name], 0, 0, 1, 1, mime_type="video/mp4")
        part = slide.part.related_part(rels_of(slide.part)[-3][0])
        m.record(f"path {name}", [got.name, str(part.partname), part.content_type])
    dup = slide.shapes.add_movie(
        paths["clip.final.MOV"], 0, 0, 1, 1, mime_type="video/x-ms-wmv"
    )
    m.record("same path again", [dup.name, media_names(prs)])
    m.record("final rels", rels_of(slide.part))
    # the empty mime type and trailing-dot partnames make a package LibreOffice rejects from
    # python-pptx too, so it is not a validity input
    path = os.path.join(scratch_files()["dir"], "video-dedupe-odd.pptx")
    prs.save(path)
    plain, plain_slide = blank_slide(m)
    for mime in ("video/mp4", "video/x-ms-wmv"):
        plain_slide.shapes.add_movie(io.BytesIO(b"SAME"), 0, 0, 1, 1, mime_type=mime)
    plain.save(os.path.join(out, "video-dedupe.pptx"))
    reopened = m.root.Presentation(path)
    m.record(
        "reopened parts",
        [
            [type(p).__name__, str(p.partname), p.content_type]
            for p in reopened.part.package._media_parts
        ],
    )
    again = reopened.slides[0].shapes.add_movie(
        io.BytesIO(b"OTHER"), 0, 0, 1, 1, mime_type="video/mpeg"
    )
    m.record("reopened dedupe", [again.name, media_names(reopened)])


@scenario
def scn_add_movie_failure_states(m, out):
    util = m.imp("util")
    prs, slide = blank_slide(m)
    first = slide.shapes.add_movie(
        io.BytesIO(b"FIRST"), 0, 0, 1, 1, mime_type="video/mp4"
    )
    state = lambda: [len(slide.shapes), rels_of(slide.part), media_names(prs)]
    m.record("after the first", state())
    paths = scratch_files(**{"movie.mp4": b"M"})
    m.attempt(
        "bad poster",
        slide.shapes.add_movie,
        io.BytesIO(b"ZZZ"),
        0,
        0,
        1,
        1,
        io.BytesIO(b"notimage"),
    )
    m.record("after bad poster", state())
    m.attempt(
        "size is a string", slide.shapes.add_movie, io.BytesIO(b"Q1"), "a", 0, 1, 1
    )
    m.record("after size str", state())
    m.attempt(
        "size is a float", slide.shapes.add_movie, io.BytesIO(b"Q2"), 1.5, 0, 1, 1
    )
    m.record("after size float", state())
    m.attempt("size is none", slide.shapes.add_movie, io.BytesIO(b"Q3"), None, 0, 1, 1)
    m.record("after size none", state())
    m.attempt(
        "missing path", slide.shapes.add_movie, "/nonexistent/nope.mp4", 0, 0, 1, 1
    )
    m.record("after missing path", state())
    m.attempt("directory", slide.shapes.add_movie, "/", 0, 0, 1, 1)
    m.attempt(
        "pathlib object",
        slide.shapes.add_movie,
        pathlib.Path(paths["movie.mp4"]),
        0,
        0,
        1,
        1,
    )
    m.attempt("string stream", slide.shapes.add_movie, io.StringIO("x"), 0, 0, 1, 1)
    m.attempt("bytes", slide.shapes.add_movie, b"bytes", 0, 0, 1, 1)
    m.attempt("none", slide.shapes.add_movie, None, 0, 0, 1, 1)
    m.attempt("too few arguments", slide.shapes.add_movie, io.BytesIO(b"x"), 0, 0, 1)
    m.attempt(
        "too many arguments",
        slide.shapes.add_movie,
        io.BytesIO(b"x"),
        0,
        0,
        1,
        1,
        None,
        "video/mp4",
        1,
    )
    m.attempt(
        "unknown keyword",
        slide.shapes.add_movie,
        io.BytesIO(b"x"),
        0,
        0,
        1,
        1,
        poster="p",
    )
    m.attempt("duplicate", slide.shapes.add_movie, io.BytesIO(b"x"), 0, 0, 1, 1, left=3)
    m.record("after the argument errors", state())
    m.attempt(
        "poster that is a path to nothing",
        slide.shapes.add_movie,
        io.BytesIO(b"P1"),
        0,
        0,
        1,
        1,
        "/nonexistent/poster.png",
    )
    m.record("after missing poster", state())
    m.attempt(
        "poster that is a stream of text",
        slide.shapes.add_movie,
        io.BytesIO(b"P2"),
        0,
        0,
        1,
        1,
        io.StringIO("x"),
    )
    m.record("after text poster", state())
    m.attempt(
        "mime type of the wrong kind",
        lambda: (
            slide.shapes.add_movie(io.BytesIO(b"M1"), 0, 0, 1, 1, mime_type=[]).name
        ),
    )
    m.record("after unhashable mime", state())

    class Raising(io.BytesIO):
        def read(self, *a):
            raise RuntimeError("no read")

    m.attempt("raising stream", slide.shapes.add_movie, Raising(b"x"), 0, 0, 1, 1)
    m.record("after raising stream", state())
    ok = slide.shapes.add_movie(io.BytesIO(b"LAST"), util.Inches(1), 0, 1, 1)
    m.record("still works", [movie_facts(ok), state()])
    m.record("first is intact", movie_facts(first))
    m.attempt(
        "bad timing slide",
        lambda: slide.shapes._add_video_timing(
            m.imp("oxml").parse_xml(
                '<p:pic xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
            )
        ),
    )
    m.attempt("timing with no argument", slide.shapes._add_video_timing)


@scenario
def scn_add_movie_mime_none_breaks_save(m, out):
    prs, slide = blank_slide(m)
    ok = slide.shapes.add_movie(io.BytesIO(b"OK"), 0, 0, 1, 1, mime_type="video/mp4")
    sink = io.BytesIO()
    prs.save(sink)
    m.record("a saved deck", [ok.name, len(sink.getvalue()) > 1000])
    none = slide.shapes.add_movie(io.BytesIO(b"NONE"), 0, 0, 1, 1, mime_type=None)
    part = slide.part.related_part(rels_of(slide.part)[-2][0])
    m.record(
        "accepted",
        [none.name, rels_of(slide.part)[-3:], part.content_type, str(part.partname)],
    )
    m.attempt("save", prs.save, io.BytesIO())
    m.attempt("save again", prs.save, io.BytesIO())
    m.record("shapes after", [[s.name, s.shape_id] for s in slide.shapes])


@scenario
def scn_add_movie_stream_trace(m, out):
    _prs, slide = blank_slide(m)
    # python-pptx 1.0.2 calls the movie stream's read() without seeking (media.py).
    read_once = [("read", ())]
    stream, log = traced(b"A")
    slide.shapes.add_movie(stream, 0, 0, 1, 1)
    assert log == read_once, log
    m.record("read only", log)
    stream, log = traced(b"B")
    poster, plog = traced(images.png(4, 4))
    slide.shapes.add_movie(stream, 0, 0, 1, 1, poster)
    assert log == read_once, log
    m.record("movie and poster", [log, plog])
    stream, log = traced(b"B")
    slide.shapes.add_movie(stream, 0, 0, 1, 1, poster_frame_image=None)
    assert log == read_once, log
    m.record("same bytes again", log)

    class ReadOnly:
        def __init__(self, data):
            self._data = data
            self.calls = []

        def read(self):
            self.calls.append("read")
            return self._data

    duck = ReadOnly(b"DUCK")
    shape = slide.shapes.add_movie(duck, 0, 0, 1, 1)
    m.record("a duck with read only", [duck.calls, shape.name])
    m.attempt(
        "a duck whose read takes an argument",
        slide.shapes.add_movie,
        io.BufferedReader(io.BytesIO(b"X")),
        0,
        0,
        1,
        1,
    )

    class Counting(ReadOnly):
        def read(self):
            self.calls.append("read")
            slide.shapes.add_movie(io.BytesIO(b"INNER"), 0, 0, 1, 1)
            return self._data

    inner = Counting(b"OUTER")
    shape = slide.shapes.add_movie(inner, 0, 0, 1, 1)
    m.record(
        "a stream that adds a movie while it is read",
        [
            inner.calls,
            shape.shape_id,
            [s.shape_id for s in slide.shapes],
            rels_of(slide.part),
        ],
    )


@scenario
def scn_pptm_vba_preserved(m, out):
    prs = m.root.Presentation(m.fixture("act-props.pptm"))
    slide = prs.slides[0]
    before = [
        str(p.partname)
        for p in prs.part.package.iter_parts()
        if "vba" in str(p.partname)
    ]
    m.record("vba parts before", before)
    media = m.imp("opc.constants").RELATIONSHIP_TYPE
    m.record(
        "media-related parts",
        [
            [
                type(r.target_part).__name__,
                str(r.target_part.partname),
                r.reltype.rsplit("/", 1)[1],
            ]
            for p in prs.part.package.iter_parts()
            for r in p.rels.values()
            if not r.is_external and r.reltype in (media.MEDIA, media.VIDEO)
        ],
    )
    m.attempt(
        "movie in a deck whose media parts are not all MediaPart",
        lambda: (
            slide.shapes.add_movie(
                io.BytesIO(b"MACRO-MOVIE"), 0, 0, 1, 1, mime_type="video/mp4"
            ).name
        ),
    )
    m.record("shapes after", [[s.name, s.shape_id] for s in slide.shapes])
    path = os.path.join(out, "with-movie.pptm")
    prs.save(path)
    with zipfile.ZipFile(path) as z:
        names = sorted(z.namelist())
        m.record("members", [n for n in names if "vba" in n.lower() or "media" in n])
        m.record(
            "vba bytes",
            [hashlib.sha1(z.read(n)).hexdigest() for n in names if "vba" in n.lower()],
        )
        content_types = z.read("[Content_Types].xml").decode()
        m.record(
            "content types",
            sorted(
                re.findall(
                    r'(?:Default Extension|Override PartName)="([^"]+)" ContentType="([^"]*(?:vba|macro|video)[^"]*)"',
                    content_types,
                )
            ),
        )
    reopened = m.root.Presentation(path)
    m.record(
        "reopened vba parts",
        [
            [type(p).__name__, str(p.partname), p.content_type]
            for p in reopened.part.package.iter_parts()
            if "vba" in str(p.partname)
        ],
    )
    m.record(
        "reopened movie",
        [s.name for s in reopened.slides[0].shapes if type(s).__name__ == "Movie"],
    )


# ------------------------------------------------------------- the live walk of a shape tree


def _five(m, count=5):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    for i in range(count):
        slide.shapes.add_textbox(i, 0, 1, 1).name = f"s{i}"
    return prs, slide


def _tree_names(shapes):
    return [s.name for s in shapes]


def _detach(element):
    element.getparent().remove(element)


def _walk_acting(m, label, shapes, at, action):
    seen = []

    def walk():
        for shape in shapes:
            seen.append([type(shape).__name__, shape.name])
            if shape.name == at:
                action(shape)
                gc.collect()

    m.attempt(f"{label} walk", walk)
    m.record(f"{label} yielded", seen)


def _sp(slide, name):
    found = slide.shapes._spTree.xpath(f'.//p:sp[./p:nvSpPr/p:cNvPr/@name="{name}"]')
    return found[0]


@scenario(owner="T17")
def scn_iter_mutation_of_the_walked_tree(m, out):
    def remove_current(slide, other, shape):
        _detach(shape._element)

    def remove_stored_next(slide, other, shape):
        _detach(_sp(slide, "s2"))

    def remove_after_next(slide, other, shape):
        _detach(_sp(slide, "s3"))

    def move_next_to_slide(slide, other, shape):
        other.shapes._spTree.append(_sp(slide, "s2"))

    def move_next_to_group(slide, other, shape):
        group = slide.shapes.add_group_shape()
        group.name = "g"
        group._element.append(_sp(slide, "s2"))

    def append_new(slide, other, shape):
        slide.shapes.add_textbox(0, 0, 1, 1).name = "new"

    def insert_before_first(slide, other, shape):
        new = slide.shapes.add_textbox(0, 0, 1, 1)
        new.name = "early"
        _sp(slide, "s0").addprevious(new._element)

    def insert_before_next(slide, other, shape):
        new = slide.shapes.add_textbox(0, 0, 1, 1)
        new.name = "between"
        _sp(slide, "s2").addprevious(new._element)

    def move_current_to_end(slide, other, shape):
        slide.shapes._spTree.append(shape._element)

    def clear_tree(slide, other, shape):
        for element in slide.shapes._spTree.xpath("./p:sp"):
            _detach(element)

    for action in (
        remove_current,
        remove_stored_next,
        remove_after_next,
        move_next_to_slide,
        move_next_to_group,
        append_new,
        insert_before_first,
        insert_before_next,
        move_current_to_end,
        clear_tree,
    ):
        for at in ("s0", "s1", "s4"):
            if at == "s4" and action not in (remove_current, append_new, clear_tree):
                continue
            prs, slide = _five(m)
            other = prs.slides.add_slide(prs.slide_layouts[6])
            label = f"{action.__name__} at {at}"
            _walk_acting(
                m,
                label,
                slide.shapes,
                at,
                lambda shape, a=action: a(slide, other, shape),
            )
            m.record(f"{label} tree", _tree_names(slide.shapes))
            m.record(f"{label} other", _tree_names(other.shapes))


@scenario(owner="T17")
def scn_iter_next_moved_to_another_presentation(m, out):
    _prs, slide = _five(m)
    _other_prs, other = _five(m, 1)

    def move(shape):
        other.shapes._spTree.append(_sp(slide, "s2"))

    _walk_acting(m, "moved away", slide.shapes, "s1", move)
    m.record("source", _tree_names(slide.shapes))
    m.record("target", _tree_names(other.shapes))
    _prs, slide = _five(m)
    held = []

    def move_and_drop(shape):
        away = m.root.Presentation()
        target = away.slides.add_slide(away.slide_layouts[6])
        target.shapes._spTree.append(_sp(slide, "s2"))

    it = iter(slide.shapes)
    held.append(next(it).name)
    held.append(next(it).name)
    move_and_drop(None)
    gc.collect()
    shape = next(it)
    held.append([shape.name, shape.shape_id, shape.width, shape.part.partname])
    held.append([s.name for s in it])
    m.record("moved to a presentation nothing else holds", held)


@scenario(owner="T17")
def scn_iter_next_is_the_proxy_the_program_made(m, out):
    _prs, slide = _five(m)
    it = iter(slide.shapes)
    first = next(it)
    kept = _sp(slide, "s1")
    second = next(it)
    m.record("same element", [second._element is kept, second.name])
    again = list(slide.shapes)
    twice = list(slide.shapes)
    m.record(
        "fresh proxies over one element",
        [
            again[0] is twice[0],
            again[0] == twice[0],
            again[0]._element is twice[0]._element,
            again[0]._element is first._element,
            again[0]._parent is twice[0]._parent,
            sorted(vars(again[0])),
        ],
    )


@scenario(owner="T17")
def scn_iter_removal_inside_a_group(m, out):
    _prs, slide = _five(m, 1)
    group = slide.shapes.add_group_shape()
    group.name = "g"
    for i in range(4):
        group.shapes.add_textbox(i, 0, 1, 1).name = f"t{i}"

    def drop(shape):
        _detach(_sp(slide, "t2"))

    _walk_acting(m, "in a group", group.shapes, "t1", drop)
    m.record("group", _tree_names(group.shapes))
    _walk_acting(
        m, "group dropped", group.shapes, "t0", lambda s: _detach(group._element)
    )
    m.record("slide", _tree_names(slide.shapes))


@scenario(owner="T17")
def scn_iter_instance_factory_override(m, out):
    _prs, slide = _five(m)
    shapes = slide.shapes
    shapes._shape_factory = lambda element: ["instance", element.tag.split("}")[1]]
    m.record("from the start", list(shapes))
    del shapes._shape_factory
    m.record("deleted", _tree_names(shapes))

    seen = []
    for shape in shapes:
        seen.append(shape if isinstance(shape, str) else shape.name)
        if len(seen) == 2:
            shapes._shape_factory = lambda element: "late"
        if len(seen) == 4:
            del shapes._shape_factory
    m.record("set and deleted mid walk", seen)
    shapes._shape_factory = shapes._shape_factory
    m.record("its own bound method", _tree_names(shapes))
    del shapes._shape_factory
    shapes._shape_factory = None
    m.attempt("None", lambda: list(shapes))
    del shapes._shape_factory


@scenario(owner="T17")
def scn_iter_subclass_factory_override(m, out):
    shapetree = m.imp("shapes.shapetree")
    _prs, slide = _five(m, 2)
    group = slide.shapes.add_group_shape()
    group.shapes.add_textbox(0, 0, 1, 1)

    class Sub(shapetree.SlideShapes):
        def _shape_factory(self, element):
            return "sub"

    class GroupSub(shapetree.GroupShapes):
        def _shape_factory(self, element):
            return "group sub"

    class Plain(shapetree.SlideShapes):
        pass

    class Hooked(shapetree.SlideShapes):
        def __getattribute__(self, name):
            if name == "_shape_factory":
                return lambda element: "hooked"
            return super().__getattribute__(name)

    tree = slide.shapes._spTree
    m.record("subclass", list(Sub(tree, slide)))
    m.record("group subclass", list(GroupSub(group._element, slide.shapes)))
    m.record("plain subclass", [type(s).__name__ for s in Plain(tree, slide)])
    m.record("getattribute", list(Hooked(tree, slide)))

    original = shapetree.SlideShapes.__dict__["_shape_factory"]
    shapetree.SlideShapes._shape_factory = lambda self, element: "patched"
    try:
        m.record("patched class", list(slide.shapes))
        m.record("patched class leaves groups", _tree_names(group.shapes))
    finally:
        shapetree.SlideShapes._shape_factory = original
    m.record("restored", [type(s).__name__ for s in slide.shapes])
    seen = []
    try:
        for shape in slide.shapes:
            seen.append(shape if isinstance(shape, str) else type(shape).__name__)
            shapetree.SlideShapes._shape_factory = lambda self, element: "mid walk"
    finally:
        shapetree.SlideShapes._shape_factory = original
    m.record("patched mid walk", seen)


def _every_kind(m):
    """A slide holding one member of every class the two shape factories answer."""
    util = m.imp("util")
    enum = m.imp("enum.shapes")
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shapes = slide.shapes
    shapes.add_textbox(0, 0, 1, 1).name = "text"
    shapes.add_picture(io.BytesIO(images.png()), 0, 0).name = "picture"
    shapes.add_connector(enum.MSO_CONNECTOR.STRAIGHT, 0, 0, 1, 1).name = "connector"
    shapes.add_table(1, 1, 0, 0, util.Emu(914400), util.Emu(370840)).name = "frame"
    group = shapes.add_group_shape()
    group.name = "group"
    group.shapes.add_textbox(0, 0, 1, 1).name = "inner text"
    group.shapes.add_picture(io.BytesIO(images.png()), 0, 0).name = "inner picture"
    return prs, slide, group


def _typed(shapes):
    return [[type(s).__name__, s.name] for s in shapes]


@scenario(owner="T17")
def scn_iter_patched_init_runs(m, out):
    # BaseShape.__init__ is left out: rusty_pptx's Shape, GroupShape and GraphicFrame do not
    # call it, as python-pptx's do.
    modules = {
        "Shape": m.imp("shapes.autoshape").Shape,
        "GroupShape": m.imp("shapes.group").GroupShape,
        "GraphicFrame": m.imp("shapes.graphfrm").GraphicFrame,
        "Connector": m.imp("shapes.connector").Connector,
        "Picture": m.imp("shapes.picture").Picture,
        "SlidePlaceholder": m.imp("shapes.placeholder").SlidePlaceholder,
    }
    prs, slide, group = _every_kind(m)
    title = prs.slides.add_slide(prs.slide_layouts[1])
    for name, cls in modules.items():
        own = cls.__dict__.get("__init__")
        inherited = cls.__init__
        calls = []

        def patched(self, *args, inherited=inherited, calls=calls):
            calls.append([type(self).__name__, len(args)])
            inherited(self, *args)

        cls.__init__ = patched
        try:
            m.record(f"{name} slide", _typed(slide.shapes))
            m.record(f"{name} group", _typed(group.shapes))
            m.record(f"{name} placeholders", _typed(title.shapes))
        finally:
            if own is None:
                del cls.__init__
            else:
                cls.__init__ = own
        m.record(f"{name} calls", calls)
        m.record(f"{name} restored", _typed(slide.shapes) + _typed(title.shapes))

    own = modules["Shape"].__dict__["__init__"]

    def failing(self, *args):
        raise KeyError("init")

    modules["Shape"].__init__ = failing
    try:
        it = iter(slide.shapes)
        for k in range(3):
            m.attempt(f"failing init next {k}", lambda: type(next(it)).__name__)
    finally:
        modules["Shape"].__init__ = own

    modules["Shape"].__init__ = lambda self, *args: 1
    try:
        it = iter(slide.shapes)
        m.attempt("init returning a value", lambda: type(next(it)).__name__)
    finally:
        modules["Shape"].__init__ = own


@scenario(owner="T17")
def scn_iter_subclass_new_runs(m, out):
    placeholder = m.imp("shapes.placeholder")
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    klass = placeholder.SlidePlaceholder
    calls = []

    def recording(cls, *args, **kwargs):
        calls.append([cls.__name__, len(args), sorted(kwargs)])
        return super(klass, cls).__new__(cls)

    def silent(cls, *args, **kwargs):
        return super(klass, cls).__new__(cls)

    klass.__new__ = staticmethod(recording)
    try:
        m.record("types", _typed(slide.shapes))
    finally:
        # A class that had a __new__ cannot be given back the inherited slot on CPython.
        klass.__new__ = staticmethod(silent)
    m.record("calls", calls)

    class Mine(klass):
        pass

    placeholder.SlidePlaceholder = Mine
    shapetree = m.imp("shapes.shapetree")
    upstream = getattr(shapetree, "SlidePlaceholder", None)
    if upstream is not None:
        shapetree.SlidePlaceholder = Mine
    try:
        m.record("replaced class", _typed(slide.shapes))
    finally:
        placeholder.SlidePlaceholder = klass
        if upstream is not None:
            shapetree.SlidePlaceholder = upstream


@scenario(owner="T17")
def scn_iter_reentrant_next(m, out):
    _prs, slide, _group = _every_kind(m)
    shapes = slide.shapes
    it = iter(shapes)

    def reenter(element):
        m.attempt("from the factory", lambda: next(it))
        m.attempt("close from the factory", it.close)
        return element.tag.split("}")[1]

    shapes._shape_factory = reenter
    try:
        m.record("after the factory", list(it))
    finally:
        del shapes._shape_factory
    autoshape = m.imp("shapes.autoshape").Shape
    own = autoshape.__dict__["__init__"]
    walks = []

    def init(self, *args):
        m.attempt("from Shape.__init__", lambda: next(walks[-1]))
        own(self, *args)

    autoshape.__init__ = init
    try:
        walks.append(iter(shapes))
        m.record("after the init", [type(s).__name__ for s in walks[-1]])
    finally:
        autoshape.__init__ = own
    # A picture's __init__ runs the base class's through super().
    base = m.imp("shapes.base").BaseShape
    base_own = base.__dict__["__init__"]

    def base_init(self, *args):
        if type(self).__name__ == "Picture":
            m.attempt("from BaseShape.__init__", lambda: next(walks[-1]))
        base_own(self, *args)

    base.__init__ = base_init
    try:
        walks.append(iter(shapes))
        m.record("after the base init", [type(s).__name__ for s in walks[-1]])
    finally:
        base.__init__ = base_own
    it = iter(shapes)
    m.record("generator", [it.__name__, it.__qualname__])
    next(it)
    it.close()
    m.attempt("after close", lambda: next(it))


def _bare(m, tag, attributes=""):
    ns = m.imp("oxml.ns")
    prefix = tag.split(":")[0]
    return m.imp("oxml").parse_xml(f"<{tag} {ns.nsdecls(prefix)}{attributes}/>")


@scenario(owner="T17")
def scn_iter_unregistered_element(m, out):
    for where in (0, 1, 2):
        _prs, slide = _five(m, 2)
        shapes = slide.shapes
        shapes._spTree.insert(2 + where, _bare(m, "p:contentPart"))
        it = iter(shapes)
        for k in range(5):
            m.attempt(f"at {where} next {k}", lambda: describe(next(it)))
        it = iter(shapes._iter_member_elms())
        m.record(f"at {where} elements", [e.tag.split("}")[1] for e in it])
    _prs, slide = _five(m, 1)
    group = slide.shapes.add_group_shape()
    group._element.append(_bare(m, "p:contentPart"))
    m.record("in a group", [type(s).__name__ for s in group.shapes])
    _prs, slide = _five(m, 3)
    tree = slide.shapes._spTree
    for index, tag in ((2, "p:extLst"), (4, "p:extLst"), (6, "p:nvPr")):
        tree.insert(index, _bare(m, tag))
    tree.append(_bare(m, "p:extLst"))
    m.record("others skipped", _tree_names(slide.shapes))

    def drop_other(shape):
        _detach(slide.shapes._spTree.xpath("./p:extLst")[1])

    _walk_acting(m, "stored non-member removed", slide.shapes, "s0", drop_other)

    def grow(shape):
        new = slide.shapes.add_textbox(0, 0, 1, 1)
        new.name = "late"
        slide.shapes._spTree.xpath("./p:extLst")[-1].addnext(new._element)

    _walk_acting(m, "after the stored tail", slide.shapes, "s2", grow)


PH_TYPES = (
    None,
    "title",
    "body",
    "ctrTitle",
    "subTitle",
    "dt",
    "sldNum",
    "ftr",
    "hdr",
    "obj",
    "chart",
    "tbl",
    "clipArt",
    "dgm",
    "media",
    "sldImg",
    "pic",
)


def _make_placeholder(m, shape, kind):
    ns = m.imp("oxml.ns")
    attributes = "" if kind is None else f' type="{kind}"'
    nv_pr = shape._element.xpath("./*[1]/p:nvPr")[0]
    nv_pr.insert(0, m.imp("oxml").parse_xml(f"<p:ph {ns.nsdecls('p')}{attributes}/>"))


@scenario(owner="T17")
def scn_iter_each_placeholder_kind(m, out):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    for kind in PH_TYPES:
        shape = slide.shapes.add_textbox(0, 0, 1, 1)
        shape.name = f"sp {kind}"
        _make_placeholder(m, shape, kind)
    _prs2, kinds_slide, _ = _every_kind(m)
    for shape in list(kinds_slide.shapes):
        _make_placeholder(m, shape, "pic")
    m.record("sp", _typed(slide.shapes))
    m.record("other tags", _typed(kinds_slide.shapes))
    for shape in kinds_slide.shapes:
        if type(shape).__name__ == "GroupShape":
            m.record("inside a placeholder group", _typed(shape.shapes))
    group = slide.shapes.add_group_shape()
    for element in slide.shapes._spTree.xpath("./p:sp"):
        group._element.append(element)
    m.record("sp in a group", _typed(group.shapes))
    bad = slide.shapes.add_textbox(0, 0, 1, 1)
    _make_placeholder(m, bad, "bogus")
    slide.shapes.add_textbox(0, 0, 1, 1)
    it = iter(slide.shapes)
    for k in range(4):
        m.attempt(f"invalid type next {k}", lambda: type(next(it)).__name__)


@scenario(owner="T17")
def scn_iter_movie(m, out):
    prs = m.root.Presentation(m.fixture("shp-movie-props.pptx"))
    for i, slide in enumerate(prs.slides):
        m.record(f"slide {i}", _typed(slide.shapes))
        m.record(f"slide {i} state", [sorted(vars(s)) for s in slide.shapes])


@scenario(owner="T17")
def scn_iter_proxy_state(m, out):
    _prs, slide, group = _every_kind(m)
    for shape in [*slide.shapes, *group.shapes]:
        state = vars(shape)
        m.record(
            shape.name,
            [
                type(shape).__name__,
                list(state),
                all(
                    value is shape._element
                    for key, value in state.items()
                    if key != "_parent"
                ),
                type(shape._parent).__name__,
            ],
        )
    m.record("slide shapes state", [s for s in vars(slide.shapes) if "Sp" in s])
    m.record("group shapes state", [s for s in vars(group.shapes) if "Sp" in s])


@scenario(owner="T17")
def scn_iter_groups_nested_three(m, out):
    prs, slide = _five(m, 1)
    tree = slide.shapes
    for depth in range(3):
        group = tree.add_group_shape()
        group.name = f"g{depth}"
        group.shapes.add_textbox(0, 0, 1, 1).name = f"before {depth}"
        tree = group.shapes
    tree.add_picture(io.BytesIO(images.png()), 0, 0).name = "deep"
    seen = []

    def walk(shapes, depth):
        for shape in shapes:
            seen.append([depth, type(shape).__name__, shape.name])
            if type(shape).__name__ == "GroupShape":
                walk(shape.shapes, depth + 1)

    walk(slide.shapes, 0)
    m.record("walk", seen)
    walk_again = list(slide.shapes)[1].shapes
    m.record(
        "group parents",
        [type(s._parent).__name__ for s in walk_again],
    )
    prs.save(f"{out}/nested.pptx")


@contextlib.contextmanager
def _replaced(cls, name, value):
    """`cls.name = value` for the length of the block, then the class as it was."""
    had, own = name in cls.__dict__, cls.__dict__.get(name)
    setattr(cls, name, value)
    try:
        yield
    finally:
        if had:
            setattr(cls, name, own)
        else:
            delattr(cls, name)


class _Split:
    """A class attribute that answers `at_class` when read on the class and `on_instance` of the
    instance when read on one; an `at_class` that is an exception is raised."""

    def __init__(self, at_class, on_instance):
        self.at_class = at_class
        self.on_instance = on_instance

    def __get__(self, instance, owner):
        if instance is None:
            if isinstance(self.at_class, BaseException):
                raise self.at_class
            return self.at_class
        return self.on_instance(instance)


@scenario(owner="T17")
def scn_iter_init_descriptor_runs(m, out):
    classes = {
        "BaseShape": m.imp("shapes.base").BaseShape,
        "Shape": m.imp("shapes.autoshape").Shape,
        "GroupShape": m.imp("shapes.group").GroupShape,
        "GraphicFrame": m.imp("shapes.graphfrm").GraphicFrame,
        "Connector": m.imp("shapes.connector").Connector,
        "Picture": m.imp("shapes.picture").Picture,
        "SlidePlaceholder": m.imp("shapes.placeholder").SlidePlaceholder,
    }
    prs, slide, group = _every_kind(m)
    title = prs.slides.add_slide(prs.slide_layouts[1])
    for name, cls in classes.items():
        if name == "BaseShape":
            # python-pptx reaches it from every class, rusty_pptx from some (see above).
            continue
        original = cls.__init__
        for access, at_class in (
            ("original", original),
            ("raises", KeyError("read on the class")),
        ):
            hits = []

            def on_instance(instance, original=original, hits=hits):
                def initialize(*args):
                    hits.append(type(instance).__name__)
                    original(instance, *args)

                return initialize

            with _replaced(cls, "__init__", _Split(at_class, on_instance)):
                for where, shapes in (
                    ("slide", slide.shapes),
                    ("group", group.shapes),
                    ("placeholders", title.shapes),
                ):
                    m.attempt(f"{name} {access} {where}", lambda s=shapes: _typed(s))
            m.record(f"{name} {access} hits", hits)
        m.record(f"{name} restored", _typed(slide.shapes) + _typed(title.shapes))


@scenario(owner="T17")
def scn_iter_factory_descriptor_runs(m, out):
    shapetree = m.imp("shapes.shapetree")
    _prs, slide, group = _every_kind(m)
    for name, cls, shapes in (
        ("SlideShapes", shapetree.SlideShapes, slide.shapes),
        ("GroupShapes", shapetree.GroupShapes, group.shapes),
        ("_BaseShapes", shapetree._BaseShapes, group.shapes),
    ):
        original = cls._shape_factory
        for access, at_class in (
            ("original", original),
            ("raises", KeyError("read on the class")),
        ):
            descriptor = _Split(
                at_class, lambda instance: lambda element: "custom factory"
            )
            with _replaced(cls, "_shape_factory", descriptor):
                m.attempt(f"{name} {access}", lambda s=shapes: list(iter(s)))
        m.record(f"{name} restored", _typed(shapes))
    descriptor = _Split(
        shapetree.SlideShapes._shape_factory,
        lambda instance: lambda element: "mid walk",
    )
    original = shapetree.SlideShapes.__dict__["_shape_factory"]
    seen = []
    try:
        for shape in slide.shapes:
            seen.append(shape if isinstance(shape, str) else type(shape).__name__)
            shapetree.SlideShapes._shape_factory = descriptor
    finally:
        shapetree.SlideShapes._shape_factory = original
    m.record("replaced mid walk", seen)


@scenario(owner="T17")
def scn_iter_new_descriptor_is_read_as_often(m, out):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    klass = m.imp("shapes.placeholder").SlidePlaceholder
    reads = []

    class Counted:
        def __get__(self, instance, owner):
            reads.append([instance is None, owner.__name__])

            def new(cls, *args):
                return super(klass, cls).__new__(cls)

            return new

    klass.__new__ = Counted()
    try:
        m.record("types", _typed(slide.shapes))
    finally:
        # As in scn_iter_subclass_new_runs: CPython keeps the slot once __new__ was set.
        klass.__new__ = staticmethod(
            lambda cls, *args, **kwargs: super(klass, cls).__new__(cls)
        )
    m.record("reads", reads)
