"""`pptx.shapes.placeholder`: the placeholder class family and its inherited dimensions, placeholder
lookup on slides, layouts and masters, `PicturePlaceholder.insert_picture` and what it leaves behind."""

# ruff: noqa: B023, PLC3002
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

import io

from tests.oracle import images
from tests.oracle.chart_kit import embedded_workbooks
from tests.oracle.harness import scenario

INHERIT_DECK = "ph-inherit-props.pptx"
POPULATED_DECK = "ph-populated-placeholders.pptx"
UNPOPULATED_DECK = "ph-unpopulated-placeholders.pptx"
MASTER_DECK = "mst-placeholders.pptx"
LAYOUT_DECK = "lyt-shapes.pptx"
DECKS = (INHERIT_DECK, POPULATED_DECK, UNPOPULATED_DECK, MASTER_DECK, LAYOUT_DECK)


def geometry(shape):
    return [shape.left, shape.top, shape.width, shape.height]


def describe(shape):
    """What identifies a shape; a graphic frame's shape type is the graphic-frame task's."""
    return [type(shape), shape.name, shape.shape_id]


def placeholder_shapes(prs):
    """(label, shape) for every placeholder reachable from the slides, layouts and master."""
    found = []
    for i, slide in enumerate(prs.slides):
        for shape in slide.shapes:
            if shape.is_placeholder:
                found.append((f"slide {i} {shape.name}", shape))
    for i, layout in enumerate(prs.slide_layouts):
        for shape in layout.placeholders:
            found.append((f"layout {i} {shape.name}", shape))
    for shape in prs.slide_master.placeholders:
        found.append((f"master {shape.name}", shape))
    return found


def blank_with_picture_layout(m):
    prs = m.root.Presentation()
    return prs, prs.slides.add_slide(prs.slide_layouts[8])


@scenario
def scn_placeholder_class_structure(m, out):
    ph = m.imp("shapes.placeholder")
    for name in (
        "_InheritsDimensions",
        "_BaseSlidePlaceholder",
        "BasePlaceholder",
        "LayoutPlaceholder",
        "MasterPlaceholder",
        "NotesSlidePlaceholder",
        "SlidePlaceholder",
        "ChartPlaceholder",
        "PicturePlaceholder",
        "TablePlaceholder",
        "PlaceholderGraphicFrame",
        "PlaceholderPicture",
    ):
        cls = getattr(ph, name)
        m.record(f"{name} mro", [c.__name__ for c in cls.__mro__])
        m.record(f"{name} bases", [b.__name__ for b in cls.__bases__])
        m.record(f"{name} module", cls.__module__.rpartition(".")[2])
        if name not in ("ChartPlaceholder", "TablePlaceholder"):
            m.record(
                f"{name} own members",
                sorted(k for k in vars(cls) if not k.startswith("__")),
            )
    for deck in DECKS:
        prs = m.root.Presentation(m.fixture(deck))
        for label, shape in placeholder_shapes(prs):
            facts = [type(shape), type(shape).__mro__[1:4], shape.is_placeholder]
            if type(shape).__name__ != "PlaceholderGraphicFrame":
                facts.append(shape.shape_type)
            m.record(f"{deck} {label}", facts)


@scenario
def scn_placeholder_format(m, out):
    base = m.imp("shapes.base")
    for deck in DECKS:
        prs = m.root.Presentation(m.fixture(deck))
        for label, shape in placeholder_shapes(prs):
            fmt = shape.placeholder_format
            m.record(
                f"{deck} {label}",
                [
                    type(fmt),
                    fmt.idx,
                    fmt.type,
                    fmt.element is shape._element.ph,
                    fmt.element.tag,
                ],
            )
    prs = m.root.Presentation(m.fixture(POPULATED_DECK))
    ph = prs.slides[0].shapes[0].placeholder_format
    m.attempt("construct", lambda: type(base._PlaceholderFormat(ph.element).idx))
    m.attempt("construct none", lambda: base._PlaceholderFormat(None))
    m.attempt("construct none idx", lambda: base._PlaceholderFormat(None).idx)
    m.attempt("construct arity", base._PlaceholderFormat)
    m.attempt(
        "construct keyword", lambda: base._PlaceholderFormat(element=ph.element).type
    )
    m.attempt("set idx", lambda: setattr(ph, "idx", 3))
    m.attempt("set type", lambda: setattr(ph, "type", None))
    m.attempt("set element", lambda: setattr(ph, "element", None))
    pic = m.root.Presentation(m.fixture("shp-picture.pptx")).slides[0].shapes[0]
    m.attempt("not a placeholder", lambda: pic.placeholder_format)


