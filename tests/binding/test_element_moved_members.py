"""A member of an element another thread moves into another package: it reads where the element
is and acts there in one step, and what it answers stays usable wherever a later move takes it.

Two points are forced: the move holds the packages while the member waits for one of them, and
the move runs between a member's lock entry and the use of its answer."""

from __future__ import annotations

import copy
import threading
import time

import pytest
from rusty_pptx import Presentation
from rusty_pptx.chart.marker import Marker
from rusty_pptx.enum.chart import XL_MARKER_STYLE
from rusty_pptx.oxml import parse_xml
from rusty_pptx.oxml.ns import nsdecls

from tests.binding_support import native


class Tree:
    """`target` with children and text, between two siblings, and `third` to move it to."""

    def __init__(self):
        ns = nsdecls("c")
        self.source = parse_xml(
            f"<c:chart {ns}><c:idx/><c:ser a='1'>x<c:tx><c:v>t</c:v></c:tx>y"
            f"<c:order/></c:ser>z<c:order/></c:chart>"
        )
        self.third = parse_xml(f"<c:plotArea {ns}/>")
        self.target = self.source[1]
        self.xpath = self.target.xpath
        self.get_or_add_tx = self.target.get_or_add_tx

    def move(self):
        self.third.append(self.target)


class Deck:
    """A slide holding a text box and a table, and a second presentation to move them to."""

    def __init__(self):
        self.prs, self.other = Presentation(), Presentation()
        shapes = self.prs.slides.add_slide(self.prs.slide_layouts[6]).shapes
        away = self.other.slides.add_slide(self.other.slide_layouts[6]).shapes
        box = shapes.add_textbox(1, 2, 3, 4)
        box.text_frame.text = "words"
        frame = shapes.add_table(1, 2, 0, 0, 100, 100)
        shapes.add_textbox(0, 0, 1, 1)
        self.shapes, self.away = shapes, away
        self.box, self.frame = shapes[0], shapes[1]
        self.paragraph = self.box.text_frame.paragraphs[0]
        self.run = self.paragraph.runs[0]
        self.cells = [frame.table.cell(0, 0), frame.table.cell(0, 1)]
        self.target = self.box.element

    def move(self):
        self.away._spTree.append(self.target)


class TableDeck(Deck):
    def __init__(self):
        super().__init__()
        self.target = self.frame.element


def described(value):
    """An answer as comparable data; every element in it is asked for its tag and parent."""
    if hasattr(value, "getparent"):
        parent = value.getparent()
        return (
            "element",
            value.tag,
            len(value),
            value.get("val"),
            parent.tag if parent is not None else None,
        )
    if hasattr(value, "element"):
        return ("shape", value.name)
    if isinstance(value, (list, tuple)):
        return [described(v) for v in value]
    return value


def setting(act, read):
    def member(t):
        act(t)
        return read(t)

    return member


ELEMENT = {
    "get": lambda t: t.target.get("a"),
    "text": lambda t: t.target.text,
    "tail": lambda t: t.target.tail,
    "attrib": lambda t: dict(t.target.attrib),
    "keys": lambda t: t.target.keys(),
    "items": lambda t: t.target.items(),
    "prefix": lambda t: t.target.prefix,
    "nsmap": lambda t: t.target.nsmap["c"],
    "len": lambda t: len(t.target),
    "getitem": lambda t: t.target[0],
    "getslice": lambda t: t.target[:],
    "iterate": lambda t: list(t.target),
    "reversed": lambda t: list(reversed(t.target)),
    "iterchildren": lambda t: list(t.target.iterchildren()),
    "iter": lambda t: list(t.target.iter()),
    "itertext": lambda t: list(t.target.itertext()),
    "iterfind": lambda t: list(t.target.iterfind(".//c:v", t.target.nsmap)),
    "find": lambda t: t.target.find("c:tx", t.target.nsmap),
    "findall": lambda t: t.target.findall("c:tx", t.target.nsmap),
    "findtext": lambda t: t.target.findtext("c:tx/c:v", namespaces=t.target.nsmap),
    "xpath": lambda t: t.xpath(".//c:v"),
    "first_child_found_in": lambda t: t.target.first_child_found_in("c:tx"),
    "xml": lambda t: t.target.xml,
    "repr": lambda t: repr(t.target).split(" at ")[0],
    "copy": lambda t: copy.deepcopy(t.target),
    "set": setting(lambda t: t.target.set("b", "2"), lambda t: t.target.get("b")),
    "set_text": setting(
        lambda t: setattr(t.target, "text", "w"), lambda t: t.target.text
    ),
    "set_tail": setting(
        lambda t: setattr(t.target, "tail", "w"), lambda t: t.target.tail
    ),
    "attrib_clear": setting(
        lambda t: t.target.attrib.clear(), lambda t: t.target.keys()
    ),
    "delitem": setting(lambda t: t.target.__delitem__(0), lambda t: len(t.target)),
    "remove_all": setting(
        lambda t: t.target.remove_all("c:tx"), lambda t: len(t.target)
    ),
    "generated": lambda t: t.get_or_add_tx(),
    "child_property": lambda t: t.target.order,
    "getroottree": lambda t: t.target.getroottree().getroot().tag,
}

