"""Removed elements are freed once no running call can hold their package's nodes, and never
while something can still reach them (T33a-F5). Counts come from the arena itself
(`_arena_nodes`)."""

from __future__ import annotations

import gc
import json
import os
import subprocess
import sys
import threading

import pytest
import rusty_pptx

from tests.binding_support import native

CYCLES = 4000
BOUND = 20_000
"""Nodes the slide may hold after the churn: a textbox is about ten, so keeping every removed
one would pass 40,000, and a sweep leaves at most the 8,192 that trigger it plus the slide."""


needs_fork = pytest.mark.skipif(not hasattr(os, "fork"), reason="no fork here")


def oxml():
    from rusty_pptx import oxml

    return oxml


def deck():
    prs = rusty_pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    return prs, slide


def churn(slide, cycles: int = CYCLES) -> None:
    for number in range(cycles):
        box = slide.shapes.add_textbox(0, 0, 100, 100)
        box.text_frame.text = f"cycle {number}"
        box.element.getparent().remove(box.element)


def nodes(slide) -> int:
    return native()._arena_nodes(slide.element)


def test_removed_shapes_are_freed():
    _, slide = deck()
    churn(slide)
    assert nodes(slide) < BOUND


def test_replaced_text_is_freed():
    _, slide = deck()
    frame = slide.shapes.add_textbox(0, 0, 100, 100).text_frame
    for number in range(20_000):
        frame.text = f"cycle {number}"
    assert nodes(slide) < BOUND


def test_a_removed_shape_answers_while_it_is_held():
    _, slide = deck()
    box = slide.shapes.add_textbox(1, 2, 3, 4)
    box.text_frame.text = "kept\nsecond"
    frame = box.text_frame
    run = frame.paragraphs[1].runs[0]
    walk = box.element.iter()
    first = next(walk)
    unwalked = list(box.element.itertext())[1:]
    texts = box.element.itertext()
    next(texts)
    box.element.getparent().remove(box.element)
    before = box.element.xml
    del box, first
    gc.collect()
    churn(slide)
    assert nodes(slide) < BOUND
    assert run.text == "second"
    assert frame.text == "kept\nsecond"
    assert list(texts) == unwalked
    held = next(walk)
    root = held
    while root.getparent() is not None:
        root = root.getparent()
    assert root.xml == before


def test_one_held_leaf_keeps_its_whole_removed_tree():
    _, slide = deck()
    box = slide.shapes.add_textbox(0, 0, 100, 100)
    box.text_frame.text = "leaf"
    leaf = box.element.xpath(".//a:t")[0]
    box.element.getparent().remove(box.element)
    del box
    gc.collect()
    churn(slide)
    chain = [leaf]
    while chain[-1].getparent() is not None:
        chain.append(chain[-1].getparent())
    assert [e.tag.rpartition("}")[2] for e in chain] == [
        "t",
        "r",
        "p",
        "txBody",
        "sp",
    ]


def test_dropping_the_last_proxy_lets_the_tree_go():
    _, slide = deck()
    held = []
    for _ in range(1500):
        box = slide.shapes.add_textbox(0, 0, 100, 100)
        box.element.getparent().remove(box.element)
        held.append(box)
    assert nodes(slide) > 10_000
    del held, box
    gc.collect()
    churn(slide)
    assert nodes(slide) < BOUND


def test_nothing_is_freed_while_a_native_entry_runs():
    """A tag filter is iterated inside the call, so the churn runs under a native frame."""
    _, slide = deck()
    seen = []

    def tags():
        churn(slide, 3000)
        seen.append(nodes(slide))
        yield "{*}sp"

    list(slide.element.iter(tags()))
    assert seen[0] > 25_000
    assert nodes(slide) < BOUND


WIDE = 9000
"""Children of the trees below, all freed by one sweep: the review's own count."""


def wide_tree():
    """A package of its own: a root with `WIDE` children."""
    return oxml().parse_xml(b"<r>" + b'<x a="value" b="other"/>' * WIDE + b"</r>")


def emptied(root) -> int:
    """The nodes `root`'s document holds once its children are removed."""
    del root[:]
    return native()._arena_nodes(root)


def element(tag: str = "q"):
    return oxml().parse_xml(f"<{tag}/>".encode())


class Blocked:
    """A thread inside a library call: `call` is given a generator that runs `entered` code,
    then waits, so the call it feeds stays on the thread's stack."""

    def __init__(self, call, before=lambda: None, items=()):
        self.inside, self.leave = threading.Event(), threading.Event()
        self.failed = []

        def feed():
            yield from items
            before()
            self.inside.set()
            assert self.leave.wait(60)

        def run():
            try:
                call(feed())
            except BaseException as exc:  # noqa: BLE001
                self.failed.append(exc)
                self.inside.set()

        self.thread = threading.Thread(target=run)

    def __enter__(self):
        self.thread.start()
        assert self.inside.wait(60)
        assert self.failed == []
        return self

    def __exit__(self, *exc):
        self.leave.set()
        self.thread.join(60)
        assert not self.thread.is_alive() and self.failed == []


def holding(package_root, *more):
    """A thread inside `package_root.extend`, which has moved an element into that package."""
    return Blocked(package_root.extend, *more, items=[element()])


def test_a_blocked_callback_does_not_stop_another_packages_reclamation():
    """The review's case: a thread inside a tag filter that never touched the tree."""
    other = element("r")
    with Blocked(lambda tags: list(other.iter(tags))):
        assert emptied(wide_tree()) == 1