@scenario
def scn_inherited_geometry(m, out):
    for deck in DECKS:
        prs = m.root.Presentation(m.fixture(deck))
        for label, shape in placeholder_shapes(prs):
            m.attempt(f"{deck} {label}", lambda s=shape: geometry(s))
            m.attempt(
                f"{deck} {label} direct",
                lambda s=shape: [
                    s._element.x,
                    s._element.y,
                    s._element.cx,
                    s._element.cy,
                ],
            )
    prs = m.root.Presentation(m.fixture(INHERIT_DECK))
    for index, slide in enumerate(prs.slides):
        for shape in slide.shapes:
            m.record(
                f"slide {index} {shape.name} base",
                [
                    type(shape._base_placeholder),
                    shape._base_placeholder.name if shape._base_placeholder else None,
                ],
            )
    title = prs.slides[0].shapes[0]
    before = geometry(title)
    for name, value in (("left", 111), ("top", 222), ("width", 333), ("height", 444)):
        m.attempt(f"set {name}", lambda n=name, v=value: setattr(title, n, v))
        m.record(f"  {name} now", getattr(title, name))
    m.record("after sets", [before, geometry(title)])
    for value in ("x", None, 1.5, [1], True, 10**30, -5):
        m.attempt(f"set left {value!r}", lambda v=value: setattr(title, "left", v))
        m.attempt("  left", lambda: [title.left, title._element.x])
    m.attempt("delete left", lambda: delattr(title, "left"))
    layout_ph = prs.slide_layouts[0].placeholders[0]
    m.record(
        "layout ph",
        [
            geometry(layout_ph),
            layout_ph._base_placeholder and layout_ph._base_placeholder.name,
        ],
    )
    m.attempt("layout set", lambda: setattr(layout_ph, "left", 5))
    m.record("layout ph now", geometry(layout_ph))
    master_ph = prs.slide_master.placeholders[0]
    m.record("master ph", [geometry(master_ph), type(master_ph).__mro__[1].__name__])
    m.attempt("master set", lambda: setattr(master_ph, "top", 7))
    m.record("master ph now", geometry(master_ph))
    m.attempt("effective value", lambda: title._effective_value("width"))
    m.attempt("effective value bad name", lambda: title._effective_value("nope"))
    m.attempt("effective value non-str", lambda: title._effective_value(1))
    m.attempt("inherited value", lambda: title._inherited_value("width"))
    m.attempt("inherited value bad", lambda: title._inherited_value("nope"))
    m.attempt("inherited non-str", lambda: title._inherited_value(None))
    m.attempt("layout base", lambda: layout_ph._inherited_value("height"))
    mixin = m.imp("shapes.placeholder")._InheritsDimensions
    fresh = m.root.Presentation()
    fresh_slide = fresh.slides.add_slide(fresh.slide_layouts[1])
    fresh_slide.shapes.add_textbox(1, 2, 3, 4)
    for ph in fresh_slide.placeholders:
        m.record(
            f"default template {ph.name}",
            [
                geometry(ph),
                ph._inherited_value("width"),
                ph._effective_value("top"),
                type(ph._base_placeholder),
            ],
        )
    m.record(
        "textbox beside placeholders",
        [
            len(fresh_slide.placeholders),
            len(fresh_slide.shapes),
            [p.name for p in fresh_slide.placeholders],
        ],
    )
    orphan = fresh_slide.placeholders[0]
    orphan._element.xpath("./p:nvSpPr/p:nvPr/p:ph")[0].set("idx", "99")
    m.record(
        "no base placeholder",
        [orphan._base_placeholder, orphan._inherited_value("width"), geometry(orphan)],
    )
    m.attempt("mixin alone", lambda: type(mixin()).__name__)
    m.attempt("mixin base placeholder", lambda: mixin()._base_placeholder)
    prs.save(f"{out}/inherited-geometry.pptx")
    again = m.root.Presentation(f"{out}/inherited-geometry.pptx")
    m.record("reopened", [geometry(s) for s in again.slides[0].shapes])