DECK = {
    "shape_name": lambda d: d.box.name,
    "shape_left": lambda d: d.box.left,
    "shape_text": lambda d: d.box.text_frame.text,
    "paragraph_text": lambda d: d.paragraph.text,
    "runs": lambda d: [r.text for r in d.paragraph.runs],
    "run_text": lambda d: d.run.text,
    "run_font": lambda d: d.run.font.bold,
    "walk": lambda d: [s.name for s in d.shapes][:1],
}

TABLE = {
    "cells": lambda d: [c.text for c in d.frame.table.iter_cells()],
    "merge": setting(
        lambda d: d.cells[0].merge(d.cells[1]), lambda d: d.cells[0].span_width
    ),
}


class Series(Tree):
    """A marker, whose size and style setters write in two steps."""

    def __init__(self):
        super().__init__()
        series = parse_xml(f"<c:ser {nsdecls('c')}><c:marker/></c:ser>")
        self.target = series[0]
        self.marker = Marker(series)


class Geometry(Tree):
    def __init__(self):
        super().__init__()
        self.target = parse_xml(f'<a:prstGeom {nsdecls("a")} prst="rect"/>')
        self.third = parse_xml(f"<p:spPr {nsdecls('p')}/>")


def sized(s):
    s.marker.size = 7
    return [e.get("val") for e in s.target.xpath(".//c:size")]


def styled(s):
    s.marker.style = XL_MARKER_STYLE.CIRCLE
    return [e.get("val") for e in s.target.xpath(".//c:symbol")]


TWO_STEPS = [
    (Series, "marker_size", sized),
    (Series, "marker_style", styled),
    (
        Geometry,
        "guides",
        setting(
            lambda g: g.target.rewrite_guides([("adj", 1)]),
            lambda g: [gd.get("fmla") for gd in g.target.xpath(".//a:gd")],
        ),
    ),
]

CASES = (
    TWO_STEPS
    + [(Tree, name, fn) for name, fn in ELEMENT.items()]
    + [(Deck, name, fn) for name, fn in DECK.items()]
    + [(TableDeck, name, fn) for name, fn in TABLE.items()]
)
IDS = [name for _, name, _ in CASES]


def outcome(member, subject):
    try:
        return ("ok", described(member(subject)))
    except BaseException as exc:  # noqa: BLE001
        return (type(exc).__name__, str(exc))


CONTENTION_TIMEOUT = 10


