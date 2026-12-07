"""`pptx.slide`: slides, slide layouts, slide masters and their collections, as reached through
`Presentation`; `pptx.shapes.shapetree` placeholder cloning for `add_slide`."""

import hashlib
import io
import os
import re
import zipfile

from tests.oracle import decks
from tests.oracle.harness import scenario

SLIDES = "sld-slides.pptx"
SLIDE = "sld-slide.pptx"
MASTERS = "prs-slide-masters.pptx"
LAYOUTS = "mst-slide-layouts.pptx"


def slide_facts(slide):
    return [
        type(slide).__name__,
        slide.slide_id,
        str(slide.part.partname),
        slide.name,
        slide.slide_layout.name,
    ]


def attempt_text(m, label, fn):
    """Record the error type and message with the address of any object in it made constant."""
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        text = str(exc)
        m.record(label, [type(exc).__name__, re.sub(r"0x[0-9a-f]+", "0x?", text)])
    else:
        m.record(label, "no error")


def digest(prs):
    """Member names and content hashes of what `prs` would save, for a package the Open XML
    validator cannot take (it fails on the oracle's copy too), kept out of `out/`."""
    stream = io.BytesIO()
    prs.save(stream)
    with zipfile.ZipFile(stream) as z:
        return sorted(
            [i.filename, hashlib.sha256(z.read(i.filename)).hexdigest()]
            for i in z.infolist()
        )


def layout_facts(layout):
    return [type(layout).__name__, layout.name, str(layout.part.partname)]


