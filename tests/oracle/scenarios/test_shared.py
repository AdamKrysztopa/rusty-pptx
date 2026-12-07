"""`pptx.shared`: `ElementProxy`, `ParentedElementProxy` and `PartElementProxy`."""

# (the lambdas handed to `m.attempt` run inside the loop that makes them)

import gc
import weakref

from tests.oracle.harness import scenario


@scenario
def scn_element_proxies(m, out):
    shared = m.imp("shared")
    prs = m.root.Presentation(m.fixture("shp-shapes.pptx"))
    slide = prs.slides[0]
    a = slide.shapes[0].element
    b = slide.shapes[1].element
    for name in ("ElementProxy", "ParentedElementProxy", "PartElementProxy"):
        cls = getattr(shared, name)
        m.record(f"{name} mro", [c.__name__ for c in cls.__mro__])
        m.attempt(f"{name}()", cls)
        m.attempt(f"{name}(1,2,3)", cls, 1, 2, 3)
        m.attempt(f"{name} bad kw", lambda c=cls: c(elem=a))
    proxy = shared.ElementProxy(a)
    m.record(
        "element proxy",
        [
            proxy.element is a,
            proxy._element is a,
            proxy == shared.ElementProxy(a),
            proxy != shared.ElementProxy(a),
            proxy == shared.ElementProxy(b),
            proxy != shared.ElementProxy(b),
        ],
    )
    m.record(
        "not a proxy",
        [proxy == a, proxy != a, proxy == None, proxy != None, proxy == 1],
    )
    m.attempt("hash", hash, proxy)
    m.attempt("set", lambda: {proxy})
    m.attempt("repr", lambda: repr(proxy).split(" at ")[0])
    m.attempt("kw", lambda: shared.ElementProxy(element=a).element is a)
    m.attempt("set element", setattr, proxy, "element", 1)
    m.attempt("del element", delattr, proxy, "element")
    proxy._element = b
    m.record("reassigned", [proxy.element is b])
    parented = shared.ParentedElementProxy(a, slide.shapes)
    m.record(
        "parented",
        [
            parented.parent is slide.shapes,
            parented.part is slide.part,
            parented._parent is slide.shapes,
            parented.element is a,
            parented == proxy,
            proxy == parented,
        ],
    )
    m.attempt("set parent", setattr, parented, "parent", 1)
    m.attempt("set part", setattr, parented, "part", 1)
    m.attempt(
        "parented kw",
        lambda: (
            shared.ParentedElementProxy(element=a, parent=slide.shapes).parent
            is slide.shapes
        ),
    )
    m.attempt("parented missing", shared.ParentedElementProxy, a)
    m.attempt(
        "parented bad parent part", lambda: shared.ParentedElementProxy(a, None).part
    )
    m.attempt(
        "parented parent without part",
        lambda: shared.ParentedElementProxy(a, object()).part,
    )
    part = shared.PartElementProxy(a, slide.part)
    m.record(
        "part proxy",
        [
            part.part is slide.part,
            part._part is slide.part,
            part.element is a,
            part == proxy,
        ],
    )
    m.attempt("part set", setattr, part, "part", 1)
    m.attempt(
        "part kw",
        lambda: shared.PartElementProxy(element=a, part=slide.part).part is slide.part,
    )
    m.attempt("part missing", shared.PartElementProxy, a)

    class Mine(shared.ParentedElementProxy):
        def __init__(self, element, parent):
            super().__init__(element, parent)
            self.extra = 3

    mine = Mine(a, slide.shapes)
    m.record(
        "subclass",
        [
            mine.extra,
            mine.parent is slide.shapes,
            mine == shared.ElementProxy(a),
            type(mine).__mro__[1].__name__,
        ],
    )
    m.record(
        "shape parent",
        [
            slide.shapes.parent is slide,
            slide.shapes.part is slide.part,
            slide.shapes.element is slide.shapes._element,
        ],
    )
    m.record(
        "layout parent", [prs.slide_layouts[0].shapes.parent is prs.slide_layouts[0]]
    )


