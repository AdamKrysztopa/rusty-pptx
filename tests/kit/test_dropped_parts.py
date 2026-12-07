"""A part of any kind goes when python-pptx lets it go (dropped_cases.py), and in rusty_pptx
its native payload with it (`_package_census`), also when nothing ever asked for the part."""

from __future__ import annotations

import gc
import io
import sys
import weakref

import pytest

from tests.binding_support import native
from tests.kit import dropped_cases as cases
from tests.kit import ownership_cases
from tests.kit.dropped_media import png
from tests.kit.ownership_cases import EXTRA
from tests.kit.test_part_ownership import census, elsewhere

MATRIX = [
    pytest.param(
        kind.name,
        loaded,
        holder,
        id=f"{kind.name}-{'loaded' if loaded else 'made'}-{holder}",
    )
    for kind in cases.KINDS.values()
    for loaded in ([False, True] if kind.loadable else [False])
    for holder in cases.HOLDERS
]


@pytest.mark.parametrize("kind, loaded, holder", MATRIX)
def test_a_dropped_part_lives_and_dies_as_in_python_pptx(kind, loaded, holder):
    expected = cases.observe_drop("pptx", kind, loaded, holder)
    assert not [seen for seen in expected if seen[0] == "died"], expected
    assert cases.observe_drop("rusty_pptx", kind, loaded, holder) == expected


@pytest.mark.parametrize("case", cases.CASES, ids=lambda case: case.__name__)
def test_a_shared_or_returning_part_behaves_as_in_python_pptx(case):
    expected = ownership_cases.observe("pptx", case)
    assert not [seen for seen in expected if seen[0] == "died"], expected
    assert ownership_cases.observe("rusty_pptx", case) == expected


def slide_scene(deck):
    prs = deck.prs
    entry = prs.element.xpath("p:sldIdLst/p:sldId")[1]
    return cases.Scene(prs.part, [entry.rId], entry, [])


def shape_scene(deck, rids_of):
    slide = deck.prs.slides[0]
    element = slide.shapes[-1].element
    return cases.Scene(slide.part, rids_of(element), element, [])


UNTOUCHED = {
    # kind: (the scene made without asking for a dropped part, parts that go, documents)
    "slide": (slide_scene, 1, 1),
    "notes": (slide_scene, 2, 2),
    "chart": (lambda d: shape_scene(d, lambda e: [e.chart_rId]), 2, 1),
    "picture": (lambda d: shape_scene(d, lambda e: [e.blip_rId]), 1, 0),
    "movie": (
        lambda d: shape_scene(
            d,
            lambda e: sorted({str(r) for r in e.xpath(".//@r:link | .//@r:embed")}),
        ),
        2,
        0,
    ),
}


@pytest.mark.parametrize("kind", UNTOUCHED)
def test_a_loaded_part_nobody_asked_for_leaves_no_payload(kind):
    find, parts, documents = UNTOUCHED[kind]
    deck = ownership_cases.Deck("rusty_pptx")
    cases.KINDS[kind].build(deck)
    cases.reload(deck)
    scene = find(deck)
    package = deck.prs.part.package
    before = census(package)
    cases.drop(scene)
    del scene
    deck.settle()
    after = census(package)
    gone = {name: before[name] - after[name] for name in ("parts", "documents")}
    assert gone == {"parts": parts, "documents": documents}, (before, after)


@pytest.mark.parametrize("kind", [k for k in cases.KINDS if k != "foreign"])
def test_making_and_dropping_a_part_over_and_over_leaves_no_payload(kind):
    deck = ownership_cases.Deck("rusty_pptx")
    package = deck.prs.part.package
    slide_kinds = ("slide", "notes", "subclass")

    def round_():
        cases.KINDS[kind].build(deck)
        cases.drop(cases.KINDS[kind].find(deck))
        # The slides the build leaves behind go too, so every round starts alike.
        while len(deck.prs.slides):
            deck.delete()
        deck.settle()
        return census(package)

    round_()
    base = round_()
    for _ in range(20):
        last = round_()
    assert {k: v for k, v in last.items() if k != "slots"} == {
        k: v for k, v in base.items() if k != "slots"
    }, (kind in slide_kinds, base, last)
    assert last["slots"] <= base["slots"] + 40, (base, last)


def _unrelated(deck):
    package = deck.prs.part.package
    film = deck.mod("media").Video.from_blob(cases.VIDEO, "video/mp4")
    package.get_or_add_image_part(io.BytesIO(png(8)))
    package.get_or_add_media_part(film)
    cases._part(deck, "/custom/lone.bin", b"lone")


def _detached(deck):
    slide = deck.add("going")
    deck.delete()
    slide.shapes.add_picture(io.BytesIO(png(9)), 0, 0)


