"""What stays alive after a part of each kind is dropped from a deck, written once and run on
python-pptx and on rusty_pptx (test_dropped_parts.py compares what the two runs observe). A
case builds a deck, optionally reads it back from bytes so that every part is a loaded one,
takes one thing a caller can hold, removes the part, and reports which parts are alive, what
the held thing still answers, which are alive once it is let go, and the members of the saved
package. Every observation is a plain value.
"""

from __future__ import annotations

import io
import weakref

from tests.kit.dropped_media import png
from tests.kit.ownership_cases import EXTRA, Deck, _relationships_xml, alive

VIDEO = bytes(range(256)) * 8


class Scene:
    """`targets` are the parts that go when `rids` leave `source`, the first the one related
    from it; `element` is the XML that showed it and `proxy` what a caller holds of it."""

    def __init__(self, source, rids, element, targets, proxy=None, after=None):
        self.source, self.rids, self.element = source, rids, element
        self.targets, self.proxy, self.after = targets, proxy, after


def drop(scene: Scene) -> None:
    if scene.element is not None:
        scene.element.getparent().remove(scene.element)
    for rid in scene.rids:
        scene.source.drop_rel(rid)
    if scene.after is not None:
        scene.after()


class Kind:
    loadable = True
    build = find = None

    def __init__(self, name, build, find, loadable=True):
        self.name, self.build, self.find, self.loadable = name, build, find, loadable


def reload(deck: Deck) -> None:
    stream = io.BytesIO()
    deck.prs.save(stream)
    deck.prs = deck.pptx.Presentation(stream)


def _slides(deck: Deck) -> None:
    deck.add("kept")
    deck.add("dropped")


def _slide_entry(deck: Deck, **more) -> Scene:
    prs = deck.prs
    entry = prs.element.xpath("p:sldIdLst/p:sldId")[1]
    return Scene(prs.part, [entry.rId], entry, **more)


def _find_slide(deck: Deck) -> Scene:
    slide = deck.prs.slides[1]
    return _slide_entry(deck, targets=[slide.part], proxy=slide)


def _noted(deck: Deck) -> None:
    _slides(deck)
    deck.prs.slides[1].notes_slide.notes_text_frame.text = "a note"


def _find_notes(deck: Deck) -> Scene:
    slide = deck.prs.slides[1]
    notes = slide.notes_slide
    return _slide_entry(
        deck, targets=[slide.part, notes.part], proxy=notes.notes_text_frame
    )