@scenario
def scn_placeholder_idx_lookup_keyerror(m, out):
    for deck in (INHERIT_DECK, POPULATED_DECK, UNPOPULATED_DECK):
        prs = m.root.Presentation(m.fixture(deck))
        for i, slide in enumerate(prs.slides):
            phs = slide.placeholders
            m.record(f"{deck} {i} len", len(phs))
            m.record(f"{deck} {i} iter", [describe(p) for p in phs])
            m.record(f"{deck} {i} idx order", [p.placeholder_format.idx for p in phs])
            m.record(
                f"{deck} {i} type",
                [
                    type(phs),
                    iter(phs) is not iter(phs),
                    (lambda it: iter(it) is it)(iter(phs)),
                ],
            )
            for key in (
                0,
                1,
                10,
                11,
                -1,
                99,
                10**20,
                True,
                False,
                10.0,
                0.5,
                "10",
                None,
                (10,),
                [10],
                b"10",
                1j,
            ):
                m.attempt(f"{deck} {i} [{key!r}]"[:80], lambda k=key: describe(phs[k]))
            m.attempt(f"{deck} {i} slice", lambda: phs[0:1])
            m.attempt(f"{deck} {i} getitem arity", phs.__getitem__)
            m.attempt(f"{deck} {i} getitem many", phs.__getitem__, 1, 2)
            m.attempt(
                f"{deck} {i} getitem name", lambda: type(phs).__getitem__.__name__
            )
            m.attempt(f"{deck} {i} contains", lambda: [p in phs for p in phs])
            m.attempt(f"{deck} {i} bool", lambda: bool(phs))
            m.attempt(f"{deck} {i} hash", lambda: isinstance(hash(phs), int))
            m.record(
                f"{deck} {i} parent", [phs.parent is not None, phs.part is slide.part]
            )
    prs = m.root.Presentation(m.fixture(INHERIT_DECK))
    for i, layout in enumerate(prs.slide_layouts):
        lp = layout.placeholders
        m.record(f"layout {i} len", len(lp))
        for key in (0, 10, 11, -1, True, 10.0, "10", None):
            m.attempt(f"layout get {key!r}", lambda k=key: lp.get(k))
            m.attempt(f"layout get default {key!r}", lambda k=key: lp.get(k, "dflt"))
            m.attempt(
                f"layout get named {key!r}", lambda k=key: lp.get(idx=k, default="dflt")
            )
        m.attempt("layout get arity", lp.get)
        m.attempt("layout get many", lp.get, 1, 2, 3)
        m.attempt("layout get bad kw", lp.get, idx=1, other=2)
        m.attempt("layout getitem", lambda: lp[0])
        m.attempt("layout getitem 99", lambda: lp[99])
    ph_type = m.imp("enum.shapes").PP_PLACEHOLDER
    mp = prs.slide_master.placeholders
    for member in (
        ph_type.TITLE,
        ph_type.BODY,
        ph_type.DATE,
        ph_type.CHART,
        1,
        2,
        None,
        "title",
    ):
        m.attempt(
            f"master get {member!r}",
            lambda k=member: describe(mp.get(k)) if mp.get(k) else None,
        )
        m.attempt(
            f"master get default {member!r}",
            lambda k=member: mp.get(k, "dflt") if not mp.get(k) else "found",
        )
        m.attempt(
            f"master get named {member!r}",
            lambda k=member: (
                mp.get(ph_type=k, default="dflt") if not mp.get(k) else "found"
            ),
        )
    m.attempt("master get arity", mp.get)
    m.attempt("master get bad kw", mp.get, ph_type=1, other=2)
    m.record("master order", [(p.ph_type, p.idx, p.orient, p.sz) for p in mp])
    m.attempt(
        "master base placeholder", lambda: [type(p).__mro__[1].__name__ for p in mp]
    )


@scenario
def scn_base_placeholder_properties(m, out):
    for deck in (INHERIT_DECK, MASTER_DECK, LAYOUT_DECK):
        prs = m.root.Presentation(m.fixture(deck))
        for label, shape in placeholder_shapes(prs):
            if hasattr(shape, "idx"):
                m.record(
                    f"{deck} {label}",
                    [type(shape), shape.idx, shape.orient, shape.ph_type, shape.sz],
                )
            else:
                m.record(f"{deck} {label} (no idx)", type(shape))
    prs = m.root.Presentation(m.fixture(MASTER_DECK))
    master_ph = prs.slide_master.placeholders[0]
    for name in ("idx", "orient", "ph_type", "sz"):
        m.attempt(f"set {name}", lambda n=name: setattr(master_ph, n, 1))
    m.attempt(
        "base placeholder construct",
        lambda: (
            type(
                m.imp("shapes.placeholder").BasePlaceholder(
                    master_ph._element, master_ph._parent
                )
            ).__name__
        ),
    )
    m.attempt(
        "base placeholder none",
        lambda: (
            m.imp("shapes.placeholder").BasePlaceholder(None, master_ph._parent).idx
        ),
    )