def test_a_blocked_call_on_one_package_does_not_stop_another():
    held = wide_tree()
    with holding(held):
        assert emptied(wide_tree()) == 1


def test_a_blocked_call_keeps_its_own_packages_nodes_until_it_returns():
    held = wide_tree()
    kept = held[7]
    with holding(held):
        assert emptied(held) > WIDE
        assert kept.get("a") == "value"
    # The root, the held child and the element the blocked call was given, still referenced.
    assert native()._arena_nodes(held) == 3
    assert kept.get("b") == "other" and kept.getparent() is None


def test_a_call_that_reenters_its_own_package_keeps_its_nodes():
    root = wide_tree()
    kept = root[3]
    seen = []

    def feed():
        yield element()
        seen.append(emptied(root))
        seen.append(kept.get("a"))
        yield element("s")

    root.extend(feed())
    assert seen == [pytest.approx(WIDE + 2, abs=1), "value"]
    assert [e.tag for e in root] == ["s"]
    assert native()._arena_nodes(root) == 3


def test_a_nested_call_leaves_the_outer_calls_packages_alone():
    """Many packages opened and emptied inside one call are all freed when it returns."""
    outer = element("r")
    inner = []

    def feed():
        yield element()
        for _ in range(12):
            tree = wide_tree()
            inner.append(tree)
            assert emptied(tree) > WIDE
        yield element("s")

    outer.extend(feed())
    assert [native()._arena_nodes(tree) for tree in inner] == [1] * 12


def test_a_call_holding_more_packages_than_are_tracked_holds_them_all():
    outer = element("r")
    many = [element("r") for _ in range(12)]

    def touch():
        for tree in many:
            len(tree)

    other = wide_tree()
    with holding(outer, touch):
        assert emptied(other) > WIDE
    assert native()._arena_nodes(other) == 1


@pytest.mark.parametrize("route", ["pins", "read", "plain", "detached", "pair"])
def test_ids_a_call_holds_survive_another_threads_removals(route):
    """Raw ids, by every way a call can come by one, with nothing pinning their nodes."""
    root, other = wide_tree(), element("r")
    held = list(root)

    def during():
        def remove():
            del root[:]

        worker = threading.Thread(target=remove)
        worker.start()
        worker.join(60)

    assert native()._ids_across_a_call(root, held, other, route, during) == WIDE
    assert held == []
    assert emptied(root) == 1


FORKED = """
import json, os, sys, threading
from rusty_pptx import _native
from rusty_pptx.oxml import parse_xml

WIDE = 9000
BIG = b"<r>" + b'<x a="value" b="other"/>' * WIDE + b"</r>"

def emptied(root):
    del root[:]
    return _native._arena_nodes(root)

def report(**facts):
    os.write(1, (json.dumps(facts) + "\\n").encode())

inside, leave = threading.Event(), threading.Event()
other = parse_xml(b"<r/>")

def tags():
    inside.set()
    assert leave.wait(60)
    yield "{*}x"

worker = threading.Thread(target=lambda: list(other.iter(tags())))
worker.start()
assert inside.wait(60)

def wait(child):
    _, status = os.waitpid(child, 0)
    report(child_status=os.waitstatus_to_exitcode(status))
    leave.set()
    worker.join(60)
    report(parent_after_join=emptied(parse_xml(BIG)))
"""

FORK_BESIDE = """
child = os.fork()
if child == 0:
    report(child_freed=emptied(parse_xml(BIG)))
    os._exit(0)
wait(child)
"""

FORK_INSIDE = """
held = parse_xml(BIG)
kept = held[5]
fresh = []

def feed():
    global child
    yield parse_xml(b"<q/>")
    child = os.fork()
    if child == 0:
        tree = parse_xml(BIG)
        fresh.append(tree)
        report(inside_held=emptied(held), inside_fresh=emptied(tree), kept=kept.get("a"))
    yield parse_xml(b"<s/>")

child = None
held.extend(feed())
if child == 0:
    report(
        after_held=_native._arena_nodes(held),
        after_fresh=_native._arena_nodes(fresh[0]),
        kept=[kept.get("b"), kept.getparent() is None, [e.tag for e in held]],
        later=emptied(parse_xml(BIG)),
    )
    os._exit(0)
wait(child)
"""


def forked(body: str) -> dict:
    """The facts a script that forks reports, from parent and child; a hang fails it."""
    done = subprocess.run(
        [sys.executable, "-W", "ignore::DeprecationWarning", "-I", "-c", FORKED + body],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    facts = {}
    for line in done.stdout.splitlines():
        facts.update(json.loads(line))
    return facts


@needs_fork
def test_a_child_forked_beside_a_blocked_call_reclaims():
    assert forked(FORK_BESIDE) == {
        "child_freed": 1,
        "child_status": 0,
        "parent_after_join": 1,
    }


@needs_fork
def test_a_child_forked_inside_its_own_call_keeps_that_calls_nodes():
    facts = forked(FORK_INSIDE)
    assert facts.pop("inside_held") > 9000 and facts.pop("inside_fresh") > 9000
    assert facts == {
        # The root, the held child and the element appended after the removal.
        "after_held": 3,
        "after_fresh": 1,
        "kept": ["other", True, ["s"]],
        "later": 1,
        "child_status": 0,
        "parent_after_join": 1,
    }


def test_a_call_that_raises_does_not_hold_reclamation_off():
    _, slide = deck()
    for _ in range(100):
        with pytest.raises(ValueError):
            slide.element.iter("{unclosed")
    churn(slide)
    assert nodes(slide) < BOUND
