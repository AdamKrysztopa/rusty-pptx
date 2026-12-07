"""`pptx.oxml.slide`: the hand-written members of `CT_Slide`, `CT_CommonSlideData` and
`CT_TimeNodeList`, `spTree` of the slide-like roots, and the notes element factories."""

from tests.oracle.harness import scenario

SLIDE = "sld-slide.pptx"


def tags(*nodes):
    return [None if n is None else n.tag for n in nodes]


@scenario
def scn_slide_element_members(m, out):
    prs = m.root.Presentation(m.fixture(SLIDE))
    el = prs.slides[0]._element
    m.record("bg", tags(el.bg))
    m.record("spTree", tags(el.spTree))
    m.record(
        "layout and master spTree",
        tags(prs.slide_layouts[0]._element.spTree, prs.slide_master._element.spTree),
    )
    m.record("no timing", tags(el._childTnLst))
    tn = el.get_or_add_childTnLst()
    m.record(
        "timing added", [tn.tag, el._childTnLst is tn, el.get_or_add_childTnLst() is tn]
    )
    m.record("next cTn id", tn._next_cTn_id)
    tn.add_video(5)
    tn.add_video(6.9)
    m.record("next cTn id after", tn._next_cTn_id)
    m.record("slide xml", str(el.xml))
    again = el._add_childTnLst()
    m.record("replaced", [again.tag, again is not tn, again._next_cTn_id])
    m.attempt("timing args", el.get_or_add_childTnLst, 1)
    m.attempt("video no id", tn.add_video)
    m.attempt("video text id", again.add_video, "x")
    m.attempt("video None id", again.add_video, None)
    m.attempt("assign bg", setattr, el, "bg", 1)
    m.record("xml after failures", str(el.xml))


@scenario
def scn_background_properties(m, out):
    prs = m.root.Presentation(m.fixture(SLIDE))
    for idx, slide in enumerate(prs.slides):
        c_sld = slide._element.xpath("./p:cSld")[0]
        before = [None if (bg := slide._element.bg) is None else bg.tag]
        pr = c_sld.get_or_add_bgPr()
        m.record(f"slide {idx}", [before, pr.tag, pr is c_sld.get_or_add_bgPr()])
        m.record(f"slide {idx} cSld", str(c_sld.xml))
        m.record(f"slide {idx} reset", c_sld._change_to_noFill_bg().tag)
    layout = prs.slide_layouts[0]._element.xpath("./p:cSld")[0]
    m.record("layout", [layout.get_or_add_bgPr().tag, str(layout.xml)[:400]])
    m.attempt("args", layout.get_or_add_bgPr, 1)
    prs.save(f"{out}/backgrounds.pptx")


@scenario
def scn_notes_element_factories(m, out):
    slide = m.imp("oxml.slide")
    for cls_name, factory in (
        ("CT_NotesMaster", "new_default"),
        ("CT_NotesSlide", "new"),
    ):
        cls = getattr(slide, cls_name)
        el = getattr(cls, factory)()
        m.record(
            f"{cls_name}.{factory}",
            [
                el.tag,
                [c.tag for c in el],
                str(el.xml),
                el.spTree.tag,
                [c.tag for c in el.spTree],
                el.xpath("./p:cSld")[0].tag,
                getattr(cls, factory)() is not el,
                str(getattr(cls, factory)().xml) == str(el.xml),
            ],
        )
        m.record(
            f"{cls_name} class",
            [
                cls.__module__.split(".", 1)[1],
                cls.__name__,
                type(vars(cls)[factory]).__name__,
            ],
        )
        m.attempt(f"{cls_name}.{factory} args", getattr(cls, factory), 1)
        m.attempt(
            f"{cls_name} from instance", lambda e=el, f=factory: getattr(e, f)().tag
        )
    notes = slide.CT_NotesSlide.new()
    m.record(
        "notes spTree",
        [notes.spTree is notes.spTree, notes.xpath("./p:cSld")[0].get("name")],
    )
    master = slide.CT_NotesMaster.new_default()
    m.record(
        "master spTree",
        [len(master.spTree), master.xpath("./p:cSld")[0].get("name")],
    )
