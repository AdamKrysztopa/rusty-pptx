"""Who keeps a created slide alive, written once and run on python-pptx and on rusty_pptx
(test_part_ownership.py compares what the two runs observe). Every case returns plain values;
weak references report deaths and `is` reports identity.
"""

from __future__ import annotations

import copy
import gc
import importlib
import io
import weakref
import zipfile

EXTRA = "http://example.test/extra"


class Deck:
    def __init__(self, library: str):
        self.library = library
        self.pptx = importlib.import_module(library)
        self.prs = self.pptx.Presentation()
        self.rt = self.mod("opc.constants").RELATIONSHIP_TYPE

    def mod(self, name: str):
        return importlib.import_module(f"{self.library}.{name}")

    @property
    def layout(self):
        return self.prs.slide_layouts[6]

    def add(self, text: str | None = None):
        slide = self.prs.slides.add_slide(self.layout)
        if text is not None:
            slide.shapes.add_textbox(0, 0, 100, 100).text_frame.text = text
        return slide

    def unlist(self, index: int = -1) -> str:
        entry = self.prs.element.xpath("p:sldIdLst/p:sldId")[index]
        rid = entry.rId
        entry.getparent().remove(entry)
        return rid

    def delete(self, index: int = -1) -> str:
        rid = self.unlist(index)
        self.prs.part.drop_rel(rid)
        return rid

    def settle(self) -> None:
        """Collect, then make one call into the library: rusty_pptx releases the payloads of
        dead owners when its next call returns."""
        gc.collect()
        if self.prs is not None:
            len(self.prs.slide_masters)
        gc.collect()

    def saved(self) -> dict:
        buffer = io.BytesIO()
        self.prs.save(buffer)
        with zipfile.ZipFile(buffer) as archive:
            return {name: archive.read(name) for name in archive.namelist()}

    def slide_members(self) -> list:
        return sorted(n for n in self.saved() if n.startswith("ppt/slides/"))


def alive(*refs) -> list:
    return [ref() is not None for ref in refs]


def count(name: str) -> int:
    return sum(type(o).__name__ == name for o in gc.get_objects())


def root_tag(node) -> str:
    """`getroottree().getroot()` by hand: rusty_pptx elements have no `getroottree`."""
    while node.getparent() is not None:
        node = node.getparent()
    return node.tag


def no_holder(deck: Deck, seen: list) -> None:
    slide = deck.add("gone")
    refs = weakref.ref(slide), weakref.ref(slide.part)
    del slide
    deck.settle()
    seen.append(("related", alive(*refs)))
    deck.delete()
    deck.settle()
    seen.append(("deleted", alive(*refs)))
    seen.append(("members", deck.slide_members()))


def _edge_only(deck: Deck, seen: list, look_first: bool) -> None:
    slide = deck.add("edge")
    part = slide.part
    part.marker = "kept"
    rid = deck.prs.element.xpath("p:sldIdLst/p:sldId")[-1].rId
    if look_first:
        seen.append(("looked", deck.prs.part.rels[rid].target_part is part))
    ref = weakref.ref(part)
    del slide, part
    deck.settle()
    found = deck.prs.part.related_part(rid)
    seen.append(("same", [found is ref(), found.marker]))
    rel = deck.prs.part.rels[rid]
    seen.append(("rel", [rel.target_part is found, deck.prs.part.rels[rid] is rel]))
    seen.append(("text", deck.prs.slides[-1].shapes[-1].text_frame.text))
    del found, rel
    deck.delete()
    deck.settle()
    seen.append(("deleted", alive(ref)))


def edge_only(deck: Deck, seen: list) -> None:
    _edge_only(deck, seen, look_first=False)


def edge_only_after_lookup(deck: Deck, seen: list) -> None:
    _edge_only(deck, seen, look_first=True)


def shape_only(deck: Deck, seen: list) -> None:
    slide = deck.add("held")
    box = slide.shapes[-1]
    refs = weakref.ref(slide), weakref.ref(slide.part)
    deck.delete()
    del slide
    deck.settle()
    seen.append(("held", alive(*refs)))
    seen.append(("text", box.text_frame.text))
    seen.append(("part", box.part is refs[1]()))
    box.text_frame.text = "edited"
    seen.append(("slide", refs[0]().shapes[-1].text_frame.text))
    del box
    deck.settle()
    seen.append(("released", alive(*refs)))