@scenario
def scn_held_proxies_outlive_removal(m, out):
    """Proxies of removed shapes, text and a dropped slide, read and edited after enough other
    removals for rusty_pptx to have freed what nothing holds (T33a-F5)."""
    prs = m.root.Presentation()
    layout = prs.slide_layouts[6]
    slide = prs.slides.add_slide(layout)

    def churn(shapes, times):
        for number in range(times):
            box = shapes.add_textbox(0, 0, 10, 10)
            box.text_frame.text = f"passing {number}"
            box.element.getparent().remove(box.element)

    box = slide.shapes.add_textbox(1, 2, 3, 4)
    box.text_frame.text = "first\nsecond"
    frame = box.text_frame
    paragraph = frame.paragraphs[1]
    run = paragraph.runs[0]
    font = run.font
    walk = box.element.iter()
    next(walk)
    texts = box.element.itertext()
    next(texts)
    box.element.getparent().remove(box.element)

    other = slide.shapes.add_textbox(5, 6, 7, 8)
    other.text_frame.text = "leaf only"
    leaf = other.element.xpath(".//a:t")[0]
    other.element.getparent().remove(other.element)
    del other

    replaced = slide.shapes.add_textbox(0, 0, 9, 9).text_frame
    replaced.text = "before"
    old_run = replaced.paragraphs[0].runs[0]
    replaced.text = "after"

    gone = prs.slides.add_slide(layout)
    gone_box = gone.shapes.add_textbox(0, 0, 2, 2)
    gone_box.text_frame.text = "on the dropped slide"
    entry = prs.element.xpath("p:sldIdLst/p:sldId")[-1]
    rid = entry.rId
    entry.getparent().remove(entry)
    prs.part.drop_rel(rid)

    churn(slide.shapes, 1500)

    m.record("shape", [box.name, box.left, box.top, box.width, box.height])
    m.record("frame", [frame.text, paragraph.text, run.text, font.bold])
    m.record("walk", [element.tag for element in walk])
    m.record("texts", list(texts))
    m.record("xml", str(box.element.xml))
    chain = [leaf]
    while chain[-1].getparent() is not None:
        chain.append(chain[-1].getparent())
    m.record("leaf chain", [element.tag for element in chain])
    m.record("leaf tree", str(chain[-1].xml))
    m.record(
        "old run",
        [old_run.text, old_run._r.getparent() is None, str(old_run._r.xml)],
    )
    run.text = "edited while removed"
    font.bold = True
    box.left = 99
    m.record("edited", [frame.text, run.font.bold, box.left, str(box.element.xml)])
    gone_box.text_frame.text = "edited on the dropped slide"
    churn(gone.shapes, 800)
    m.record(
        "dropped slide",
        [
            str(gone.part.partname),
            [shape.name for shape in gone.shapes],
            gone_box.text_frame.text,
            len(prs.slides),
        ],
    )
    m.record("dropped xml", str(gone.element.xml))

    slide.shapes._spTree.append(box.element)
    churn(slide.shapes, 600)
    m.record("back", [shape.name for shape in slide.shapes] + [box.text_frame.text])
    prs.save(f"{out}/held.pptx")
    reopened = m.root.Presentation(f"{out}/held.pptx")
    m.record(
        "reopened",
        [shape.text_frame.text for shape in reopened.slides[0].shapes],
    )


@scenario
def scn_deleted_slides_are_released(m, out):
    """Created slides deleted, reattached, replaced under the same part name, and deleted while a
    save reads them: what stays alive and what the saved packages hold (T33a-F5)."""
    prs = m.root.Presentation()
    layout = prs.slide_layouts[6]
    rt = m.imp("opc.constants").RELATIONSHIP_TYPE

    def add(text):
        slide = prs.slides.add_slide(layout)
        slide.shapes.add_textbox(0, 0, 10, 10).text_frame.text = text
        return slide

    def unlist(index):
        entry = prs.element.xpath("p:sldIdLst/p:sldId")[index]
        rid = entry.rId
        entry.getparent().remove(entry)
        return rid

    def settle():
        gc.collect()
        len(prs.slide_masters)
        gc.collect()

    def alive(refs):
        return [ref() is not None for ref in refs]

    slides = [add(f"slide {number}") for number in range(4)]
    slides[2].part.marker = "reattached"
    refs = [weakref.ref(slide.part) for slide in slides]
    del slides
    settle()
    m.record("all related", alive(refs))
    prs.part.drop_rel(unlist(1))
    popped = prs.part.rels.pop(unlist(1))
    settle()
    m.record("one gone, one popped", alive(refs))
    rid = prs.part.relate_to(popped.target_part, rt.SLIDE)
    prs.slides._sldIdLst.add_sldId(rid)
    del popped
    settle()
    back = prs.slides[-1]
    m.record("back", [rid, back.part.marker, str(back.part.partname)])
    back.shapes[0].text_frame.text = "edited after reattaching"
    del back
    prs.save(f"{out}/reattached.pptx")
    while len(prs.slides):
        prs.part.drop_rel(unlist(-1))
    settle()
    m.record("all gone", alive(refs))
    replacement = add("same name as the first")
    m.record("replacement", str(replacement.part.partname))
    del replacement
    prs.save(f"{out}/replaced.pptx")

    seen = []

    class Dropper(m.imp("opc.package").Part):
        @property
        def blob(self):
            prs.part.drop_rel(unlist(-1))
            settle()
            seen.append(alive(victim))
            return b"dropper"

    victim = [weakref.ref(prs.slides[0].part)]
    name = m.imp("opc.packuri").PackURI("/aaa/dropper.bin")
    dropper = Dropper(name, "application/x-dropper", prs.part.package, b"")
    prs.part.package.relate_to(dropper, "http://example.test/dropper")
    prs.save(f"{out}/during.pptx")
    settle()
    m.record("during the save", [seen, alive(victim)])
    for deck in ("reattached", "replaced", "during"):
        reopened = m.root.Presentation(f"{out}/{deck}.pptx")
        texts = [slide.shapes[0].text_frame.text for slide in reopened.slides]
        m.record(deck, texts)
        m.record(
            f"{deck} parts",
            sorted(str(p.partname) for p in reopened.part.package.iter_parts()),
        )