def _foreign_unrelated(deck):
    other = ownership_cases.Deck("rusty_pptx")
    rid = deck.prs.part.relate_to(other.add("theirs").part, EXTRA)
    deck.prs.part.drop_rel(rid)


@pytest.mark.parametrize("make", [_unrelated, _detached, _foreign_unrelated])
def test_parts_nothing_leads_to_leave_no_payload(make):
    deck = ownership_cases.Deck("rusty_pptx")
    package = deck.prs.part.package

    def rounds(count):
        for _ in range(count):
            make(deck)
        gc.collect()
        deck.settle()
        return {k: v for k, v in census(package).items() if k != "slots"}

    base = rounds(2)
    assert rounds(20) == base


def test_a_copy_a_failed_load_never_related_is_released():
    deck = ownership_cases.Deck("rusty_pptx")
    other = ownership_cases.Deck("rusty_pptx")
    keep = deck.add("kept")
    uri = deck.mod("opc.packuri").PackURI
    xml = ownership_cases._relationships_xml(
        deck, [("rId1", "theirs.xml", False), ("rId2", "none.xml", False)]
    )
    package = deck.prs.part.package

    def round_():
        # A part without relationships: refreshing its copy removes none, so nothing but the
        # copy's own admission asks for the release.
        film = other.prs.part.package.get_or_add_image_part(io.BytesIO(png(10)))
        parts = {
            uri("/ppt/slides/theirs.xml"): film,
            uri("/ppt/slides/none.xml"): object(),
        }
        # The first entry made its copy before the second is refused.
        with pytest.raises(TypeError):
            keep.part.rels.load_from_xml("/ppt/slides", xml, parts)
        return census(package)["parts"]

    first = round_()
    assert [round_() for _ in range(10)][-1] == first


def test_dropping_a_foreign_part_leaves_no_payload_in_either_deck():
    deck = ownership_cases.Deck("rusty_pptx")
    other = ownership_cases.Deck("rusty_pptx")
    keep = deck.add("kept")
    mine, theirs = deck.prs.part.package, other.prs.part.package

    def round_():
        part = other.add("theirs").part
        rid = keep.part.relate_to(part, ownership_cases.EXTRA)
        len(deck.saved())
        keep.part.drop_rel(rid)
        del part
        other.delete()
        deck.settle()
        other.settle()
        return census(mine), census(theirs)

    base = round_()
    for _ in range(20):
        last = round_()
    for before, after in zip(base, last):
        assert {k: v for k, v in after.items() if k != "slots"} == {
            k: v for k, v in before.items() if k != "slots"
        }, (base, last)
        assert after["slots"] <= before["slots"] + 40, (base, last)


def test_a_part_the_package_still_reaches_keeps_its_object_and_payload():
    """A drop elsewhere must not touch what stays related."""
    deck = ownership_cases.Deck("rusty_pptx")
    cases.KINDS["picture"].build(deck)
    deck.add("other")
    cases.reload(deck)
    slide = deck.prs.slides[0]
    layout = slide.part.slide_layout.part
    ref = weakref.ref(layout)
    del layout
    package = deck.prs.part.package
    before = census(package)
    deck.delete()
    del slide
    for _ in range(3):
        gc.collect()
        deck.settle()
    assert census(package)["parts"] == before["parts"] - 1
    assert deck.prs.slides[0].part.slide_layout.part is ref()


def pictured() -> tuple:
    """A loaded deck whose first slide shows an image, with a second slide to relate it to."""
    deck = ownership_cases.Deck("rusty_pptx")
    cases.KINDS["picture"].build(deck)
    deck.add("other")
    cases.reload(deck)
    scene = cases.KINDS["picture"].find(deck)
    return deck, scene


@pytest.mark.parametrize("source", ["slide", "package"])
@pytest.mark.parametrize("point", ["cut", "handed"])
def test_a_part_another_thread_relates_during_the_handover_stays(point, source):
    deck, scene = pictured()
    package = deck.prs.part.package
    other = deck.prs.slides[1].part if source == "slide" else package
    image = weakref.ref(scene.targets[0])
    scene.targets[0].marker = "attached"
    held, related = [scene.targets[0]], []

    def meanwhile():
        def work():
            related.append(other.relate_to(held[0], deck.rt.IMAGE))
            gc.collect()
            len(deck.prs.slide_masters)

        elsewhere(work)

    parts = census(package)["parts"]
    native()._rels_gap_for_test(point, meanwhile)
    cases.drop(scene)
    del scene
    held.clear()
    deck.settle()
    assert len(related) == 1, "the gap ran"
    assert other.related_part(related[0]) is image()
    assert image().blob == png(1) and image().marker == "attached"
    assert census(package)["parts"] == parts
    other.drop_rel(related[0])
    deck.settle()
    assert image() is None
    assert census(package)["parts"] == parts - 1