@scenario
def scn_placeholder_populated_kinds(m, out):
    prs = m.root.Presentation(m.fixture(POPULATED_DECK))
    for i, slide in enumerate(prs.slides):
        shape = slide.shapes[0]
        kinds = [type(shape), shape.is_placeholder]
        if type(shape).__name__ != "PlaceholderGraphicFrame":
            kinds.append(shape.shape_type)
        if type(shape).__name__ == "PlaceholderPicture":
            kinds += [
                geometry(shape),
                shape.crop_left,
                shape.crop_top,
                shape.crop_right,
                shape.crop_bottom,
                shape.auto_shape_type,
            ]
            m.attempt(f"{i} image", lambda s=shape: s.image.size)
        if type(shape).__name__ == "PlaceholderGraphicFrame":
            kinds += [geometry(shape)]
        m.record(f"slide {i}", kinds)
        m.attempt(
            f"slide {i} set is_placeholder",
            lambda s=shape: setattr(s, "is_placeholder", False),
        )
        m.attempt(
            f"slide {i} set shape_type", lambda s=shape: setattr(s, "shape_type", 1)
        )
        if type(shape).__name__ != "PlaceholderGraphicFrame":
            m.record(f"slide {i} shape_type", shape.shape_type)
    pf = prs.slides[2].shapes[0]
    m.record(
        "graphic frame class",
        [type(pf).__mro__[1].__name__, type(pf).__module__.rpartition(".")[2]],
    )


@scenario
def scn_insert_picture_proxy_identity(m, out):
    prs, slide = blank_with_picture_layout(m)
    png = images.png(30, 20, phys=(3780, 3780, 1))
    phs = {p.placeholder_format.idx: p for p in slide.placeholders}
    picture_ph = phs[1]
    alias = picture_ph
    elm = picture_ph._element
    m.record(
        "before",
        [
            type(picture_ph),
            picture_ph.name,
            picture_ph.shape_id,
            geometry(picture_ph),
            picture_ph.is_placeholder,
            picture_ph.shape_type,
        ],
    )
    returned = picture_ph.insert_picture(io.BytesIO(png))
    m.record(
        "returned",
        [
            type(returned),
            returned.name,
            returned.shape_id,
            geometry(returned),
            returned.shape_type,
            returned.is_placeholder,
            returned.auto_shape_type,
        ],
    )
    m.record(
        "returned crops",
        [
            returned.crop_left,
            returned.crop_top,
            returned.crop_right,
            returned.crop_bottom,
        ],
    )
    m.record(
        "returned image", [returned.image.ext, returned.image.size, returned.image.sha1]
    )
    m.record(
        "identities",
        [
            alias is picture_ph,
            returned is picture_ph,
            returned._element is elm,
            picture_ph._element is None,
            picture_ph._parent is returned._parent,
        ],
    )
    for name in (
        "name",
        "shape_id",
        "left",
        "top",
        "width",
        "height",
        "is_placeholder",
        "shape_type",
        "placeholder_format",
        "has_text_frame",
        "rotation",
        "part",
    ):
        m.attempt(f"original .{name}", lambda n=name: getattr(picture_ph, n))
    m.attempt("original set left", lambda: setattr(picture_ph, "left", 1))
    m.attempt(
        "original insert again", lambda: picture_ph.insert_picture(io.BytesIO(png))
    )
    m.attempt("alias name", lambda: alias.name)
    m.attempt("original eq", lambda: [picture_ph == alias, picture_ph == returned])
    m.attempt("original element", lambda: picture_ph._element)
    m.record("shapes after", [(type(s), s.name, s.shape_id) for s in slide.shapes])
    m.record(
        "placeholders after",
        [(type(s), s.name, s.placeholder_format.idx) for s in slide.placeholders],
    )
    m.record(
        "lookup after",
        [
            type(slide.placeholders[1]),
            slide.placeholders[1] is returned,
            slide.placeholders[1] == returned,
        ],
    )
    m.record("xml", str(returned._element.xml))
    m.record(
        "rels",
        sorted(
            (
                r.reltype.rpartition("/")[2],
                str(r.target_part.partname) if not r.is_external else None,
            )
            for r in slide.part.rels.values()
        ),
    )
    prs.save(f"{out}/insert-picture.pptx")
    again = m.root.Presentation(f"{out}/insert-picture.pptx")
    re_slide = again.slides[0]
    m.record(
        "reopened",
        [
            (type(s), s.name, s.shape_id, geometry(s), s.shape_type)
            for s in re_slide.shapes
        ],
    )
    m.record(
        "reopened crops",
        [crops_of(s) for s in re_slide.shapes if hasattr(s, "crop_left")],
    )


