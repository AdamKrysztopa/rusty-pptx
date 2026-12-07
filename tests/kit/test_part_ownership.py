"""A created slide lives exactly as long as something owns it: python-pptx's weak references and
identities (ownership_cases.py), and in rusty_pptx the native payloads behind them
(`_package_census`)."""

from __future__ import annotations

import gc
import json
import os
import pathlib
import subprocess
import sys
import threading
import weakref

import pytest

from tests.binding_support import native
from tests.kit import ownership_cases as cases
from tests.kit.test_reclaim import Blocked, element

REPO = pathlib.Path(__file__).resolve().parents[2]
PAYLOADS = ("parts", "documents", "rel_states", "blob_bytes")


@pytest.mark.parametrize("case", cases.CASES, ids=lambda case: case.__name__)
def test_a_slide_lives_and_dies_as_in_python_pptx(case):
    expected = cases.observe("pptx", case)
    assert not [seen for seen in expected if seen[0] == "died"], expected
    assert cases.observe("rusty_pptx", case) == expected


def census(obj) -> dict:
    return native()._package_census(obj)


class Counted:
    """A deck and what its package held before the test added anything."""

    def __init__(self):
        self.deck = cases.Deck("rusty_pptx")
        # What reading the deck builds once is there before the baseline.
        len(self.deck.layout.shapes)
        self.deck.add("warm")
        self.deck.delete()
        self.deck.settle()
        self.base = self.read()

    def read(self) -> dict:
        return census(self.deck.prs.part.package)

    def extra(self) -> dict:
        now = self.read()
        return {name: now[name] - self.base[name] for name in PAYLOADS}


NOTHING = dict.fromkeys(PAYLOADS, 0)


@pytest.mark.parametrize("text", [None, "text"], ids=["empty", "with a textbox"])
def test_a_deleted_slide_nothing_holds_leaves_no_payload(text):
    counted = Counted()
    counted.deck.add(text)
    assert counted.extra() == {**NOTHING, "parts": 1, "documents": 1, "rel_states": 1}
    counted.deck.delete()
    counted.deck.settle()
    assert counted.extra() == NOTHING


@pytest.mark.parametrize("text", [None, "text"], ids=["empty", "with a textbox"])
def test_churn_leaves_no_native_bytes_behind(text):
    counted = Counted()

    def churn(rounds):
        for _ in range(rounds):
            counted.deck.add(text)
            counted.deck.delete()
        counted.deck.settle()
        return native()._handle_stats()["rust_live"]

    churn(1000)
    before = churn(1000)
    # A slide kept costs over 4 KiB of them.
    assert churn(1000) - before < 100_000


def test_slots_and_metadata_are_reused():
    counted = Counted()
    for number in range(300):
        counted.deck.add(f"round {number}")
        counted.deck.delete()
        if number % 3 == 0:
            gc.collect()
    counted.deck.settle()
    assert counted.extra() == NOTHING
    # At most the slides one collection interval leaves behind.
    assert counted.read()["slots"] <= counted.base["slots"] + 8, counted.read()


@pytest.mark.parametrize("build", [cases.never_published, cases.failed_construction])
def test_a_slide_that_was_never_related_leaves_no_payload(build):
    counted = Counted()
    build(counted.deck, [])
    counted.deck.settle()
    extra = counted.extra()
    # failed_construction relates one part to a non-part target on both libraries: the caller
    # drops it, so it leaves nothing either.
    assert extra == NOTHING


def test_a_held_raw_leaf_keeps_one_document_and_no_owner():
    counted = Counted()
    slide = counted.deck.add("leaf")
    leaf = slide.element.xpath(".//a:t")[0]
    part = weakref.ref(slide.part)
    counted.deck.delete()
    del slide
    counted.deck.settle()
    assert part() is None
    assert counted.extra() == {**NOTHING, "parts": 1, "documents": 1}
    package = weakref.ref(counted.deck.prs.part.package)
    counted.deck.prs = None
    counted.deck.settle()
    assert package() is None
    # The release happens as the next call returns; `settle` has no deck left to call.
    assert leaf.text == "leaf"
    left = census(leaf)
    assert {name: left[name] for name in PAYLOADS} == {
        "parts": 1,
        "documents": 1,
        "rel_states": 0,
        "blob_bytes": 0,
    }
    leaf.text = "still here"
    assert leaf.text == "still here"