@scenario
def scn_slides_access(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    slides = prs.slides
    m.record("class", type(slides).__name__)
    m.record("len", len(slides))
    for idx in (0, 1, 2, -1, -3):
        m.record(f"slides[{idx}]", slide_facts(slides[idx]))
    m.record("iteration", [slide_facts(s) for s in slides])
    m.record(
        "iteration twice", [s.slide_id for s in slides] == [s.slide_id for s in slides]
    )
    m.record("bool index", slide_facts(slides[True]))
    m.attempt("slice", lambda: slides[0:2])
    m.attempt("str index", lambda: slides["a"])
    m.attempt("float index", lambda: slides[1.0])
    m.attempt("None index", lambda: slides[None])
    prs.save(f"{out}/slides-access.pptx")


@scenario
def scn_negative_out_of_range_index(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    for label, source in (
        ("slides", prs.slides),
        ("slide_masters", prs.slide_masters),
        ("slide_layouts", prs.slide_master.slide_layouts),
    ):
        count = len(source)
        for idx in (count, count + 1, -count - 1, 10**6, -(10**6), 10**30):
            m.attempt(f"{label}[{idx}]", lambda i=idx, s=source: s[i])
    empty = m.root.Presentation()
    m.attempt("empty slides[0]", lambda: empty.slides[0])
    m.attempt("empty slides[-1]", lambda: empty.slides[-1])


@scenario
def scn_slides_get_default(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    slides = prs.slides
    m.record("get 256", slide_facts(slides.get(256)))
    m.record("get 258", slide_facts(slides.get(258)))
    m.record("get 666", slides.get(666))
    m.record("get 666 default slide", slide_facts(slides.get(666, default=slides[2])))
    m.record("get 666 positional default", slides.get(666, "none"))
    m.record("get float", slide_facts(slides.get(257.0)))
    m.record("get str", slides.get("256"))
    m.record("get None", slides.get(None))
    m.record("get same object", slides.get(256) is slides[0])
    m.attempt("get no args", lambda: slides.get())
    m.attempt("get keyword", lambda: slide_facts(slides.get(slide_id=257)))
    empty = m.root.Presentation()
    m.record("empty get", empty.slides.get(256))


@scenario
def scn_index_foreign_slide_raises(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    other = m.root.Presentation(m.fixture(SLIDES))
    slides = prs.slides
    for idx, slide in enumerate(slides):
        m.record(f"index {idx}", slides.index(slide))
    attempt_text(m, "other presentation", lambda: slides.index(other.slides[0]))
    attempt_text(m, "a layout", lambda: slides.index(prs.slide_layouts[0]))
    m.attempt("a string", lambda: slides.index("not a slide"))
    m.attempt("None", lambda: slides.index(None))
    m.attempt("a tuple", lambda: slides.index((1, 2)))
    m.attempt("no argument", lambda: slides.index())
    layouts = prs.slide_master.slide_layouts
    m.record("layout index", [layouts.index(layout) for layout in layouts])
    m.attempt(
        "layout of another presentation", lambda: layouts.index(other.slide_layouts[0])
    )
    m.attempt("layout string", lambda: layouts.index("x"))
    m.attempt("layout slide", lambda: layouts.index(slides[0]))


@scenario
def scn_add_slide_each_layout_kw(m, out):
    prs = m.root.Presentation()
    layouts = list(prs.slide_layouts)
    for idx, layout in enumerate(layouts):
        slide = prs.slides.add_slide(slide_layout=layout)
        m.record(f"added {idx}", slide_facts(slide))
        m.record(f"layout is the one passed {idx}", slide.slide_layout == layout)
    m.record("count", len(prs.slides))
    slide = prs.slides.add_slide(layouts[1])
    m.record("positional", slide_facts(slide))
    m.record("added slide is slides[-1]", slide is prs.slides[-1])
    m.attempt("no layout", lambda: prs.slides.add_slide())
    m.attempt("string layout", lambda: prs.slides.add_slide("title"))
    m.attempt("None layout", lambda: prs.slides.add_slide(None))
    m.attempt("a slide as layout", lambda: prs.slides.add_slide(prs.slides[0]))
    m.record("count after failures", len(prs.slides))
    m.record("saved package", digest(prs))
    deck = m.root.Presentation(m.fixture(SLIDES))
    for layout in deck.slide_master.slide_layouts:
        deck.slides.add_slide(layout)
    deck.save(f"{out}/add-slide-to-deck.pptx")


@scenario
def scn_slide_rename_on_first_slides_access(m, out):
    src = m.fixture(SLIDES)
    renamed = os.path.join(out, "slide99.pptx")
    decks.with_renamed_slide(src, renamed, "slide1", "slide99")
    try:
        prs = m.root.Presentation(renamed)
        names = lambda: sorted(
            str(p.partname)
            for p in prs.part.package.iter_parts()
            if "/slides/" in str(p.partname)
        )
        m.record("names on open", names())
        prs.save(f"{out}/plain-open-save.pptx")
        m.record("names after save", names())
        slides = prs.slides
        m.record("names after first access", names())
        m.record("first slide", slide_facts(slides[0]))
        m.record("saved after-first-access", digest(prs))
        again = m.root.Presentation(renamed)
        again.slides[0]
        again.save(f"{out}/after-index.pptx")
    finally:
        os.remove(renamed)


@scenario
def scn_save_before_after_first_access(m, out):
    src = m.fixture(SLIDES)
    scrambled = os.path.join(out, "scrambled.pptx")
    decks.with_renamed_slide(src, scrambled, "slide3", "slide7")
    try:
        prs = m.root.Presentation(scrambled)
        prs.save(f"{out}/before.pptx")
        prs.slides  # noqa: B018
        m.record("saved after", digest(prs))
        prs.slides.add_slide(prs.slide_layouts[0])
        m.record("saved after-add", digest(prs))
        names = sorted(
            str(p.partname)
            for p in prs.part.package.iter_parts()
            if "/slides/" in str(p.partname)
        )
        m.record("names", names)
        fresh = m.root.Presentation(scrambled)
        m.record("slide_masters first", len(fresh.slide_masters))
        fresh.save(f"{out}/masters-only.pptx")
        fresh.slide_layouts  # noqa: B018
        fresh.save(f"{out}/layouts-only.pptx")
    finally:
        os.remove(scrambled)


@scenario
def scn_multiple_masters(m, out):
    prs = m.root.Presentation(m.fixture(MASTERS))
    masters = prs.slide_masters
    m.record("class", type(masters).__name__)
    m.record("len", len(masters))
    m.record(
        "names", [[layout_facts(x) for x in master.slide_layouts] for master in masters]
    )
    m.record("indexed", [type(masters[i]).__name__ for i in range(len(masters))])
    m.record("negative", masters[-1] is masters[len(masters) - 1])
    m.record("first is slide_master", prs.slide_master is masters[0])
    m.record(
        "layouts are the first master's",
        [x.name for x in prs.slide_layouts]
        == [x.name for x in masters[0].slide_layouts],
    )
    m.record(
        "layout masters",
        [
            [x.slide_master is master for x in master.slide_layouts]
            for master in masters
        ],
    )
    m.record(
        "master equality",
        [masters[0] == masters[1], masters[0] == masters[0], masters[1] != masters[0]],
    )
    m.relate("master 0 vs 1", masters[0], masters[1])
    m.relate("master 0 vs 0", masters[0], masters[0])
    m.record("master names", [master.name for master in masters])
    m.attempt("past the end", lambda: masters[2])
    m.attempt("string index", lambda: masters["0"])
    m.record("iteration", [type(x).__name__ for x in masters])
    prs.save(f"{out}/multiple-masters.pptx")


@scenario
def scn_collection_identity(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    m.relate("slides", prs.slides, prs.slides)
    m.relate("slide_masters", prs.slide_masters, prs.slide_masters)
    m.relate("slide_master", prs.slide_master, prs.slide_master)
    m.relate("slide_layouts", prs.slide_layouts, prs.slide_layouts)
    m.relate("slides[0]", prs.slides[0], prs.slides[0])
    m.relate("layouts[0]", prs.slide_layouts[0], prs.slide_layouts[0])
    slide = prs.slides[0]
    m.relate("slide.shapes", slide.shapes, slide.shapes)
    m.relate("slide.placeholders", slide.placeholders, slide.placeholders)
    m.relate("slide.slide_layout", slide.slide_layout, slide.slide_layout)
    layout = prs.slide_layouts[0]
    m.relate("layout.shapes", layout.shapes, layout.shapes)
    m.relate("layout.placeholders", layout.placeholders, layout.placeholders)
    m.relate("layout.slide_master", layout.slide_master, prs.slide_master)
    master = prs.slide_master
    m.relate("master.shapes", master.shapes, master.shapes)
    m.relate("master.placeholders", master.placeholders, master.placeholders)
    m.relate("master.slide_layouts", master.slide_layouts, master.slide_layouts)
    m.relate("slide vs layout", slide, layout)
    other = m.root.Presentation(m.fixture(SLIDES))
    m.relate("same slide in two presentations", prs.slides[0], other.slides[0])
    m.record("element shared", slide._element is prs.slides[0]._element)
    m.record("equal across lookups", prs.slides[1] == prs.slides.get(257))


@scenario
def scn_slide_layouts_collection(m, out):
    prs = m.root.Presentation(m.fixture(LAYOUTS))
    layouts = prs.slide_master.slide_layouts
    m.record("class", type(layouts).__name__)
    m.record("len", len(layouts))
    m.record("items", [layout_facts(x) for x in layouts])
    m.record("iteration", [x.name for x in layouts])
    first, last = layouts[0], layouts[-1]
    m.record("by name", layouts.get_by_name(first.name) is first)
    m.record("by name last", layouts.get_by_name(last.name) is last)
    m.record("missing name", layouts.get_by_name("no such layout"))
    m.record("missing name default", layouts.get_by_name("no such layout", "dflt"))
    m.record("missing name keyword", layouts.get_by_name("none", default=7))
    m.record("None name", layouts.get_by_name(None))
    m.record("indexes", [layouts.index(x) for x in layouts])
    m.attempt("get_by_name no args", lambda: layouts.get_by_name())
    m.attempt("string index", lambda: layouts["0"])
    m.attempt("past the end", lambda: layouts[len(layouts)])
    count = len(layouts)
    layouts.remove(layouts[1])
    m.record("len after remove", [len(layouts), count - 1])
    m.record("names after remove", [x.name for x in layouts])
    m.record(
        "master parts",
        sorted(
            str(p.partname)
            for p in prs.part.package.iter_parts()
            if "slideLayout" in str(p.partname)
        ),
    )
    prs.save(f"{out}/layout-removed.pptx")


@scenario
def scn_remove_layout_in_use(m, out):
    prs = m.root.Presentation(m.fixture(SLIDE))
    layouts = prs.slide_master.slide_layouts
    names = [x.name for x in layouts]
    used = [x.name for x in layouts if x.used_by_slides]
    m.record("names", names)
    m.record("used", used)
    for idx, layout in enumerate(list(layouts)):
        m.attempt(f"remove {idx}", lambda lo=layout: layouts.remove(lo))
        m.record(f"len {idx}", len(layouts))
    m.attempt("remove string", lambda: layouts.remove("x"))
    m.attempt("remove None", lambda: layouts.remove(None))
    m.attempt("remove slide", lambda: layouts.remove(prs.slides[0]))
    prs.save(f"{out}/remove-in-use.pptx")


@scenario
def scn_layout_used_by_slides(m, out):
    prs = m.root.Presentation(m.fixture(SLIDE))
    for layout in prs.slide_layouts:
        used = layout.used_by_slides
        m.record(
            f"used {layout.name}", [type(used).__name__, [s.slide_id for s in used]]
        )
    prs2 = m.root.Presentation(m.fixture(SLIDES))
    layout = prs2.slide_layouts[0]
    m.record("before add", len(layout.used_by_slides))
    prs2.slides.add_slide(layout)
    prs2.slides.add_slide(layout)
    m.record("after add", [s.slide_id for s in layout.used_by_slides])
    m.record("contains", prs2.slides[-1] in layout.used_by_slides)
    prs2.save(f"{out}/used-by.pptx")


@scenario
def scn_layout_cloneable_placeholders(m, out):
    prs = m.root.Presentation()
    for layout in prs.slide_layouts:
        cloneable = list(layout.iter_cloneable_placeholders())
        every = list(layout.placeholders)
        m.record(f"{layout.name} counts", [len(cloneable), len(every)])
        m.record(
            f"{layout.name} classes", sorted({type(p).__name__ for p in cloneable})
        )
    iterator = prs.slide_layouts[0].iter_cloneable_placeholders()
    m.record("is an iterator", iter(iterator) is iterator)


@scenario
def scn_slide_names(m, out):
    prs = m.root.Presentation(m.fixture(SLIDE))
    for idx, slide in enumerate(prs.slides):
        m.record(f"slide {idx} name", slide.name)
    for idx, layout in enumerate(prs.slide_layouts):
        m.record(f"layout {idx} name", layout.name)
    m.record("master name", prs.slide_master.name)
    slide = prs.slides[0]
    for label, value in (
        ("text", "Renamed"),
        ("empty", ""),
        ("None", None),
        ("unicode", "Zażółć gęślą"),
        ("again", "Again"),
    ):
        slide.name = value
        m.record(f"set {label}", slide.name)
    m.attempt("int", lambda: setattr(slide, "name", 5))
    m.attempt("list", lambda: setattr(slide, "name", ["a"]))
    m.attempt("bytes", lambda: setattr(slide, "name", b"a"))
    m.attempt(
        "str subclass", lambda: setattr(slide, "name", type("S", (str,), {})("sub"))
    )
    m.record("after failures", slide.name)
    layout = prs.slide_layouts[0]
    layout.name = "Layout renamed"
    m.record("layout set", layout.name)
    layout.name = None
    m.record("layout cleared", layout.name)
    prs.slide_master.name = "Master renamed"
    m.record("master set", prs.slide_master.name)
    prs.save(f"{out}/renamed.pptx")
    again = m.root.Presentation(f"{out}/renamed.pptx")
    m.record(
        "reopened",
        [again.slides[0].name, again.slide_layouts[0].name, again.slide_master.name],
    )


@scenario
def scn_shape_collections(m, out):
    prs = m.root.Presentation(m.fixture(SLIDE))
    slide, layout, master = prs.slides[0], prs.slide_layouts[0], prs.slide_master
    for label, owner in (("slide", slide), ("layout", layout), ("master", master)):
        m.record(f"{label} shapes", type(owner.shapes).__name__)
        m.record(f"{label} placeholders", type(owner.placeholders).__name__)
        m.record(f"{label} shapes parent", owner.shapes.parent is owner)
        m.record(f"{label} placeholders parent", owner.placeholders.parent is owner)
        m.record(f"{label} shapes part", owner.shapes.part is owner.part)


@scenario
def scn_ph_basename(m, out):
    prs = m.root.Presentation()
    shapes = prs.slides.add_slide(prs.slide_layouts[0]).shapes
    enum = m.imp("enum.shapes").PP_PLACEHOLDER
    for member in enum:
        m.attempt(f"basename {member.name}", shapes.ph_basename, member)
    m.attempt("int", shapes.ph_basename, 1)
    m.attempt("string", shapes.ph_basename, "title")
    m.attempt("None", shapes.ph_basename, None)
    m.attempt("no args", shapes.ph_basename)


@scenario
def scn_collection_construction(m, out):
    sl = m.imp("slide")
    for name in ("Slides", "SlideLayouts", "SlideMasters"):
        cls = getattr(sl, name)
        m.attempt(f"{name}()", cls)
        m.attempt(f"{name}(1)", cls, 1)
        m.attempt(f"{name}(1, 2, 3)", cls, 1, 2, 3)
        m.attempt(f"{name} keyword", cls, 1, bogus=2)
    for name in ("Slide", "SlideLayout", "SlideMaster"):
        cls = getattr(sl, name)
        m.attempt(f"{name}()", cls)
        m.attempt(f"{name}(1)", cls, 1)
    m.record(
        "bases",
        [
            [b.__name__ for b in getattr(sl, n).__mro__]
            for n in (
                "Slide",
                "SlideLayout",
                "SlideMaster",
                "Slides",
                "SlideLayouts",
                "SlideMasters",
            )
        ],
    )


@scenario
def scn_add_slide_foreign_layout(m, out):
    a, b = m.root.Presentation(), m.root.Presentation(m.fixture(LAYOUTS))
    layout = b.slide_master.slide_layouts[0]
    slide = a.slides.add_slide(layout)
    m.record(
        "added", [len(a.slides), slide.slide_layout is layout, str(slide.part.partname)]
    )
    m.record("again", a.slides.add_slide(layout).slide_layout is layout)
    m.record(
        "relationships",
        sorted(
            [r, rel.reltype.rsplit("/", 1)[1]] for r, rel in slide.part.rels.items()
        ),
    )
    layout.name = "Renamed in the other presentation"
    m.record("shared", slide.slide_layout.name)
    m.record("used by", len(layout.used_by_slides))


@scenario
def scn_collection_iterator_closes_after_error(m, out):
    p = m.root.Presentation()
    for _ in range(2):
        p.slides.add_slide(p.slide_layouts[6])
    p.slides._sldIdLst[0].set(
        "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id",
        "rId999",
    )
    iterator = iter(p.slides)
    for step in range(3):
        m.attempt(f"next {step}", next, iterator)
    again = iter(p.slides)
    m.attempt("fresh iterator", next, again)
    m.attempt("then", next, again)
    closed = iter(p.slide_masters)
    m.record("first master", type(next(closed)).__name__)
    closed.close()
    m.attempt("after close", next, closed)
    never = iter(p.slide_layouts)
    m.record("layouts", [type(x).__name__ for x in never])
    m.attempt("exhausted", next, never)


@scenario
def scn_slides_iterator_protocol_errors(m, out):
    import warnings

    p = m.root.Presentation()
    p.slides.add_slide(p.slide_layouts[0])

    def fresh(started=False):
        it = iter(p.slides)
        if started:
            next(it)
        return it

    def throw(it, *args):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            return it.throw(*args)

    closed = fresh()
    closed.close()
    m.attempt("send after close", closed.send, 1)
    m.attempt("next after close", next, closed)
    m.attempt("send None after close", closed.send, None)
    m.attempt("bad traceback", throw, fresh(True), ValueError, None, 123)
    still = fresh(True)
    m.attempt("bad traceback keeps it usable", throw, still, ValueError, None, "tb")
    m.attempt("usable after the bad traceback", next, still)
    m.attempt("instance and value", throw, fresh(True), ValueError("a"), "b")
    m.attempt("instance and value, unstarted", throw, fresh(), ValueError("a"), "b")
    for label, typ, val in (
        ("tuple value", ValueError, ("a", "b")),
        ("plain value", OSError, 5),
        ("subclass instance as value", Exception, KeyError("sub")),
        ("unrelated instance as value", KeyError, ValueError("v")),
    ):
        try:
            throw(fresh(True), typ, val)
        except BaseException as error:  # noqa: BLE001
            m.record(label, [type(error).__name__, repr(error.args)])
    m.attempt("not an exception", throw, fresh(True), 3)
    m.attempt("not an exception class", throw, fresh(True), int)
    m.attempt("StopIteration thrown mid-way", throw, fresh(True), StopIteration("x"))
    m.attempt("StopIteration thrown first", throw, fresh(), StopIteration("x"))
    spent = fresh()
    list(spent)
    m.attempt("StopIteration thrown after the end", throw, spent, StopIteration("x"))
    try:
        throw(fresh(True), StopIteration("x"))
    except RuntimeError as error:
        cause = error.__cause__
        m.record("cause", [type(cause).__name__, repr(cause.args)])


@scenario
def scn_placeholder_iteration_reads_what_upstream_reads(m, out):
    p = m.root.Presentation()
    layout = p.slide_layouts[0]
    layout._element.xpath(".//p:ph")[0].set("idx", "bad")
    m.record("filter ignores idx", len(list(layout.iter_cloneable_placeholders())))
    q = m.root.Presentation()
    layout = q.slide_layouts[0]
    layout._element.xpath(".//p:ph")[1].set("type", "bad")
    m.attempt("add_slide", q.slides.add_slide, layout)
    m.record(
        "shapes left behind",
        [
            len(rel.target_part._element.xpath("//p:sp"))
            for rel in q.part.rels.values()
            if str(rel.target_part.partname).startswith("/ppt/slides/")
        ],
    )
    m.attempt("iterate again", lambda: list(layout.iter_cloneable_placeholders()))


@scenario
def scn_placeholder_ids_beyond_machine_integers(m, out):
    p = m.root.Presentation()
    slide = p.slides.add_slide(p.slide_layouts[6])
    cloneable = list(p.slide_layouts[0].iter_cloneable_placeholders())
    for text in (str(2**63), str(2**127 - 1), str(2**200)):
        slide._element.xpath(".//p:cNvPr")[0].set("id", text)
        slide.shapes.clone_placeholder(cloneable[0])
        m.record(f"after {text[:12]}", str(slide._element.xpath(".//p:cNvPr/@id")[-1]))


@scenario
def scn_foreign_layout_graph_and_save(m, out):
    uri = m.imp("opc.packuri").PackURI
    for label, distinct in (("colliding", False), ("distinct", True)):
        a, b = m.root.Presentation(), m.root.Presentation()
        if distinct:
            for part in b.part.package.iter_parts():
                part.partname = uri("/foreign" + str(part.partname))
        layout = b.slide_layouts[6]
        slide = a.slides.add_slide(layout)
        m.record(f"{label} identity", slide.slide_layout is layout)
        m.record(
            f"{label} in graph",
            any(p is layout.part for p in a.part.package.iter_parts()),
        )
        m.record(f"{label} parts", len(list(a.part.package.iter_parts())))
        m.record(f"{label} rels", str(slide.part.rels.xml.decode()))
        m.record(f"{label} saved", digest(a))
        layout.name = "changed in the other presentation"
        m.record(f"{label} saved again", digest(a))


@scenario
def scn_external_targets_that_look_like_markers(m, out):
    rt = m.imp("opc.constants").RELATIONSHIP_TYPE
    p = m.root.Presentation()
    for url in (
        "rusty-pptx:foreign-part/docs",
        "rusty-pptx:foreign-part/",
        "https://example.test/a",
    ):
        rid = p.part.relate_to(url, rt.HYPERLINK, is_external=True)
        m.record(f"{url} rId", rid)
        m.record(f"{url} target_ref", p.part.rels[rid].target_ref)
    m.record("rels xml", str(p.part.rels.xml.decode()))
    p.save(f"{out}/marker-looking-urls.pptx")


@scenario
def scn_non_part_relationship_targets(m, out):
    rt = m.imp("opc.constants").RELATIONSHIP_TYPE
    for label, target in (("None", None), ("int", 7), ("object", object())):
        p = m.root.Presentation()
        m.attempt(f"{label} relate", p.part.relate_to, target, rt.SLIDE_LAYOUT)
        m.attempt(f"{label} relate again", p.part.relate_to, target, rt.SLIDE_LAYOUT)
        rel = p.part.rels["rId7"]
        m.attempt(f"{label} target_part", lambda r=rel: r.target_part)
        m.attempt(f"{label} iter_parts", lambda p=p: list(p.part.package.iter_parts()))
        m.attempt(f"{label} rels xml", lambda p=p: p.part.rels.xml)
        m.attempt(f"{label} save", p.save, io.BytesIO())
        m.record(f"{label} count", len(p.part.rels))


@scenario
def scn_background_slide_and_master(m, out):
    from tests.oracle.dml_kit import fresh, xml

    prs = m.root.Presentation(m.fixture("sld-background.pptx"))
    master = prs.slide_masters[0]
    hosts = [
        ("slide 0", prs.slides[0]),
        ("slide 1", prs.slides[1]),
        ("master", master),
        ("layout", master.slide_layouts[0]),
    ]
    Background = m.imp("slide")._Background
    m.record(
        "class", [Background.__name__, [c.__name__ for c in Background.__mro__][:2]]
    )
    m.record("signature", list(__import__("inspect").signature(Background).parameters))
    for label, host in hosts:
        background = host.background
        m.record(
            f"{label} background",
            [
                type(background).__name__,
                host.background is background,
                background == host.background,
                background._cSld is background.element,
                [xml(b) for b in host.element.xpath("p:cSld/p:bg")],
            ],
        )
        m.attempt(f"{label} follow", lambda h=host: h.follow_master_background)
        m.attempt(f"{label} hash", lambda b=background: isinstance(hash(b), int))
        before = xml(host.element)
        fill = background.fill
        m.record(
            f"{label} fill",
            [
                type(fill).__name__,
                background.fill is fill,
                fill.type,
                before != xml(host.element),
            ],
        )
        m.record(f"{label} xml after fill", xml(host.element))
        m.attempt(f"{label} follow after", lambda h=host: h.follow_master_background)
    for label, host in hosts:
        for action in ("solid", "gradient", "patterned", "background"):
            deck = m.root.Presentation(m.fixture("sld-background.pptx"))
            target = {
                "slide 0": lambda d: d.slides[0],
                "slide 1": lambda d: d.slides[1],
                "master": lambda d: d.slide_masters[0],
                "layout": lambda d: d.slide_masters[0].slide_layouts[0],
            }[label](deck)
            fill = target.background.fill
            getattr(fill, action)()
            m.record(f"{label} {action}", [fill.type, xml(target.element)])
            if action == "solid":
                fill.fore_color.rgb = m.imp("dml.color").RGBColor(1, 2, 3)
                fill.fore_color.brightness = 0.25
                m.record(f"{label} solid colour", xml(target.element))
            deck.save(f"{out}/background-{label}-{action}.pptx".replace(" ", "-"))
    prs2, slide, _shape = fresh(m)
    m.record("new slide follows", slide.follow_master_background)
    m.record("new slide bg", xml(slide.element))
    slide.background.fill.solid()
    m.record("after solid", [slide.follow_master_background, xml(slide.element)])
    m.attempt("set follow", setattr, slide, "follow_master_background", True)
    m.attempt("del follow", delattr, slide, "follow_master_background")
    m.record(
        "master of new",
        [prs2.slide_master.background.fill.type, xml(prs2.slide_master.element)],
    )
    m.record("layout of new", [slide.slide_layout.background.fill.type])
    prs2.save(f"{out}/background-new.pptx")

    class Holder:
        def __init__(self, bg_pr):
            self.bg_pr = bg_pr
            self.calls = 0

        def get_or_add_bgPr(self):
            self.calls += 1
            return self.bg_pr

    holder = Holder(None)
    stand_in = Background(holder)
    m.attempt("stand-in fill", lambda: stand_in.fill)
    m.record("stand-in calls", holder.calls)
    m.attempt("no args", Background)
    m.attempt("two args", Background, 1, 2)
    m.attempt("keyword", lambda: type(Background(cSld=holder)).__name__)
    m.attempt("bad keyword", Background, csld=holder)
    m.record("members", "_cSld" in vars(stand_in))