def crops_of(pic):
    return [pic.crop_left, pic.crop_top, pic.crop_right, pic.crop_bottom]


@scenario
def scn_insert_picture_crop_to_fit(m, out):
    makers = (
        ("wide", lambda: images.png(40, 10)),
        ("tall", lambda: images.png(10, 40)),
        ("square", lambda: images.png(20, 20)),
        ("exact", lambda: images.png(1920, 1080)),
        ("jpeg", lambda: images.jpeg(33, 17)),
        ("bmp", lambda: images.bmp(5, 9)),
        ("gif", lambda: images.gif(7, 3)),
        ("tiff", lambda: images.tiff(9, 4)),
    )
    for layout_index in (8, 1, 5):
        for label, make in makers:
            prs = m.root.Presentation()
            slide = prs.slides.add_slide(prs.slide_layouts[layout_index])
            pics = [
                p
                for p in slide.placeholders
                if type(p).__name__ == "PicturePlaceholder"
            ]
            m.record(f"layout {layout_index} {label} pictures", len(pics))
            for p in pics:
                m.attempt(
                    f"layout {layout_index} {label}",
                    lambda p=p, make=make: (
                        lambda r: [
                            type(r),
                            geometry(r),
                            crops_of(r),
                            str(r._element.xml),
                        ]
                    )(p.insert_picture(io.BytesIO(make()))),
                )
            prs.save(f"{out}/crop-{layout_index}-{label}.pptx")


@scenario
def scn_insert_picture_failures(m, out):
    prs, slide = blank_with_picture_layout(m)
    picture_ph = slide.placeholders[1]
    m.attempt("no argument", picture_ph.insert_picture)
    m.attempt(
        "keyword",
        lambda: type(picture_ph.insert_picture(image_file=io.BytesIO(b"junk"))),
    )
    m.attempt("bad keyword", picture_ph.insert_picture, image=io.BytesIO(b"x"))
    m.attempt("too many", picture_ph.insert_picture, io.BytesIO(images.png()), 2)
    m.attempt("junk", picture_ph.insert_picture, io.BytesIO(b"not an image"))
    m.attempt("empty", picture_ph.insert_picture, io.BytesIO(b""))
    m.attempt("missing path", picture_ph.insert_picture, "/nonexistent/dir/x.png")
    m.attempt("none", picture_ph.insert_picture, None)
    m.attempt("number", picture_ph.insert_picture, 3)
    m.record(
        "state after failures", [(type(s), s.name, s.shape_id) for s in slide.shapes]
    )
    m.record("rels after failures", len(slide.part.rels))
    m.record(
        "still a picture placeholder",
        [type(picture_ph), picture_ph._element is not None, geometry(picture_ph)],
    )
    m.attempt(
        "new pic helper",
        lambda: str(picture_ph._new_placeholder_pic(io.BytesIO(images.png(4, 2))).xml),
    )
    m.record("after helper", [type(s) for s in slide.shapes])
    m.attempt(
        "get or add image",
        lambda: (lambda r: [r[0], r[1], r[2]])(
            picture_ph._get_or_add_image(io.BytesIO(images.png(4, 2)))
        ),
    )
    m.attempt(
        "replace with",
        lambda: picture_ph._replace_placeholder_with(
            picture_ph._new_placeholder_pic(io.BytesIO(images.png(6, 2)))
        ),
    )
    m.record("after replace", [(type(s), s.name) for s in slide.shapes])
    m.attempt("replace twice", lambda: picture_ph._replace_placeholder_with(None))
    prs.save(f"{out}/insert-picture-failures.pptx")