def popped_edge(deck: Deck, seen: list) -> None:
    slide = deck.add("popped")
    slide.part.marker = 7
    refs = weakref.ref(slide), weakref.ref(slide.part)
    rid = deck.unlist()
    rel = deck.prs.part.rels.pop(rid)
    del slide
    deck.settle()
    seen.append(("held", alive(*refs)))
    seen.append(("rel", [rel.rId == rid, rel.target_part is refs[1]()]))
    seen.append(("name", str(rel.target_partname)))
    new_rid = deck.prs.part.relate_to(rel.target_part, deck.rt.SLIDE)
    deck.prs.slides._sldIdLst.add_sldId(new_rid)
    del rel
    deck.settle()
    back = deck.prs.slides[-1]
    seen.append(("back", [back is refs[0](), back.part.marker]))
    seen.append(("text", back.shapes[-1].text_frame.text))
    del back
    deck.delete()
    deck.settle()
    seen.append(("released", alive(*refs)))


def outgoing_collection(deck: Deck, seen: list) -> None:
    slide = deck.add("out")
    rels = slide.part.rels
    refs = weakref.ref(slide), weakref.ref(slide.part)
    deck.delete()
    del slide
    deck.settle()
    layout = deck.layout.part
    seen.append(("source", alive(*refs)))
    seen.append(("keys", [len(rels), list(rels)]))
    seen.append(("target", [rels[k].target_part is layout for k in rels]))
    seen.append(("by type", rels.part_with_reltype(deck.rt.SLIDE_LAYOUT) is layout))


def outgoing_collection_to_a_slide(deck: Deck, seen: list) -> None:
    """The held collection of a dead source is its target's only owner."""
    source, target = deck.add("source"), deck.add("target")
    rid = source.part.relate_to(target.part, EXTRA)
    rels = source.part.rels
    refs = weakref.ref(source.part), weakref.ref(target.part)
    deck.delete()
    deck.delete()
    del source, target
    deck.settle()
    seen.append(("owners", alive(*refs)))
    held = rels[rid].target_part
    seen.append(("target", [held is refs[1](), held.slide.shapes[-1].text_frame.text]))
    del held, rels
    deck.settle()
    seen.append(("released", alive(*refs)))


def raw_leaf(deck: Deck, seen: list) -> None:
    slide = deck.add("leaf")
    leaf = slide.element.xpath(".//a:t")[0]
    refs = weakref.ref(slide), weakref.ref(slide.part)
    deck.delete()
    del slide
    deck.settle()
    seen.append(("owners", alive(*refs)))
    seen.append(("text", leaf.text))
    seen.append(("root", root_tag(leaf)))
    leaf.text = "edited"
    package = deck.prs.part.package
    owners = weakref.ref(deck.prs), weakref.ref(deck.prs.part), weakref.ref(package)
    del package
    deck.prs = None
    deck.settle()
    seen.append(("package", alive(*owners)))
    run = leaf.getparent()
    seen.append(("after", [leaf.text, run.tag, run.getparent().tag]))
    leaf.text = "again"
    run.append(copy.deepcopy(leaf))
    seen.append(("edited", [leaf.text, len(run), run[-1].text]))
    seen.append(("tree", root_tag(leaf)))


def shared_edges(deck: Deck, seen: list) -> None:
    slide = deck.add("shared")
    extra = deck.prs.part.relate_to(slide.part, EXTRA)
    ref = weakref.ref(slide.part)
    deck.delete()
    del slide
    deck.settle()
    seen.append(("one edge", alive(ref)))
    found = deck.prs.part.related_part(extra)
    seen.append(("same", found is ref()))
    del found
    deck.prs.part.drop_rel(extra)
    deck.settle()
    seen.append(("no edge", alive(ref)))


def mutual_edges(deck: Deck, seen: list) -> None:
    first, second = deck.add("first"), deck.add("second")
    first.part.relate_to(second.part, EXTRA)
    second.part.relate_to(first.part, EXTRA)
    refs = weakref.ref(first.part), weakref.ref(second.part)
    deck.delete()
    deck.delete()
    del first, second
    deck.settle()
    seen.append(("cycle", alive(*refs)))
    seen.append(("members", deck.slide_members()))