def test_dropping_the_leaf_releases_its_document():
    counted = Counted()
    slide = counted.deck.add("leaf")
    leaf = slide.element.xpath(".//a:t")[0]
    counted.deck.delete()
    del slide
    counted.deck.settle()
    assert counted.extra()["documents"] == 1
    del leaf
    counted.deck.settle()
    assert counted.extra() == NOTHING


def test_a_held_outgoing_collection_keeps_its_relationships_only():
    counted = Counted()
    slide = counted.deck.add("out")
    rels = slide.part.rels
    counted.deck.delete()
    del slide
    counted.deck.settle()
    assert counted.extra() == {**NOTHING, "parts": 1, "rel_states": 1}
    del rels
    counted.deck.settle()
    assert counted.extra() == NOTHING


def test_a_held_shape_keeps_its_slide_and_releases_it_last():
    counted = Counted()
    slide = counted.deck.add("held")
    box = slide.shapes[-1]
    counted.deck.delete()
    del slide
    counted.deck.settle()
    assert counted.extra() == {**NOTHING, "parts": 1, "documents": 1, "rel_states": 1}
    del box
    counted.deck.settle()
    assert counted.extra() == NOTHING


def test_a_held_popped_edge_keeps_its_target():
    counted = Counted()
    counted.deck.add("popped")
    rel = counted.deck.prs.part.rels.pop(counted.deck.unlist())
    counted.deck.settle()
    assert counted.extra() == {**NOTHING, "parts": 1, "documents": 1, "rel_states": 1}
    del rel
    counted.deck.settle()
    assert counted.extra() == NOTHING


def loaded() -> cases.Deck:
    """A deck read from bytes, so `_load` can run on it again."""
    deck = cases.Deck("rusty_pptx")
    cases._loaded_deck(deck)
    deck.settle()
    return deck


def read_again(deck: cases.Deck, package) -> None:
    package._load()
    deck.prs = package.main_document_part.presentation


def test_reading_a_package_again_keeps_nothing_of_the_graph_it_replaced():
    deck = loaded()
    package = deck.prs.part.package
    read_again(deck, package)
    deck.settle()
    base = census(package)
    for number in range(50):
        read_again(deck, package)
        gc.collect()
        if number % 5 == 4:
            print(number, census(package))
    deck.settle()
    now = census(package)
    assert {name: now[name] for name in PAYLOADS} == {
        name: base[name] for name in PAYLOADS
    }
    assert now["slots"] <= 3 * base["parts"], (base, now)


def test_the_graph_a_reload_replaces_outlives_another_threads_calls():
    deck = loaded()
    package = deck.prs.part.package
    parts = census(package)["parts"]
    seen = []
    slide = deck.add("deleted, dropped during the reload")
    owner = [slide.part]
    deck.delete()
    del slide
    deck.settle()

    def meanwhile():
        def work():
            # The last owner of a deleted slide goes: the package is due for a release.
            owner.clear()
            gc.collect()
            seen.append(census(package)["parts"])

        elsewhere(work)
        seen.append(census(package)["parts"])

    native()._rels_gap_for_test("reload", meanwhile)
    read_again(deck, package)
    assert seen == [2 * parts + 1, 2 * parts + 1]
    deck.settle()
    assert census(package)["parts"] == parts