@scenario
def scn_slide_part_image_methods(m, out):
    prs = m.root.Presentation(m.fixture("shp-picture.pptx"))
    part = prs.slides[0].part
    pic = next(s for s in prs.slides[0].shapes if type(s).__name__ == "Picture")
    r_id = pic._element.blip_rId
    m.record("get_image", [type(part.get_image(r_id)), part.get_image(r_id).sha1])
    m.record("same part", part.get_image(r_id).sha1 == pic.image.sha1)
    for key in ("rId999", "", None, 5, r_id + " "):
        m.attempt(f"get_image {key!r}", part.get_image, key)
    m.attempt("get_image arity", part.get_image)
    m.attempt("get_image keyword", lambda: part.get_image(rId=r_id).sha1)
    m.attempt(
        "get_image non-image rel",
        lambda: part.get_image(
            next(k for k, v in part.rels.items() if v.reltype.endswith("slideLayout"))
        ),
    )
    png = images.png(5, 4)
    before = len(part.rels)
    first = part.get_or_add_image_part(io.BytesIO(png))
    second = part.get_or_add_image_part(io.BytesIO(png))
    m.record(
        "get_or_add",
        [
            type(first),
            first[1],
            first[0].sha1,
            second[1],
            first[0] is second[0],
            len(part.rels) - before,
        ],
    )
    m.record("rel type", part.rels[first[1]].reltype.rpartition("/")[2])
    m.attempt("get_or_add junk", part.get_or_add_image_part, io.BytesIO(b"junk"))
    m.attempt("get_or_add arity", part.get_or_add_image_part)
    m.attempt(
        "get_or_add keyword",
        lambda: part.get_or_add_image_part(image_file=io.BytesIO(png))[1],
    )
    m.record("rels after", len(part.rels) - before)
    layout_part = prs.slide_layouts[0].part
    m.attempt(
        "layout part get_or_add",
        lambda: layout_part.get_or_add_image_part(io.BytesIO(png))[1],
    )
    m.attempt("master part get_image", lambda: prs.slide_master.part.get_image("rId1"))
    prs.save(f"{out}/slide-part-images.pptx")


@scenario
def scn_chart_placeholder_insert_chart(m, out):
    embedded_workbooks(m)
    data = m.imp("chart.data")
    enum = m.imp("enum.chart").XL_CHART_TYPE
    prs = m.root.Presentation(m.fixture("ph-unpopulated-placeholders.pptx"))
    found = []
    for s_idx, slide in enumerate(prs.slides):
        for shape in slide.shapes:
            if shape.is_placeholder:
                found.append((s_idx, shape))
    charts = [(s, p) for s, p in found if type(p).__name__ == "ChartPlaceholder"]
    m.record("placeholders", [[type(p) for _, p in found], len(charts)])

    def new_data():
        cd = data.CategoryChartData()
        cd.categories = ["a", "b"]
        cd.add_series("S", (1, 2))
        return cd

    for s_idx, placeholder in charts:
        label = f"slide {s_idx} {placeholder.name}"
        before = [
            placeholder.shape_id,
            placeholder.name,
            geometry(placeholder),
            placeholder.element.tag,
            type(placeholder).__mro__[1].__name__,
        ]
        m.attempt(label + " no args", placeholder.insert_chart)
        m.attempt(label + " one arg", placeholder.insert_chart, enum.PIE)
        m.attempt(
            label + " bad type", placeholder.insert_chart, enum.THREE_D_AREA, new_data()
        )
        m.record(
            label + " after bad",
            [placeholder.element is not None, len(prs.slides[s_idx].shapes)],
        )
        frame = placeholder.insert_chart(enum.COLUMN_CLUSTERED, new_data())
        m.record(
            label,
            [
                type(frame),
                before,
                [frame.shape_id, frame.name, geometry(frame)],
                frame.has_chart,
                frame.shape_type,
                frame.is_placeholder,
                frame.placeholder_format.type,
                frame.placeholder_format.idx,
                type(frame.chart).__name__,
                str(frame.chart_part.partname),
            ],
        )
        m.record(label + " xml", str(frame.element.xml))
        m.attempt(label + " replaced element", lambda: placeholder.element)
        m.attempt(
            label + " insert again", placeholder.insert_chart, enum.PIE, new_data()
        )
    m.attempt(
        "frame args",
        lambda: charts[0][1].insert_chart(chart_type=enum.PIE, chart_data=new_data()),
    )
    prs.save(f"{out}/insert-chart.pptx")
    again = m.root.Presentation(f"{out}/insert-chart.pptx")
    m.record(
        "reopened",
        [
            [
                (type(s).__name__, s.name)
                for slide in again.slides
                for s in slide.shapes
                if s.is_placeholder
            ],
            sorted(
                str(p.partname)
                for p in again.part.package.iter_parts()
                if "chart" in str(p.partname)
            ),
        ],
    )