def _new_part(deck: Deck, number: int, layout_part):
    slide_part = deck.mod("parts.slide").SlidePart
    name = deck.mod("opc.packuri").PackURI(f"/ppt/slides/slide{number}.xml")
    return slide_part.new(name, deck.prs.part.package, layout_part)


def never_published(deck: Deck, seen: list) -> None:
    part = _new_part(deck, 77, deck.layout.part)
    ref = weakref.ref(part)
    seen.append(("built", [str(part.partname), len(part.rels)]))
    seen.append(("members", deck.slide_members()))
    del part
    deck.settle()
    seen.append(("released", alive(ref)))


def failed_construction(deck: Deck, seen: list) -> None:
    deck.settle()
    for number, layout in ((78, "not a part"), (79, 5)):
        try:
            part = _new_part(deck, number, layout)
            seen.append(("built", str(part.partname)))
            del part
        except Exception as error:  # noqa: BLE001
            seen.append(("raised", type(error).__name__))
    try:
        deck.prs.slides.add_slide(object())
    except Exception as error:  # noqa: BLE001
        seen.append(("add", type(error).__name__))
    deck.settle()
    seen.append(("slide parts", count("SlidePart")))
    seen.append(("members", deck.slide_members()))


def reuse(deck: Deck, seen: list) -> None:
    """A new slide takes the deleted one's rId and partname while the old one is held."""
    old = deck.add("old")
    leaf = old.element.xpath(".//a:t")[0]
    old_rid = deck.delete()
    deck.settle()
    new = deck.add("new")
    rid = deck.prs.element.xpath("p:sldIdLst/p:sldId")[-1].rId
    seen.append(("names", [rid == old_rid, str(old.part.partname)]))
    seen.append(("new name", str(new.part.partname)))
    seen.append(("distinct", old.part is new.part))
    texts = [old.shapes[-1].text_frame.text, new.shapes[-1].text_frame.text, leaf.text]
    seen.append(("texts", texts))
    old.shapes[-1].text_frame.text = "old again"
    del old, leaf
    deck.settle()
    seen.append(("new", deck.prs.slides[-1] is new))
    seen.append(("new text", new.shapes[-1].text_frame.text))
    del new
    for number in range(40):
        deck.add(f"round {number}")
        deck.delete()
        deck.settle()
    seen.append(("last", deck.prs.slides[-1].shapes[-1].text_frame.text))
    saved = deck.saved()
    names = sorted(n for n in saved if n.startswith("ppt/slides/"))
    seen.append(("members", names))
    seen.append(("content", [b"new" in saved[n] for n in names]))


def resurrected(deck: Deck, seen: list) -> None:
    """A finalizer brings a deleted slide part back; it is related again and saved."""
    slide_part = deck.mod("parts.slide").SlidePart
    kept: list = []
    slide = deck.add("phoenix")
    slide.part.marker = "phoenix"
    deck.settle()

    def keep(self):
        if getattr(self, "marker", None) == "phoenix":
            kept.append(self)

    slide_part.__del__ = keep
    try:
        ref = weakref.ref(slide.part)
        collection = id(slide.part.rels)
        deck.delete()
        del slide
        deck.settle()
    finally:
        del slide_part.__del__
    seen.append(("weakref", alive(ref)))
    seen.append(("resurrected", len(kept)))
    part = kept.pop()
    kept.clear()
    seen.append(("state", [part.marker, part.slide.shapes[-1].text_frame.text]))
    seen.append(("collection", id(part.rels) == collection))
    other = deck.add("owned by the resurrected")
    extra = part.relate_to(other.part, EXTRA)
    owned = weakref.ref(other.part)
    deck.delete()
    del other
    deck.settle()
    seen.append(("edge", [alive(owned), part.related_part(extra) is owned()]))
    part.drop_rel(extra)
    deck.settle()
    seen.append(("edge gone", alive(owned)))
    rid = deck.prs.part.relate_to(part, deck.rt.SLIDE)
    deck.prs.slides._sldIdLst.add_sldId(rid)
    seen.append(("related", deck.prs.slides[-1].part is part))
    del part
    deck.settle()
    back = deck.prs.slides[-1]
    seen.append(("kept", [back.part.marker, back.shapes[-1].text_frame.text]))
    seen.append(("members", deck.slide_members()))


