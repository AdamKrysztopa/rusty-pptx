"""`pptx.oxml.presentation.CT_SlideIdList`: the id a new slide gets and the entry added for it, seen through `Slides.add_slide`."""

import os

from tests.oracle import decks
from tests.oracle.harness import scenario

SLIDES = "sld-slides.pptx"
MINIMAL = "minimal.pptx"

VALID = (
    ("keeps the ids", (256, 257, 258)),
    ("below the minimum", (42, 43, 44)),
    ("gap before the maximum", (256, 712, 300)),
    ("unordered", (280, 257, 258)),
    ("just below the upper bound", (2147483646, 257, 258)),
    ("upper bound used", (2147483647, 257, 258)),
    ("above the upper bound", (2147483648, 257, 258)),
    ("upper bound and a gap", (256, 2147483647, 257)),
    ("upper bound and consecutive", (256, 257, 2147483647)),
    ("max used among low ids", (245, 2147483647, 256)),
    ("leading gap", (258, 259, 2147483647)),
)


def with_ids(m, out, ids, name):
    path = os.path.join(out, name)
    decks.with_slide_ids(m.fixture(SLIDES), path, ids)
    return path


@scenario
def scn_slide_ids_gaps_and_upper_bound(m, out):
    for label, ids in VALID:
        path = with_ids(m, out, ids, "ids.pptx")
        try:
            prs = m.root.Presentation(path)
            slide = prs.slides.add_slide(prs.slide_layouts[0])
            m.record(
                f"{label} {ids}", [slide.slide_id, [s.slide_id for s in prs.slides]]
            )
        finally:
            os.remove(path)
    prs = m.root.Presentation(m.fixture(SLIDES))
    for idx in range(3):
        slide = prs.slides.add_slide(prs.slide_layouts[idx % len(prs.slide_layouts)])
        m.record(f"consecutive add {idx}", [slide.slide_id, str(slide.part.partname)])
    prs.save(f"{out}/ids-consecutive.pptx")
    empty = m.root.Presentation(m.fixture(MINIMAL))
    first = empty.slides.add_slide(empty.slide_layouts[0])
    m.record("first slide of an empty deck", [first.slide_id, str(first.part.partname)])
    empty.save(f"{out}/ids-first.pptx")


@scenario
def scn_slide_id_failures(m, out):
    for label, ids in (
        ("exhausted", (256, 257, 2147483648)),
        ("not an integer", ("x", 257, 258)),
        ("spaces", (" 7", 257, 258)),
        ("negative", (-5, 257, 258)),
        ("underscore", ("1_0", 257, 258)),
    ):
        path = with_ids(m, out, ids, "ids.pptx")
        try:
            prs = m.root.Presentation(path)
            try:
                slide = prs.slides.add_slide(prs.slide_layouts[0])
            except Exception as exc:  # noqa: BLE001
                m.record(f"{label} raises", [type(exc).__name__, str(exc)])
                m.record(
                    f"{label} state",
                    [
                        len(prs.slides),
                        sorted(
                            str(p.partname)
                            for p in prs.part.package.iter_parts()
                            if "/slides/" in str(p.partname)
                        ),
                    ],
                )
            else:
                m.record(f"{label} added", slide.slide_id)
        finally:
            os.remove(path)


@scenario
def scn_slide_id_list_members(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    lst = prs.slides._sldIdLst
    m.record("next id", lst._next_id)
    added = lst.add_sldId("rId77")
    m.record("added", [added.tag, added.get(R + "id"), added.get("id")])
    m.record("next id after", lst._next_id)
    m.record("children", len(lst))
    m.attempt("no argument", lst.add_sldId)
    m.attempt("two arguments", lst.add_sldId, "a", "b")
    m.attempt("keyword", lambda: lst.add_sldId(rId="rId78").get("id"))
    m.attempt("not text", lst.add_sldId, 7)
    m.attempt("not text and no room", lambda: lst.add_sldId(None))
    m.attempt("assign", setattr, lst, "_next_id", 1)
    m.record("children after failures", len(lst))
    m.record("id attribute type", type(lst._next_id).__name__)


R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
