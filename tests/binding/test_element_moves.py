"""Two threads at one element: while a package is held, an operation reads where its elements are
and waits, and another thread moves one of them to a third tree. Whichever gets the lock second
finds the element where it now is: each pair ends as one of the two sequential orders does in
lxml, and never with a stale node."""

from __future__ import annotations

import threading
import time

import pytest
from rusty_pptx.oxml import parse_xml
from rusty_pptx.oxml.ns import nsdecls

from tests.binding_support import native

NOT_A_CHILD = ("ValueError", "Element is not a child of this node.")


class Trees:
    def __init__(self):
        ns = nsdecls("c")
        self.target = parse_xml(f"<c:ser {ns}><c:idx/></c:ser>")
        self.source = parse_xml(f"<c:chart {ns}><c:tx/></c:chart>")
        self.third = parse_xml(f"<c:plotArea {ns}/>")
        self.old = self.target[0]
        self.child = self.source[0]

    def holders(self, element):
        parent = element.getparent()
        return [
            name
            for name in ("target", "source", "third")
            if parent is getattr(self, name)
        ]


def raced(held, first, second):
    """Runs `first` then `second` while the package of `held` is taken, and answers what each
    raised."""
    nat = native()
    outcomes = {}

    def call(name, fn):
        try:
            outcomes[name] = ("ok", fn())
        except BaseException as exc:  # noqa: BLE001
            outcomes[name] = (type(exc).__name__, str(exc))

    holder = threading.Thread(target=nat._hold_element_package, args=(held, 0.2))
    holder.start()
    while not nat._holding():
        time.sleep(0.001)
    threads = [
        threading.Thread(target=call, args=(name, fn))
        for name, fn in (("first", first), ("second", second))
    ]
    for thread in threads:
        thread.start()
        time.sleep(0.03)
    for thread in [holder, *threads]:
        thread.join(10)
    assert not any(thread.is_alive() for thread in [holder, *threads])
    return outcomes


def slice_assign(t):
    t.target[0:0] = [t.child]


def item_assign(t):
    t.target[0] = t.child


# Operations that move `child` into `target`: both threads succeed in either order.
MOVES = {
    "_insert_tx": lambda t: t.target._insert_tx(t.child),
    "append": lambda t: t.target.append(t.child),
    "extend": lambda t: t.target.extend([t.child]),
    "insert": lambda t: t.target.insert(0, t.child),
    "insert_element_before": lambda t: t.target.insert_element_before(t.child, "c:idx"),
    "addnext": lambda t: t.old.addnext(t.child),
    "addprevious": lambda t: t.old.addprevious(t.child),
    "replace": lambda t: t.target.replace(t.old, t.child),
    "item": item_assign,
    "slice": slice_assign,
}


@pytest.mark.parametrize("held", ["source", "target"])
@pytest.mark.parametrize("name", MOVES)
def test_a_move_and_an_insert_of_one_element_both_happen(name, held):
    t = Trees()
    move = MOVES[name]
    outcomes = raced(getattr(t, held), lambda: t.third.append(t.child), lambda: move(t))
    assert {k: v[0] for k, v in outcomes.items()} == {"first": "ok", "second": "ok"}, (
        outcomes
    )
    assert t.holders(t.child) in (["target"], ["third"])


@pytest.mark.parametrize("name", MOVES)
def test_an_insert_follows_a_target_another_thread_moves(name):
    t = Trees()
    move = MOVES[name]
    outcomes = raced(t.target, lambda: t.third.append(t.target), lambda: move(t))
    assert {k: v[0] for k, v in outcomes.items()} == {"first": "ok", "second": "ok"}, (
        outcomes
    )
    assert t.holders(t.target) == ["third"]
    assert t.holders(t.child) == ["target"]


# Operations that ask about `child` in `source`, which the other thread may take away first.
ASKS = {
    "remove": (lambda t: t.source.remove(t.child), None),
    "index": (lambda t: t.source.index(t.child), 0),
}


@pytest.mark.parametrize("name", ASKS)
def test_a_question_about_a_moved_child_is_answered_as_after_the_move(name):
    t = Trees()
    ask, found = ASKS[name]
    outcomes = raced(t.source, lambda: t.third.append(t.child), lambda: ask(t))
    assert outcomes["first"][0] == "ok", outcomes
    assert outcomes["second"] in (("ok", found), NOT_A_CHILD), outcomes


def test_membership_of_a_moved_child_answers():
    t = Trees()
    outcomes = raced(
        t.source, lambda: t.third.append(t.child), lambda: t.child in t.source
    )
    assert outcomes["second"] in (("ok", True), ("ok", False)), outcomes


def test_removing_from_a_target_another_thread_moves():
    t = Trees()
    outcomes = raced(
        t.target, lambda: t.third.append(t.target), lambda: t.target.remove(t.old)
    )
    assert {k: v[0] for k, v in outcomes.items()} == {"first": "ok", "second": "ok"}, (
        outcomes
    )
    assert t.old.getparent() is None