def blob_callback(deck: Deck, seen: list) -> None:
    """A custom part's `blob`, read during the save, deletes slides the save has yet to write."""
    part_class = deck.mod("opc.package").Part
    refs: list = []

    class Dropper(part_class):
        @property
        def blob(self):
            while len(deck.prs.slides):
                deck.delete()
            deck.settle()
            seen.append(("during", alive(*refs)))
            deck.add("added during the save")
            return b"dropper"

    first, second = deck.add("first victim"), deck.add("second victim")
    refs.extend((weakref.ref(first.part), weakref.ref(second.part)))
    del first, second
    name = deck.mod("opc.packuri").PackURI("/aaa/dropper.bin")
    dropper = Dropper(name, "application/x-dropper", deck.prs.part.package, b"")
    deck.prs.part.package.relate_to(dropper, EXTRA)
    saved = deck.saved()
    names = sorted(n for n in saved if n.startswith(("ppt/slides/", "aaa/")))
    seen.append(("members", names))
    seen.append(("victims", [b"victim" in saved[n] for n in names]))
    deck.settle()
    seen.append(("after", alive(*refs)))


def stream_callback(deck: Deck, seen: list) -> None:
    """The output stream's first `write` deletes the slides still to be written."""
    for number in range(3):
        deck.add(f"streamed {number}")
    refs = [weakref.ref(s.part) for s in deck.prs.slides]
    during: list = []

    class Stream(io.BytesIO):
        def write(self, data):
            if not during:
                during.append(True)
                while len(deck.prs.slides):
                    deck.delete()
                deck.settle()
                during.append(alive(*refs))
            return super().write(data)

    out = Stream()
    deck.prs.save(out)
    seen.append(("during", during))
    with zipfile.ZipFile(out) as archive:
        texts = [
            b"streamed" in archive.read(n)
            for n in sorted(archive.namelist())
            if n.startswith("ppt/slides/slide")
        ]
    seen.append(("written", texts))
    deck.settle()
    seen.append(("after", alive(*refs)))


def reloaded_relationships(deck: Deck, seen: list) -> None:
    """`load_from_xml` replaces a collection with new relationship objects, which own the
    targets from then on."""
    slide = deck.add("reloaded")
    slide.part.marker = "reloaded"
    rels = deck.prs.part.rels
    parts = {rels[k].target_part.partname: rels[k].target_part for k in rels}
    xml = deck.mod("oxml").parse_xml(rels.xml)
    rid = deck.prs.element.xpath("p:sldIdLst/p:sldId")[-1].rId
    ref = weakref.ref(slide.part)
    rels.load_from_xml("/ppt", xml, parts)
    del slide, parts
    deck.settle()
    found = deck.prs.part.related_part(rid)
    seen.append(("same", [found is ref(), found.marker]))
    del found
    deck.delete()
    deck.settle()
    seen.append(("released", alive(ref)))


def adopted_relationship(deck: Deck, seen: list) -> None:
    """A part outside any package is related to a slide, then joins the package."""
    part_class = deck.mod("opc.package").Part
    pack_uri = deck.mod("opc.packuri").PackURI
    local = part_class(pack_uri("/aaa/local.bin"), "application/x-local", None, b"l")
    slide = deck.add("adopted")
    rid = local.relate_to(slide.part, EXTRA)
    ref = weakref.ref(slide.part)
    deck.prs.part.package.relate_to(local, EXTRA)
    deck.delete()
    del slide
    deck.settle()
    found = local.related_part(rid)
    seen.append(("held", [found is ref(), found.slide.shapes[-1].text_frame.text]))
    seen.append(("members", deck.slide_members()))
    del found
    local.drop_rel(rid) if hasattr(local, "drop_rel") else local.rels.pop(rid)
    deck.settle()
    seen.append(("released", alive(ref)))


def foreign_back_edge(deck: Deck, seen: list) -> None:
    """Another presentation's part relates back to a slide of this one, and is related here."""
    other = Deck(deck.library)
    part_class = deck.mod("opc.package").Part
    pack_uri = deck.mod("opc.packuri").PackURI
    away = part_class(
        pack_uri("/aaa/away.bin"), "application/x-away", other.prs.part.package, b"a"
    )
    slide = deck.add("reached from outside")
    away.relate_to(slide.part, EXTRA)
    deck.prs.part.relate_to(away, EXTRA)
    deck.delete()
    del slide
    deck.settle()
    seen.append(("members", deck.slide_members()))
    deck.settle()
    saved = deck.saved()
    seen.append(
        ("text", [b"reached" in saved[n] for n in sorted(saved) if "/slide1.xml" in n])
    )


