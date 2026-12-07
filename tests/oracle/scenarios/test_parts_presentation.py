"""`pptx.parts.presentation.PresentationPart`: adding, finding and renaming slide parts."""

import os
import re

from tests.oracle import decks
from tests.oracle.harness import scenario

SLIDES = "sld-slides.pptx"
MINIMAL = "minimal.pptx"


def facts(slide):
    return [type(slide).__name__, slide.slide_id, str(slide.part.partname)]


def unplaced(slide):
    """A slide whose part is not in sldIdLst yet has no slide_id."""
    return [type(slide).__name__, str(slide.part.partname)]


def rids(part, kind):
    return sorted(
        rid for rid, rel in part.rels.items() if rel.reltype.endswith("/" + kind)
    )


@scenario
def scn_presentation_part_add_slide(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    part = prs.part
    layout = prs.slide_layouts[0]
    m.record("next partname", str(part._next_slide_partname))
    m.record("next partname type", type(part._next_slide_partname).__name__)
    added = part.add_slide(layout)
    m.record("result", [type(added).__name__, added[0], unplaced(added[1])])
    m.attempt("slide_id before sldIdLst", lambda: added[1].slide_id)
    m.record("next partname after", str(part._next_slide_partname))
    m.record("slide rels", rids(part, "slide"))
    m.record("slide not in sldIdLst yet", len(prs.slides))
    second = part.add_slide(slide_layout=prs.slide_layouts[0])
    m.record("keyword", [second[0], unplaced(second[1])])
    m.attempt("no layout", lambda: part.add_slide())
    m.attempt("None layout", lambda: part.add_slide(None))
    m.attempt("string layout", lambda: part.add_slide("x"))
    m.attempt("a slide", lambda: part.add_slide(prs.slides[0]))
    m.record("rels after failures", rids(part, "slide"))
    # the added slide parts have no sldId, so the validators would reject a .pptx
    prs.save(f"{out}/add-slide-part.zip")


@scenario
def scn_presentation_part_lookup(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    part = prs.part
    slide_rids = rids(part, "slide")
    m.record("slide rIds", slide_rids)
    for rid in slide_rids:
        m.record(f"related_slide {rid}", facts(part.related_slide(rid)))
    for rid in rids(part, "slideMaster"):
        m.record(
            f"related_slide_master {rid}", type(part.related_slide_master(rid)).__name__
        )
    m.attempt("related_slide missing", lambda: part.related_slide("rId999"))
    m.attempt(
        "related_slide of a master",
        lambda: part.related_slide(rids(part, "slideMaster")[0]),
    )
    m.attempt(
        "related_slide_master of a slide",
        lambda: part.related_slide_master(slide_rids[0]),
    )
    m.attempt("related_slide None", lambda: part.related_slide(None))
    m.attempt("related_slide no args", lambda: part.related_slide())
    for sid in (256, 257, 258, 259, 0, -1, "256", None, 256.0):
        m.record(
            f"get_slide {sid!r}",
            [facts(s) if (s := part.get_slide(sid)) is not None else None],
        )
    m.attempt("get_slide no args", lambda: part.get_slide())
    for slide in prs.slides:
        m.record(f"slide_id {slide.slide_id}", part.slide_id(slide.part))
    m.attempt("slide_id of the presentation part", lambda: part.slide_id(part))
    m.attempt("slide_id of None", lambda: part.slide_id(None))
    m.attempt("slide_id no args", lambda: part.slide_id())
    other = m.root.Presentation(m.fixture(SLIDES))
    m.attempt(
        "slide_id of a foreign slide part", lambda: part.slide_id(other.slides[0].part)
    )


@scenario
def scn_presentation_part_without_slide_list(m, out):
    src = m.fixture(MINIMAL)
    bare = os.path.join(out, "no-sldidlst.pptx")
    decks.with_presentation_xml(
        src,
        bare,
        lambda xml: re.sub(
            r"<p:sldIdLst>.*?</p:sldIdLst>|<p:sldIdLst/>", "", xml, flags=re.DOTALL
        ),
    )
    try:
        prs = m.root.Presentation(bare)
        part = prs.part
        m.attempt("get_slide", lambda: part.get_slide(256))
        m.attempt("slide_id", lambda: part.slide_id(part))
        m.record("next partname", str(part._next_slide_partname))
        m.record("slides", len(prs.slides))
        m.record("next partname after", str(part._next_slide_partname))
        prs.save(f"{out}/no-sldidlst-saved.pptx")
    finally:
        os.remove(bare)


@scenario
def scn_presentation_part_rename(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    part = prs.part
    slide_rids = rids(part, "slide")
    part.rename_slide_parts(list(reversed(slide_rids)))
    m.record("reversed", [str(part.related_part(r).partname) for r in slide_rids])
    part.rename_slide_parts(slide_rids)
    m.record("restored", [str(part.related_part(r).partname) for r in slide_rids])
    part.rename_slide_parts(iter(slide_rids[:2]))
    m.record("two of three", [str(part.related_part(r).partname) for r in slide_rids])
    part.rename_slide_parts([])
    m.attempt("missing rId", lambda: part.rename_slide_parts(["rId999"]))
    m.attempt("not iterable", lambda: part.rename_slide_parts(None))
    m.attempt("a string", lambda: part.rename_slide_parts("rId2"))
    m.attempt("a master", lambda: part.rename_slide_parts(rids(part, "slideMaster")))
    m.record("after failures", [str(part.related_part(r).partname) for r in slide_rids])
    m.record(
        "saved partnames", sorted(p.partname for p in prs.part.package.iter_parts())
    )


@scenario
def scn_presentation_part_save_and_class(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    part = prs.part
    m.record("class", [type(part).__name__, [c.__name__ for c in type(part).__mro__]])
    m.record("presentation lazy", part.presentation is part.presentation)
    m.record("presentation parent", part.presentation.part is part)
    part.save(f"{out}/saved-by-part.pptx")