def while_moving(subject, member):
    """The move takes the packages and stops; the member reads where its element is and waits."""
    nat = native()
    answers = {}
    nat._gate_arm()
    holder = mover = asker = None
    try:
        mover = threading.Thread(
            target=lambda: answers.update(move=outcome(lambda s: s.move(), subject))
        )
        holder = threading.Thread(
            target=nat._hold_element_package, args=(subject.target, 0.05)
        )
        holder.start()
        while not nat._holding():
            time.sleep(0.001)
        mover.start()
        deadline = time.monotonic() + 10
        while not nat._gate_reached():
            assert time.monotonic() < deadline, "the move never took the packages"
            time.sleep(0.001)
        asker = threading.Thread(
            target=lambda: answers.update(member=outcome(member, subject))
        )
        before = nat._handle_stats()["contended"]
        asker.start()
        deadline = time.monotonic() + CONTENTION_TIMEOUT
        while nat._handle_stats()["contended"] <= before:
            assert time.monotonic() < deadline, "the asker never reached contention"
            time.sleep(0.001)
    finally:
        nat._gate_open()
        for thread in (holder, mover, asker):
            if thread is not None and thread.ident is not None:
                thread.join(10)
                assert not thread.is_alive()
    assert answers["move"] == ("ok", None), answers
    return answers["member"]


@pytest.mark.parametrize(("subject", "name", "member"), CASES, ids=IDS)
def test_a_member_that_waited_for_a_move_acts_where_the_element_went(
    subject, name, member
):
    moved = subject()
    moved.move()
    expected = outcome(member, moved)
    assert expected[0] == "ok", expected
    assert while_moving(subject(), member) == expected


@pytest.mark.parametrize(("subject", "name", "member"), CASES, ids=IDS)
def test_an_answer_stays_usable_when_the_element_moves_before_its_use(
    subject, name, member
):
    expected = outcome(member, subject())
    assert expected[0] == "ok", expected
    racing = subject()
    nat = native()
    fired = []

    def move():
        fired.append(True)
        racing.move()

    point = "generated_nodes" if name == "child_property" else "answered"
    nat._rels_gap_for_test(point, move)
    try:
        answer = outcome(member, racing)
    finally:
        nat._rels_gap_for_test(point, None)
    assert fired, "the member made no lock entry on an element"
    after = subject()
    after.move()
    after_answer = outcome(member, after)
    assert_valid_moved_answer(answer, expected, after_answer)


def test_the_tag_of_a_registered_element_is_read_without_its_package():
    """A registered tag is fixed by the element's name, which no move changes, so `tag` takes
    no lock entry: it answers while another thread holds the package, where every other member
    waits (the cases above)."""
    tree = Tree()
    nat = native()
    holder = threading.Thread(target=nat._hold_element_package, args=(tree.target, 0.3))
    holder.start()
    try:
        while not nat._holding():
            time.sleep(0.001)
        before = nat._handle_stats()["contended"]
        assert tree.target.tag.endswith("}ser")
        assert nat._handle_stats()["contended"] == before
    finally:
        holder.join(10)


def test_distinct_order_siblings_are_not_equivalent_answers():
    tree = Tree()
    assert described(tree.target.order) != described(tree.source[-1])


def test_delayed_asker_cannot_count_as_a_blocked_reader(monkeypatch):
    monkeypatch.setitem(globals(), "CONTENTION_TIMEOUT", 0.1)

    def delayed(tree):
        time.sleep(0.3)
        return tree.target.tag

    with pytest.raises(AssertionError, match="contention"):
        while_moving(Tree(), delayed)


def test_generated_child_hook_fires_after_selecting_the_child():
    tree = Tree()
    selected = tree.target.order
    nat = native()
    fired = []

    def replace():
        fired.append(True)
        tree.target.replace(
            selected, parse_xml(f'<c:order {nsdecls("c")} val="replacement"/>')
        )

    nat._rels_gap_for_test("generated_nodes", replace)
    try:
        answer = tree.target.order
    finally:
        nat._rels_gap_for_test("generated_nodes", None)
    assert fired
    assert answer is selected


def assert_valid_moved_answer(answer, before, after):
    assert before[0] == "ok", before
    assert after[0] == "ok", after
    assert answer[0] == "ok", answer
    assert answer in (before, after)


def test_stale_error_cannot_be_an_accepted_moved_answer():
    with pytest.raises(AssertionError):
        assert_valid_moved_answer(
            ("ValueError", "stale node"), ("ok", "value"), ("ValueError", "stale node")
        )