def test_a_copy_nothing_relates_yet_outlives_another_threads_release():
    """A copy of another package's part has no object here that would hold it, so until it is
    related only the running call keeps it while another thread releases what is due."""
    deck = ownership_cases.Deck("rusty_pptx")
    other = ownership_cases.Deck("rusty_pptx")
    keep = deck.add("kept")
    theirs = other.add("theirs").part
    package = deck.prs.part.package
    dropped = deck.add("deleted, dropped while the copy is made")
    owner = [dropped.part]
    deck.delete()
    del dropped
    deck.settle()
    before = census(package)["parts"]
    seen = []

    def meanwhile():
        def work():
            # The last owner of a deleted slide goes: the package is due for a release.
            owner.clear()
            gc.collect()
            seen.append(census(package)["parts"])

        elsewhere(work)
        seen.append(census(package)["parts"])

    native()._rels_gap_for_test("copied", meanwhile)
    rid = keep.part.relate_to(theirs, EXTRA)
    # The copy came in beside the slide that is still owed its release.
    assert seen == [before + 1, before + 1]
    assert keep.part.related_part(rid) is theirs
    assert any(b"theirs" in data for data in deck.saved().values())
    keep.part.drop_rel(rid)
    deck.settle()
    assert census(package)["parts"] == before - 1


def test_a_part_cut_off_while_it_joins_the_package_owns_what_it_brings():
    deck = ownership_cases.Deck("rusty_pptx")
    slide = deck.add("kept")
    layout = deck.layout.part
    package = deck.prs.part.package
    base = census(package)["parts"]

    def local(name: str):
        """A part with no package yet, which relating it makes join, relationships and all."""
        uri = deck.mod("opc.packuri").PackURI(f"/custom/{name}.bin")
        part = deck.mod("opc.package").Part
        return part(uri, "application/x-custom", None, name.encode())

    joining = [local("outer")]
    joining[0].relate_to(local("inner"), EXTRA)
    ran = []

    def meanwhile():
        ran.append(True)
        layout.drop_rel(layout.relate_to(joining[0], EXTRA))

    native()._rels_gap_for_test("adopt", meanwhile)
    rid = slide.part.relate_to(joining[0], EXTRA)
    assert ran == [True]
    outer = weakref.ref(joining[0])
    collection = joining[0].rels
    joining.clear()
    deck.settle()
    assert slide.part.related_part(rid) is outer()
    slide.part.drop_rel(rid)
    deck.settle()
    assert outer() is None
    assert [collection[k].target_part.blob for k in collection] == [b"inner"]
    del collection
    deck.settle()
    assert census(package)["parts"] == base


class Refusal(type):
    """A metaclass whose call can be made to fail, as a part class `__new__` can."""

    refuse = False
    calls = 0

    def __call__(cls, *args, **kwargs):
        Refusal.calls += 1
        if Refusal.refuse:
            raise LookupError("no more of these")
        return super().__call__(*args, **kwargs)


class Counter:
    built = 0


def _new_refuser(part):
    class Refusing(part):
        refuse = False

        def __new__(cls, *args, **kwargs):
            Counter.built += 1
            if cls.refuse:
                raise LookupError("no more of these")
            return super().__new__(cls, *args, **kwargs)

    return Refusing, lambda on: setattr(Refusing, "refuse", on), lambda: Counter.built


def _call_refuser(part):
    class Refusing(part, metaclass=Refusal):
        pass

    return Refusing, lambda on: setattr(Refusal, "refuse", on), lambda: Refusal.calls


@pytest.mark.parametrize("refuser", [_new_refuser, _call_refuser], ids=["new", "call"])
def test_a_part_class_that_builds_its_own_objects_has_them_built_at_open(
    monkeypatch, refuser
):
    from rusty_pptx.opc.constants import CONTENT_TYPE
    from rusty_pptx.opc.package import Part, PartFactory

    refusing, refuse, built = refuser(Part)
    monkeypatch.setitem(PartFactory.part_type_for, CONTENT_TYPE.SML_SHEET, refusing)
    reported = []
    monkeypatch.setattr(sys, "unraisablehook", reported.append)
    deck = ownership_cases.Deck("rusty_pptx")
    cases.KINDS["chart"].build(deck)
    before = built()
    cases.reload(deck)
    assert built() > before, "the class built no object while the package was opened"
    slide = deck.prs.slides[0]
    element = slide.shapes[-1].element
    rid = element.chart_rId
    package = deck.prs.part.package
    parts = census(package)["parts"]
    refuse(True)
    try:
        element.getparent().remove(element)
        slide.part.drop_rel(rid)
        deck.settle()
    finally:
        refuse(False)
    assert reported == []
    assert rid not in slide.part.rels
    assert census(package)["parts"] < parts
    assert len(deck.saved()) > 0