def deleted_slide_with_notes(deck: Deck, seen: list) -> None:
    slide = deck.add("noted")
    slide.notes_slide.notes_text_frame.text = "note"
    seen.append(("before", deck.slide_members()))
    deck.delete()
    del slide
    deck.settle()
    seen.append(("after", sorted(n for n in deck.saved() if "lide" in n)))
    new = deck.add("next")
    new.notes_slide.notes_text_frame.text = "second note"
    seen.append(("next", new.notes_slide.notes_text_frame.text))


def held_iterators(deck: Deck, seen: list) -> None:
    slide = deck.add("walked")
    elements = slide.element.iter()
    texts = slide.element.itertext()
    seen.append(("first", [next(elements).tag, next(texts)]))
    deck.delete()
    del slide
    deck.settle()
    deck.add("another")
    deck.delete()
    deck.settle()
    seen.append(("rest", [e.tag for e in elements]))
    seen.append(("texts", list(texts)))


def moved_out_of_a_deleted_slide(deck: Deck, seen: list) -> None:
    keep = deck.add("keeper")
    slide = deck.add("moved")
    box = slide.shapes[-1].element
    run = box.xpath(".//a:r")[0]
    ref = weakref.ref(slide.part)
    deck.delete()
    del slide
    deck.settle()
    keep.shapes.element.append(box)
    del box
    deck.settle()
    seen.append(("source", alive(ref)))
    run.xpath("a:t")[0].text = "moved and edited"
    seen.append(("shapes", [shape.text_frame.text for shape in keep.shapes]))
    del keep
    deck.settle()
    saved = deck.saved()
    seen.append(("saved", b"moved and edited" in saved["ppt/slides/slide1.xml"]))


def two_decks_share_a_slide(deck: Deck, seen: list) -> None:
    other = Deck(deck.library)
    slide = deck.add("shared across")
    rid = other.prs.part.relate_to(slide.part, EXTRA)
    deck.delete()
    del slide
    deck.settle()
    other.settle()
    saved = other.saved()
    seen.append(("there", [n for n in sorted(saved) if b"shared across" in saved[n]]))
    found = other.prs.part.related_part(rid)
    seen.append(("text", found.slide.shapes[-1].text_frame.text))


def _loaded_deck(deck: Deck) -> None:
    """Replaces the deck with one read from bytes, holding one slide, so `_load` can run again."""
    deck.add("retained")
    stream = io.BytesIO()
    deck.prs.save(stream)
    deck.prs = deck.pptx.Presentation(stream)


def reloaded_package(deck: Deck, seen: list) -> None:
    """`_load` on a loaded package: what was held keeps the graph it came from, and that graph
    goes when nothing holds it."""
    _loaded_deck(deck)
    old = deck.prs
    package = old.part.package
    slide = old.slides[0]
    part, rels, main_rels = slide.part, slide.part.rels, old.part.rels
    leaf = slide.element.xpath(".//a:t")[0]
    refs = weakref.ref(old), weakref.ref(old.part), weakref.ref(part)
    package._load()
    fresh = package.main_document_part
    seen.append(("old", [str(old.part.partname), len(main_rels), len(old.slides)]))
    held = [str(part.partname), b"retained" in part.blob, part.package is package]
    seen.append(("part", held))
    seen.append(("rels", [len(rels), sorted(rels[k].reltype for k in rels)]))
    seen.append(("leaf", leaf.text))
    new_slide = fresh.presentation.slides[0]
    new = [fresh is old.part, new_slide.shapes[-1].text_frame.text]
    seen.append(("new", [*new, new_slide.part is part]))
    del new_slide
    slide.shapes[-1].text_frame.text = "old edited"
    leaf = slide.element.xpath(".//a:t")[0]
    seen.append(("edited", [old.slides[0].shapes[-1].text_frame.text, leaf.text]))

    def written() -> list:
        saved = deck.saved()
        names = sorted(n for n in saved if n.startswith("ppt/slides/slide"))
        return [[n, b"old edited" in saved[n], b"retained" in saved[n]] for n in names]

    seen.append(("saved", written()))
    rid = fresh.relate_to(part, EXTRA)
    seen.append(("related", [fresh.related_part(rid) is part, len(written())]))
    fresh.drop_rel(rid)
    deck.prs = fresh.presentation
    del old, slide, part, rels, main_rels, leaf, fresh
    deck.settle()
    seen.append(("released", alive(*refs)))
    seen.append(("after", written()))