def _charted(deck: Deck) -> None:
    slide = deck.add("kept")
    data = deck.mod("chart.data").CategoryChartData()
    data.categories = ["a", "b"]
    data.add_series("series", (1, 2))
    bar = deck.mod("enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED
    slide.shapes.add_chart(bar, 0, 0, 100, 100, data)


def _find_chart(deck: Deck) -> Scene:
    slide = deck.prs.slides[0]
    frame = slide.shapes[-1]
    part = frame.chart_part
    return Scene(
        slide.part,
        [frame.element.chart_rId],
        frame.element,
        [part, part.chart_workbook.xlsx_part],
        proxy=frame.chart,
    )


def _pictured(deck: Deck) -> None:
    deck.add("kept").shapes.add_picture(io.BytesIO(png(1)), 0, 0)


def _find_picture(deck: Deck) -> Scene:
    slide = deck.prs.slides[0]
    picture = slide.shapes[-1]
    rid = picture.element.blip_rId
    return Scene(
        slide.part,
        [rid],
        picture.element,
        [slide.part.related_part(rid)],
        proxy=picture,
    )


def _filmed(deck: Deck) -> None:
    deck.add("kept").shapes.add_movie(
        io.BytesIO(VIDEO), 0, 0, 100, 100, mime_type="video/mp4"
    )


def _find_movie(deck: Deck) -> Scene:
    slide = deck.prs.slides[0]
    movie = slide.shapes[-1]
    named = movie.element.xpath(".//@r:link | .//@r:embed")
    rids = sorted({str(rid) for rid in named})
    parts = {}
    for rid in rids:
        part = slide.part.related_part(rid)
        parts[str(part.partname)] = part
    targets = [parts[name] for name in sorted(parts)]
    return Scene(slide.part, rids, movie.element, targets, proxy=movie)


def _part(deck: Deck, name: str, blob: bytes):
    uri = deck.mod("opc.packuri").PackURI(name)
    package = deck.prs.part.package
    return deck.mod("opc.package").Part(uri, "application/x-custom", package, blob)


def _custom(deck: Deck) -> None:
    slide = deck.add("kept")
    outer = _part(deck, "/custom/outer.bin", b"outer")
    slide.part.relate_to(outer, EXTRA)
    outer.relate_to(_part(deck, "/custom/inner.bin", b"inner"), EXTRA)


def _find_custom(deck: Deck) -> Scene:
    slide = deck.prs.slides[0]
    rid = next(r for r in slide.part.rels if slide.part.rels[r].reltype == EXTRA)
    outer = slide.part.related_part(rid)
    return Scene(
        slide.part, [rid], None, [outer, outer.part_related_by(EXTRA)], proxy=None
    )


def _foreign(deck: Deck) -> None:
    other = Deck(deck.library)
    deck.other = other
    slide = deck.add("kept")
    slide.part.relate_to(other.add("from elsewhere").part, EXTRA)


def _find_foreign(deck: Deck) -> Scene:
    other = deck.__dict__.pop("other")
    slide = deck.prs.slides[0]
    rid = next(r for r in slide.part.rels if slide.part.rels[r].reltype == EXTRA)
    theirs = other.prs.slides[0]

    def after():
        other.delete()
        other.settle()

    return Scene(slide.part, [rid], None, [theirs.part], proxy=theirs, after=after)


def _subclassed(deck: Deck) -> None:
    base = deck.mod("parts.slide").SlidePart

    class Mine(base):
        pass

    deck.add("kept")
    name = deck.mod("opc.packuri").PackURI("/ppt/slides/mine.xml")
    part = Mine.new(name, deck.prs.part.package, deck.layout.part)
    rid = deck.prs.part.relate_to(part, deck.rt.SLIDE)
    deck.prs.slides._sldIdLst.add_sldId(rid)
    part.slide.shapes.add_textbox(0, 0, 100, 100).text_frame.text = "mine"


KINDS = {
    kind.name: kind
    for kind in (
        Kind("slide", _slides, _find_slide),
        Kind("notes", _noted, _find_notes),
        Kind("chart", _charted, _find_chart),
        Kind("picture", _pictured, _find_picture),
        Kind("movie", _filmed, _find_movie),
        Kind("custom", _custom, _find_custom),
        Kind("foreign", _foreign, _find_foreign, loadable=False),
        Kind("subclass", _subclassed, _find_slide, loadable=False),
    )
}


def answer(thing) -> list:
    """What a held thing still says."""
    name = type(thing).__name__
    if name == "_Relationship":
        part = thing.target_part
        return [thing.reltype.rsplit("/", 1)[1], str(part.partname), len(part.blob) > 0]
    if name == "_Relationships":
        found = [(thing[k].reltype, thing[k].target_ref) for k in thing]
        return [len(thing), sorted(found)]
    if hasattr(thing, "partname"):
        return [name, str(thing.partname), len(thing.blob) > 0, len(thing.rels)]
    if hasattr(thing, "tag"):
        return [thing.tag, thing.text]
    if name == "Slide":
        return [name, thing.shapes[-1].text_frame.text]
    if name == "TextFrame":
        return [name, thing.text]
    if name == "Chart":
        return [name, list(thing.plots[0].categories)]
    shown = [name, thing.shape_id, thing.name, thing.part.partname.filename]
    try:
        shown.append(len(thing.image.blob) if name == "Picture" else None)
    except KeyError:
        shown.append("no image")
    return shown


def _leaf(scene: Scene):
    part = scene.targets[0]
    if not hasattr(part, "_element"):
        return None
    return list(part._element.iter())[-1]


HOLDERS = {
    "nothing": lambda scene: None,
    "part": lambda scene: scene.targets[0],
    "child": lambda scene: scene.targets[-1] if len(scene.targets) > 1 else None,
    "edge": lambda scene: scene.source.rels[scene.rids[0]],
    "collection": lambda scene: scene.targets[0].rels,
    "leaf": _leaf,
    "proxy": lambda scene: scene.proxy,
}


def observe_drop(library: str, kind: str, loaded: bool, holder: str) -> list:
    seen: list = []
    try:
        deck = Deck(library)
        KINDS[kind].build(deck)
        if loaded:
            reload(deck)
        scene = KINDS[kind].find(deck)
        refs = [weakref.ref(part) for part in scene.targets]
        held = HOLDERS[holder](scene)
        if held is None and holder != "nothing":
            return [("not applicable",)]
        drop(scene)
        del scene
        deck.settle()
        seen.append(("dropped", alive(*refs)))
        if held is not None:
            seen.append(("held", answer(held)))
            deck.settle()
            seen.append(("answered again", answer(held)))
        del held
        deck.settle()
        seen.append(("released", alive(*refs)))
        seen.append(("saved", sorted(deck.saved())))
        KINDS[kind].build(deck)
        saved = deck.saved()
        seen.append(("built again", sorted(saved)))
    except Exception as error:  # noqa: BLE001
        seen.append(("died", type(error).__name__, str(error)))
    return seen


def shared_picture(deck: Deck, seen: list) -> None:
    """One image on two slides goes with the second of them."""
    for name in ("first", "second"):
        deck.add(name).shapes.add_picture(io.BytesIO(png(2)), 0, 0)
    reload(deck)
    picture = deck.prs.slides[0].shapes[-1]
    image = weakref.ref(deck.prs.slides[0].part.related_part(picture.element.blip_rId))
    del picture
    for left in (1, 0):
        deck.delete(left)
        deck.settle()
        seen.append(("after", left, alive(image)))
        names = [n for n in sorted(deck.saved()) if n.startswith("ppt/media/")]
        seen.append(("media", names))


def shared_then_one_shape(deck: Deck, seen: list) -> None:
    """A relationship dropped by one of two slides leaves the other's image."""
    for name in ("first", "second"):
        deck.add(name).shapes.add_picture(io.BytesIO(png(3)), 0, 0)
    first = deck.prs.slides[0]
    rid = first.shapes[-1].element.blip_rId
    image = weakref.ref(first.part.related_part(rid))
    first.shapes[-1].element.getparent().remove(first.shapes[-1].element)
    first.part.drop_rel(rid)
    deck.settle()
    seen.append(("one", alive(image)))
    second = deck.prs.slides[1]
    seen.append(("blob", second.shapes[-1].image.blob == png(3)))
    second.part.drop_rel(second.shapes[-1].element.blip_rId)
    seen.append(("still referenced", alive(image)))
    del first, second
    deck.settle()
    seen.append(("kept by the shape", alive(image)))


def dropped_then_related_again(deck: Deck, seen: list) -> None:
    _noted(deck)
    reload(deck)
    entry = deck.prs.element.xpath("p:sldIdLst/p:sldId")[1]
    part = deck.prs.slides[1].part
    part.marker = None
    notes = weakref.ref(part.slide.notes_slide.part)
    entry.getparent().remove(entry)
    deck.prs.part.drop_rel(entry.rId)
    deck.settle()
    seen.append(("off", alive(notes)))
    rid = deck.prs.part.relate_to(part, deck.rt.SLIDE)
    deck.prs.slides._sldIdLst.add_sldId(rid)
    held = weakref.ref(part)
    del part
    deck.settle()
    again = deck.prs.slides[1]
    seen.append(("same", [again.part is held(), again.notes_slide.part is notes()]))
    again.shapes[-1].text_frame.text = "edited"
    again.notes_slide.notes_text_frame.text = "note edited"
    del again
    saved = deck.saved()
    seen.append(
        ("saved", [n for n in sorted(saved) if b"edited" in saved[n]], sorted(saved))
    )
    deck.delete()
    deck.settle()
    seen.append(("gone", alive(held, notes)))


def held_part_drops_its_child(deck: Deck, seen: list) -> None:
    _charted(deck)
    reload(deck)
    scene = _find_chart(deck)
    chart, workbook = scene.targets
    ref = weakref.ref(workbook)
    drop(scene)
    del scene, workbook
    deck.settle()
    seen.append(("held", alive(ref)))
    chart.drop_rel(chart.chart_workbook._chartSpace.xlsx_part_rId)
    deck.settle()
    seen.append(("dropped", alive(ref), len(chart.rels)))


def deleted_slide_keeps_its_untouched_picture(deck: Deck, seen: list) -> None:
    """The image was never asked for before the slide went."""
    deck.add("kept")
    deck.add("dropped").shapes.add_picture(io.BytesIO(png(4)), 0, 0)
    reload(deck)
    slide = deck.prs.slides[1]
    deck.delete()
    deck.settle()
    picture = slide.shapes[-1]
    first = weakref.ref(slide.part.related_part(picture.element.blip_rId))
    first().marker_checked = None
    deck.settle()
    seen.append(("kept", alive(first)))
    seen.append(("same", slide.part.related_part(picture.element.blip_rId) is first()))
    del slide, picture
    deck.settle()
    seen.append(("released", alive(first)))


def related_across_decks_over_and_over(deck: Deck, seen: list) -> None:
    other = Deck(deck.library)
    keep = deck.add("kept")
    refs = []
    for number in range(3):
        theirs = other.add(f"theirs {number}")
        refs.append(weakref.ref(theirs.part))
        rid = keep.part.relate_to(theirs.part, EXTRA)
        seen.append(("saved", sorted(deck.saved())))
        keep.part.drop_rel(rid)
        del theirs
        other.delete()
        deck.settle()
        other.settle()
        seen.append(("released", alive(*refs)))


def foreign_part_dropped_and_related_again(deck: Deck, seen: list) -> None:
    other = Deck(deck.library)
    theirs = other.add("theirs")
    keep = deck.add("kept")
    for label in ("first", "again"):
        rid = keep.part.relate_to(theirs.part, EXTRA)
        theirs.shapes[-1].text_frame.text = label
        saved = deck.saved()
        found = [n for n in sorted(saved) if label.encode() in saved[n]]
        seen.append((label, found, keep.part.related_part(rid) is theirs.part))
        keep.part.drop_rel(rid)
        deck.settle()
        seen.append((label, sorted(deck.saved())))


def reloaded_relationships_cut_a_part_off(deck: Deck, seen: list) -> None:
    _pictured(deck)
    slide = deck.prs.slides[0]
    rid = slide.shapes[-1].element.blip_rId
    image = weakref.ref(slide.part.related_part(rid))
    layout = slide.part.slide_layout.part
    target = f"../slideLayouts/{layout.partname.filename}"
    xml = _relationships_xml(deck, [("rId1", target, False)])
    parts = {layout.partname: layout}
    slide.part.rels.load_from_xml(slide.part.partname.baseURI, xml, parts)
    del layout, parts
    deck.settle()
    seen.append(("image", alive(image), len(slide.part.rels)))
    seen.append(("saved", [n for n in sorted(deck.saved()) if "media" in n]))


def a_foreign_part_drops_its_child(deck: Deck, seen: list) -> None:
    other = Deck(deck.library)
    keep = deck.add("kept")
    theirs = other.add("theirs")
    picture = theirs.shapes.add_picture(io.BytesIO(png(5)), 0, 0)
    rid = picture.element.blip_rId
    image = weakref.ref(theirs.part.related_part(rid))
    keep.part.relate_to(theirs.part, EXTRA)
    seen.append(("saved", [n for n in sorted(deck.saved()) if "media" in n]))
    picture.element.getparent().remove(picture.element)
    theirs.part.drop_rel(rid)
    del picture
    seen.append(("saved", [n for n in sorted(deck.saved()) if "media" in n]))
    deck.settle()
    other.settle()
    seen.append(("image", alive(image)))


def never_related(deck: Deck, seen: list) -> None:
    """Parts the package makes, or that are made for it, and nothing relates."""
    package = deck.prs.part.package
    film = deck.mod("media").Video.from_blob(VIDEO, "video/mp4")
    made = [
        package.get_or_add_image_part(io.BytesIO(png(6))),
        package.get_or_add_media_part(film),
        _part(deck, "/custom/lone.bin", b"lone"),
    ]
    refs = [weakref.ref(part) for part in made]
    again = package.get_or_add_image_part(io.BytesIO(png(6)))
    seen.append(("another", again is made[0], str(again.partname)))
    del again
    deck.settle()
    seen.append(("held", alive(*refs), [str(part.partname) for part in made]))
    seen.append(("saved", sorted(deck.saved())))
    related = made.pop()
    rid = deck.prs.part.relate_to(related, EXTRA)
    del made, related
    deck.settle()
    seen.append(("dropped", alive(*refs)))
    seen.append(("related", deck.prs.part.related_part(rid) is refs[-1]()))
    deck.prs.part.drop_rel(rid)
    deck.settle()
    seen.append(("released", alive(*refs)))


def added_to_a_deleted_slide(deck: Deck, seen: list) -> None:
    for loaded in (False, True):
        deck.add(f"going, loaded {loaded}")
        if loaded:
            reload(deck)
        slide = deck.prs.slides[-1]
        deck.delete()
        deck.settle()
        picture = slide.shapes.add_picture(io.BytesIO(png(7)), 0, 0)
        data = deck.mod("chart.data").CategoryChartData()
        data.categories = ["a"]
        data.add_series("series", (1,))
        bar = deck.mod("enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED
        frame = slide.shapes.add_chart(bar, 0, 0, 100, 100, data)
        image = slide.part.related_part(picture.element.blip_rId)
        refs = [weakref.ref(slide.part), weakref.ref(image)]
        refs.append(weakref.ref(frame.chart_part))
        image_rid = picture.element.blip_rId
        del image, frame
        deck.settle()
        seen.append(("held", alive(*refs)))
        seen.append(("image", slide.part.related_part(image_rid) is refs[1]()))
        seen.append(("saved", sorted(deck.saved())))
        del slide, picture
        deck.settle()
        seen.append(("released", alive(*refs)))


def related_to_the_package_while_loading_rels(deck: Deck, seen: list) -> None:
    """Another presentation's part named by `load_from_xml` stays as long as the relationship."""
    other = Deck(deck.library)
    theirs = other.add("named by xml")
    keep = deck.add("kept")
    layout = keep.part.slide_layout.part
    xml = _relationships_xml(
        deck, [("rId1", "theirs.xml", False), ("rId2", "slide.xml", False)]
    )
    pack_uri = deck.mod("opc.packuri").PackURI
    parts = {
        pack_uri("/ppt/slides/theirs.xml"): theirs.part,
        pack_uri("/ppt/slides/slide.xml"): layout,
    }
    keep.part.rels.load_from_xml("/ppt/slides", xml, parts)
    ref = weakref.ref(theirs.part)
    del theirs, parts
    other.delete()
    deck.settle()
    other.settle()
    seen.append(("held", alive(ref)))
    saved = deck.saved()
    seen.append(("saved", [n for n in sorted(saved) if b"named by xml" in saved[n]]))
    seen.append(("found", keep.part.related_part("rId1") is ref()))
    keep.part.drop_rel("rId1")
    deck.settle()
    other.settle()
    seen.append(("released", alive(ref)))


CASES = (
    never_related,
    added_to_a_deleted_slide,
    related_to_the_package_while_loading_rels,
    reloaded_relationships_cut_a_part_off,
    a_foreign_part_drops_its_child,
    shared_picture,
    shared_then_one_shape,
    dropped_then_related_again,
    held_part_drops_its_child,
    deleted_slide_keeps_its_untouched_picture,
    related_across_decks_over_and_over,
    foreign_part_dropped_and_related_again,
)