def test_a_reload_that_fails_half_way_leaves_the_replaced_graph_readable():
    from rusty_pptx.opc.constants import CONTENT_TYPE
    from rusty_pptx.opc.package import Part, PartFactory

    class Refusing(Part):
        refuse = False

        def __new__(cls, *args, **kwargs):
            if cls.refuse:
                raise LookupError("no more of these")
            return super().__new__(cls, *args, **kwargs)

    kinds = PartFactory.part_type_for
    before = kinds.get(CONTENT_TYPE.OFC_THEME)
    kinds[CONTENT_TYPE.OFC_THEME] = Refusing
    try:
        deck = loaded()
        old = deck.prs
        package = old.part.package
        # Opaque, so no element keeps it; reached from the package alone, after the theme.
        picture = package.part_related_by(deck.rt.THUMBNAIL)
        blob = picture.blob
        Refusing.refuse = True
        with pytest.raises(LookupError):
            package._load()
    finally:
        if before is None:
            del kinds[CONTENT_TYPE.OFC_THEME]
        else:
            kinds[CONTENT_TYPE.OFC_THEME] = before
    Refusing.refuse = False
    # A slide made and deleted makes the package due for a release.
    deck.prs = package.main_document_part.presentation
    deck.add()
    deck.delete()
    deck.settle()
    assert (str(picture.partname), picture.blob) == ("/docProps/thumbnail.jpeg", blob)
    assert str(old.part.partname) == "/ppt/presentation.xml"
    assert old.slides[0].shapes[-1].text_frame.text == "retained"
    theme = old.slide_master.part.part_related_by(deck.rt.THEME)
    assert (str(theme.partname), len(theme.rels), bool(theme.blob)) == (
        "/ppt/theme/theme1.xml",
        0,
        True,
    )


def test_a_closed_package_releases_each_document_with_its_last_element():
    counted = Counted()
    slides = [counted.deck.add(text) for text in ("first", "second")]
    leaves = [slide.element.xpath(".//a:t")[0] for slide in slides]
    counted.deck.prs = None
    del slides
    counted.deck.settle()
    census(leaves[1])
    held = census(leaves[1])["documents"]
    del leaves[0]
    census(leaves[0])
    assert census(leaves[0])["documents"] == held - 1
    assert leaves[0].text == "second"


def test_a_leaf_moved_away_releases_the_deleted_slide_it_left():
    counted = Counted()
    slide = counted.deck.add("moved")
    leaf = slide.element.xpath(".//a:t")[0]
    counted.deck.delete()
    del slide
    counted.deck.settle()
    assert counted.extra()["documents"] == 1
    element("r").append(leaf)
    counted.deck.settle()
    assert counted.extra() == NOTHING
    assert leaf.text == "moved"


def test_attributes_set_and_deleted_over_and_over_leave_no_native_bytes():
    deck = cases.Deck("rusty_pptx")
    box = deck.add("attributes").shapes[-1].element
    names = [f"a{number}" for number in range(8)]

    def churn(rounds):
        for _ in range(rounds):
            for name in names:
                box.set(name, "1")
            for name in names:
                del box.attrib[name]
        deck.settle()
        return native()._handle_stats()["rust_live"]

    churn(2000)
    before = churn(2000)
    # A slot kept per attribute set would be over 2 MB more.
    assert churn(4000) - before < 1_000_000