def reloaded_twice_with_a_leaf_held(deck: Deck, seen: list) -> None:
    _loaded_deck(deck)
    package = deck.prs.part.package
    leaf = deck.prs.slides[0].element.xpath(".//a:t")[0]
    ref = weakref.ref(deck.prs.slides[0].part)
    for number in range(2):
        package._load()
        deck.prs = package.main_document_part.presentation
        deck.settle()
        deck.add(f"after reload {number}")
        deck.delete()
        deck.settle()
    seen.append(("old part", alive(ref)))
    seen.append(("leaf", [leaf.text, root_tag(leaf)]))
    leaf.text = "still writable"
    seen.append(("texts", [leaf.text, deck.prs.slides[0].shapes[-1].text_frame.text]))


def reloaded_during_a_save(deck: Deck, seen: list) -> None:
    """A custom part's `blob`, read during the save, reloads the package under the save."""
    _loaded_deck(deck)
    package = deck.prs.part.package
    part_class = deck.mod("opc.package").Part
    done: list = []

    class Reloader(part_class):
        @property
        def blob(self):
            if not done:
                done.append(True)
                package._load()
                deck.prs = package.main_document_part.presentation
                deck.settle()
                done.append(len(deck.prs.slides))
            return b"reloader"

    name = deck.mod("opc.packuri").PackURI("/aaa/reloader.bin")
    reloader = Reloader(name, "application/x-reloader", package, b"")
    package.relate_to(reloader, EXTRA)
    deck.prs.slides[0].shapes[-1].text_frame.text = "unsaved edit"
    stream = io.BytesIO()
    deck.prs.save(stream)
    with zipfile.ZipFile(stream) as archive:
        names = sorted(archive.namelist())
        edited = [n for n in names if b"unsaved edit" in archive.read(n)]
    seen.append(("during", done))
    seen.append(("written", [len(names), "aaa/reloader.bin" in names, edited]))
    seen.append(("after", deck.prs.slides[0].shapes[-1].text_frame.text))


def foreign_part_across_a_reload(deck: Deck, seen: list) -> None:
    """Another deck's slide, related before a reload and again after the old graph went."""
    _loaded_deck(deck)
    other = Deck(deck.library)
    shared = other.add("from elsewhere")
    package = deck.prs.part.package
    deck.prs.part.relate_to(shared.part, EXTRA)
    for label in ("first", "again"):
        package._load()
        deck.prs = package.main_document_part.presentation
        deck.settle()
        saved = deck.saved()
        seen.append(
            (label, [n for n in sorted(saved) if b"from elsewhere" in saved[n]])
        )
        rid = deck.prs.part.relate_to(shared.part, EXTRA)
        shared.shapes[-1].text_frame.text = f"from elsewhere, {label}"
        saved = deck.saved()
        marker = f"from elsewhere, {label}".encode()
        seen.append((label, [n for n in sorted(saved) if marker in saved[n]]))
        seen.append((label, deck.prs.part.related_part(rid) is shared.part))


def reloaded_graph_keeps_its_objects(deck: Deck, seen: list) -> None:
    """The replaced graph's holder reaches the same part objects after the reload."""
    _loaded_deck(deck)
    old = deck.prs
    package = old.part.package
    part = old.slides[0].part
    refs = weakref.ref(part), weakref.ref(part.slide_layout.part)
    # The package's collection has made its relationship objects.
    made = [package._rels[rid] for rid in package._rels]
    unheld = [weakref.ref(rel.target_part) for rel in made if "core" in rel.reltype]
    del part, made
    package._load()
    deck.prs = package.main_document_part.presentation
    deck.settle()
    seen.append(("alive", alive(*refs)))
    seen.append(("unheld", alive(*unheld)))
    again = old.slides[0].part
    seen.append(("same", [again is refs[0](), again.slide_layout.part is refs[1]()]))
    del old, again
    deck.settle()
    seen.append(("released", alive(*refs)))