def test_threads_delete_and_read_slides_while_the_collector_runs():
    ran = subprocess.run(
        [sys.executable, "-m", "tests.kit.ownership_threads"],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert (ran.returncode, ran.stdout.strip()) == (0, "done"), ran.stderr[-2000:]


def elsewhere(work) -> None:
    """`work` on a thread of its own, whose outermost calls end while this thread's go on."""
    failed = []

    def run():
        try:
            work()
        except BaseException as error:  # noqa: BLE001
            failed.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(60)
    assert not thread.is_alive() and failed == []


def test_a_call_blocked_in_one_package_does_not_hold_another_packages_slides():
    blocked = cases.Deck("rusty_pptx")
    slide = blocked.add("blocked in")
    counted = Counted()
    with Blocked(lambda tags: list(slide.element.iter(tags))):
        for number in range(10_000):
            counted.deck.add()
            counted.deck.delete()
            if number % 500 == 0:
                gc.collect()
        counted.deck.settle()
        assert counted.extra() == NOTHING
        assert counted.read()["slots"] <= counted.base["slots"] + 600, counted.read()


def test_a_call_blocked_in_a_package_keeps_its_deleted_slides_until_it_returns():
    counted = Counted()
    deck = counted.deck
    for number in range(5):
        deck.add(f"slide {number}")
    leaf = deck.prs.slides[2].element.xpath(".//a:t")[0]
    reached = deck.prs.slides[1].element
    held = counted.extra()
    assert held["parts"] == 5
    # `extend` has moved an element into the package when it asks for the next one.
    with Blocked(reached.extend, items=[element()]):
        del reached
        while len(deck.prs.slides):
            deck.delete()
        deck.settle()
        assert counted.extra() == held
        assert leaf.text == "slide 2"
    deck.settle()
    assert counted.extra() == {**NOTHING, "parts": 1, "documents": 1}
    assert leaf.text == "slide 2"
    del leaf
    deck.settle()
    assert counted.extra() == NOTHING


@pytest.mark.parametrize("route", ["loc", "part", "collection"])
def test_a_bare_part_id_a_call_holds_survives_another_threads_deletion(route):
    counted = Counted()
    deck = counted.deck

    def held():
        slide = deck.add("held by its id")
        if route == "loc":
            return slide.element
        return slide.part if route == "part" else slide.part.rels

    holder = [held()]

    def delete():
        holder.clear()
        deck.delete()
        deck.settle()

    how = "loc" if route == "loc" else "lease"
    assert native()._part_id_across_a_call(holder, how, lambda: elsewhere(delete))
    deck.settle()
    assert counted.extra() == NOTHING


FORK = """
import gc, json, os, sys, threading
sys.path.append(sys.argv[1])
from rusty_pptx import _native
from rusty_pptx.oxml import parse_xml
from tests.kit import ownership_cases as cases

def census(deck):
    return _native._package_census(deck.prs.part.package)["parts"]

def report(**facts):
    os.write(1, (json.dumps(facts) + "\\n").encode())

def delete_all(deck):
    while len(deck.prs.slides):
        deck.delete()
    deck.settle()

def elsewhere(work):
    thread = threading.Thread(target=work)
    thread.start()
    thread.join(60)
    assert not thread.is_alive()

mine, theirs = cases.Deck("rusty_pptx"), cases.Deck("rusty_pptx")
base = [census(mine), census(theirs)]
for deck in (mine, theirs):
    for number in range(3):
        deck.add(f"slide {number}")
inside, leave = threading.Event(), threading.Event()

# `extend` has moved the first element into the package when it asks for the next one, so
# the call has reached the package when it blocks or forks.
def blocked():
    yield parse_xml(b"<q/>")
    inside.set()
    assert leave.wait(60)

other = threading.Thread(target=lambda: theirs.layout.element.extend(blocked()))
other.start()
assert inside.wait(60)
child = None

def forking():
    global child
    yield parse_xml(b"<q/>")
    child = os.fork()
    if child == 0:
        elsewhere(lambda: (delete_all(mine), delete_all(theirs)))
        report(inside=[census(mine) - base[0], census(theirs) - base[1]])

mine.layout.element.extend(forking())
if child == 0:
    mine.settle()
    report(after=[census(mine) - base[0], census(theirs) - base[1]])
    os._exit(0)
_, status = os.waitpid(child, 0)
report(child_status=os.waitstatus_to_exitcode(status))
leave.set()
other.join(60)
"""


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no fork here")
def test_a_child_forked_inside_a_callback_releases_what_no_call_of_its_own_holds():
    """Inside the callback the child keeps the slides of the package its call reached, and
    releases the package a thread it did not inherit was blocked in."""
    done = subprocess.run(
        [
            sys.executable,
            "-W",
            "ignore::DeprecationWarning",
            "-c",
            FORK,
            str(REPO),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    facts = {}
    for line in done.stdout.splitlines():
        facts.update(json.loads(line))
    assert facts == {"inside": [3, 0], "after": [0, 0], "child_status": 0}


def test_a_move_between_packages_keeps_both_while_another_thread_deletes_slides():
    source, target = Counted(), Counted()
    from_slide = source.deck.add("moved from here")
    to_slide = target.deck.add("moved into here")
    box = from_slide.shapes[-1].element
    tree = to_slide.shapes.element
    del from_slide, to_slide
    held = source.extra(), target.extra()
    during = []

    def delete():
        for counted in (source, target):
            counted.deck.delete()
            counted.deck.settle()
            during.append(counted.extra())

    native()._rels_gap_for_test("moved", lambda: elsewhere(delete))
    try:
        tree.append(box)
    finally:
        native()._rels_gap_for_test("moved")
    assert during == [*held]
    assert box.getparent() == tree
    assert [e.text for e in tree.xpath(".//a:t")] == [
        "moved into here",
        "moved from here",
    ]
    del box, tree
    for counted in (source, target):
        counted.deck.settle()
        assert counted.extra() == NOTHING


@pytest.mark.parametrize("collect", [False, True])
def test_a_pop_interrupted_by_a_reader_keeps_the_target(collect):
    """Between the removal and the answer another reader drops the cached object of the popped
    relationship, which was the target's only owner."""
    deck = cases.Deck("rusty_pptx")
    slide = deck.add("popped")
    slide.part.marker = "mine"
    ref = weakref.ref(slide.part)
    rid = deck.unlist()
    rels = deck.prs.part.rels
    del slide

    def reader():
        with pytest.raises(KeyError):
            rels[rid]
        if collect:
            gc.collect()

    native()._rels_gap_for_test("pop", reader)
    try:
        popped = rels.pop(rid)
    finally:
        native()._rels_gap_for_test("pop")
    gc.collect()
    assert popped.target_part is ref()
    assert popped.target_part.marker == "mine"


def test_a_relationship_popped_while_it_is_being_made_still_answers_its_rid():
    """Another thread pops the relationship between its making and the answer."""
    deck = cases.Deck("rusty_pptx")
    target = deck.add("made and popped")
    rels = deck.prs.part.rels
    seen = []

    def popper():
        seen.append(rels.pop(list(rels)[-1]).target_part is target.part)

    source = deck.add("source").part.rels
    del source
    native()._rels_gap_for_test("publish", popper)
    try:
        rid = deck.prs.part.relate_to(target.part, cases.EXTRA)
    finally:
        native()._rels_gap_for_test("publish")
    assert seen == [True] and rid not in list(rels)


def test_a_subclass_of_slide_part_that_nothing_relates_is_released():
    """Every part that joins the package is managed, whatever its class."""
    counted = Counted()
    slide_part = counted.deck.mod("parts.slide").SlidePart

    class Mine(slide_part):
        pass

    uri = counted.deck.mod("opc.packuri").PackURI("/ppt/slides/slide50.xml")
    part = Mine.new(uri, counted.deck.prs.part.package, counted.deck.layout.part)
    ref = weakref.ref(part)
    del part
    counted.deck.settle()
    assert ref() is None and counted.extra() == NOTHING


@pytest.mark.parametrize("case", cases.CASES, ids=lambda case: case.__name__)
def test_the_saved_bytes_are_the_same_with_collections_forced_anywhere(case):
    """Release changes no saved byte: the case's observations, saved members included, are the
    same when the collector runs on every allocation burst."""
    plain = cases.observe("rusty_pptx", case)
    before = gc.get_threshold()
    gc.set_threshold(1, 1, 1)
    try:
        eager = cases.observe("rusty_pptx", case)
    finally:
        gc.set_threshold(*before)
    assert eager == plain