def reloaded_under_a_created_slide(deck: Deck, seen: list) -> None:
    """A slide created before the reload, held alone, keeps the layout it was made with."""
    _loaded_deck(deck)
    package = deck.prs.part.package
    part = deck.add("created").part
    layout = weakref.ref(part.slide_layout.part)
    package._load()
    deck.prs = package.main_document_part.presentation
    deck.settle()
    seen.append(("alive", alive(layout)))
    seen.append(("same", part.slide_layout.part is layout()))
    del part
    deck.settle()
    seen.append(("released", alive(layout)))


def _relationships_xml(deck: Deck, entries):
    """A `Relationships` element with one entry per `(rId, target, external)`."""
    body = "".join(
        f'<Relationship Id="{rid}" Type="{EXTRA}" Target="{target}"'
        + (' TargetMode="External"/>' if external else "/>")
        for rid, target, external in entries
    )
    namespace = "http://schemas.openxmlformats.org/package/2006/relationships"
    return deck.mod("oxml").parse_xml(
        f'<Relationships xmlns="{namespace}">{body}</Relationships>'.encode()
    )


URL = "http://example.test/"


def _duplicated(deck: Deck, seen: list, rels_of) -> None:
    """`load_from_xml` keeps the last entry of an rId, in the place of the first."""
    layout = deck.layout.part
    layout_ref = f"../slideLayouts/{str(layout.partname).rsplit('/', 1)[1]}"
    ends = {
        "external": [("rId1", URL, True)],
        "layout": [("rId1", layout_ref, False)],
        "again": [("rId2", URL, True), ("rId1", URL, True)],
    }
    for number, (label, after) in enumerate(ends.items()):
        part = _new_part(deck, 60 + number, layout)
        other = _new_part(deck, 70 + number, layout)
        refs = weakref.ref(part), weakref.ref(other)
        entries = [
            ("rId1", f"slide{60 + number}.xml", False),
            ("rId2", f"slide{70 + number}.xml", False),
            *after,
        ]
        rels = rels_of()
        parts = {p.partname: p for p in (part, other, layout)}
        rels.load_from_xml("/ppt/slides", _relationships_xml(deck, entries), parts)
        del part, other, parts
        deck.settle()
        seen.append((label, alive(*refs)))
        found = [rels[k].is_external for k in rels]
        seen.append((label, [len(rels), list(rels), found]))
        seen.append((label, [rels[k].target_ref for k in rels if rels[k].is_external]))
        del rels
        deck.settle()
        seen.append((label, alive(*refs)))


def duplicate_relationship_ids(deck: Deck, seen: list) -> None:
    sources: list = []

    def of_a_slide():
        sources.append(deck.add("source"))
        return sources[-1].part.rels

    _duplicated(deck, seen, of_a_slide)


def duplicate_ids_outside_a_package(deck: Deck, seen: list) -> None:
    relationships = deck.mod("opc.package")._Relationships
    _duplicated(deck, seen, lambda: relationships("/ppt/slides"))


CASES = (
    no_holder,
    edge_only,
    edge_only_after_lookup,
    shape_only,
    popped_edge,
    outgoing_collection,
    outgoing_collection_to_a_slide,
    raw_leaf,
    shared_edges,
    mutual_edges,
    never_published,
    failed_construction,
    reuse,
    resurrected,
    blob_callback,
    stream_callback,
    reloaded_relationships,
    adopted_relationship,
    foreign_back_edge,
    deleted_slide_with_notes,
    held_iterators,
    moved_out_of_a_deleted_slide,
    two_decks_share_a_slide,
    reloaded_package,
    reloaded_twice_with_a_leaf_held,
    reloaded_during_a_save,
    duplicate_relationship_ids,
    duplicate_ids_outside_a_package,
    foreign_part_across_a_reload,
    reloaded_graph_keeps_its_objects,
    reloaded_under_a_created_slide,
)


def observe(library: str, case) -> list:
    seen: list = []
    try:
        case(Deck(library), seen)
    except Exception as error:  # noqa: BLE001
        seen.append(("died", type(error).__name__, str(error)))
    return seen
