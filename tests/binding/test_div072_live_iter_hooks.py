"""The live element iterators against the arena and the package lock (needs the test-hooks build):
slots really reclaimed between edits, contention on the lock, and pins let go."""

# ruff: noqa: BLE001
from __future__ import annotations

import threading
import time

import pytest
from pptx.oxml import parse_xml as upstream_parse
from rusty_pptx.oxml import parse_xml as native_parse

from tests.binding_support import native
from tests.test_div072_live_iter import random_walk

TREE = "<r><a><b>t1<c>x</c>y</b>tb</a><d>D</d>tail<e/></r>"


def test_random_edits_with_the_arena_swept_between_edits_match_lxml():
    nat = native()
    freed = []

    def sweep(root):
        freed.append(nat._reclaim_element_arena(root))

    got = random_walk(native_parse, 7, sweep)
    assert sum(freed) > 1_000, "nodes must really be reclaimed while the iterators run"
    assert got == random_walk(upstream_parse, 7)


WALKS = {
    "iter": lambda root: root.iter(),
    "itertext": lambda root: root.itertext(),
    "iterfind": lambda root: root.iterfind(".//*"),
}


def _after_sweep(parse, sweep, method):
    root = parse(TREE)
    it = WALKS[method](root)
    seen = [next(it)]
    for child in list(root):
        root.remove(child)
    if sweep is not None:
        sweep(root)
    try:
        seen.extend(it)
    except Exception as exc:
        seen.append(type(exc).__name__)
    return [x if isinstance(x, str) else x.tag for x in seen]


@pytest.mark.parametrize("method", WALKS)
def test_nodes_held_by_a_live_iterator_survive_a_sweep(method):
    nat = native()
    want = _after_sweep(upstream_parse, None, method)
    assert _after_sweep(native_parse, nat._reclaim_element_arena, method) == want


def _detach(root):
    for child in list(root):
        root.remove(child)


def _slots_a_sweep_frees(nat, make, how):
    """Slots freed by a sweep while the iterator is alive after `how`, and by one after it is
    dropped. The walk starts at a child nothing but the iterator refers to."""
    root = native_parse(TREE)
    it = make(root)
    next(it)
    _detach(root)
    if how == "exhaust":
        list(it)
    alive = nat._reclaim_element_arena(root)
    del it
    return alive, nat._reclaim_element_arena(root)


@pytest.mark.parametrize(
    "make",
    [
        lambda root: root[0].itertext(),
        lambda root: root[0].iter(),
        lambda root: root[0].iterfind(".//*"),
    ],
    ids=["itertext", "iter", "iterfind"],
)
def test_an_iterator_lets_go_of_its_pins_on_exhaustion_and_on_drop(make):
    nat = native()
    root = native_parse(TREE)
    _detach(root)
    everything = nat._reclaim_element_arena(root)
    assert everything > 0

    alive, after = _slots_a_sweep_frees(nat, make, "exhaust")
    assert (alive, after) == (everything, 0), (
        "an exhausted iterator still holds its pins"
    )

    alive, after = _slots_a_sweep_frees(nat, make, "drop")
    assert alive < everything, "a live, unfinished iterator must hold its place"
    assert alive + after == everything, "dropping the iterator must release every pin"


BUSY = "generator already executing"
ROWS = "<r>" + "".join(f"<c id='c{i}'>t{i}</c>" for i in range(30)) + "</r>"


def _hold(nat, root, seconds):
    holder = threading.Thread(target=nat._hold_element_package, args=(root, seconds))
    holder.start()
    while not nat._holding():
        time.sleep(0.001)
    return holder


def _step(it, out):
    try:
        item = next(it)
        out.append(item if isinstance(item, str) else item.get("id"))
    except BaseException as exc:
        out.append(f"{type(exc).__name__}: {exc}")


@pytest.mark.parametrize(
    "name,make",
    [
        ("iter", lambda root: root.iter()),
        ("itertext", lambda root: root.itertext()),
        ("iterfind", lambda root: root.iterfind("*")),
    ],
)
def test_two_threads_stepping_one_iterator_neither_deadlock_nor_lose_its_place(
    name, make
):
    nat = native()
    root = native_parse(ROWS)
    want = []
    for item in make(root):
        want.append(item if isinstance(item, str) else item.get("id"))
    it = make(root)
    first = []
    _step(it, first)
    nat._handle_stats_reset()
    holder = _hold(nat, root, 0.6)
    results = []
    stepper = threading.Thread(target=_step, args=(it, results))
    stepper.start()
    while not nat._handle_stats()["contended"]:
        time.sleep(0.001)
    intruder = threading.Thread(target=_step, args=(it, results))
    intruder.start()
    for t in (intruder, stepper, holder):
        t.join(20)
        assert not t.is_alive(), "an iterator step deadlocked"
    rest = []
    for item in it:
        rest.append(item if isinstance(item, str) else item.get("id"))
    assert sorted(r for r in results if BUSY in r) == [f"ValueError: {BUSY}"]
    taken = [r for r in results if BUSY not in r]
    assert first + taken + rest == want


def test_a_walk_that_meets_no_contention_never_waits_for_the_package():
    nat = native()
    root = native_parse(ROWS)
    nat._handle_stats_reset()
    for walk in WALKS.values():
        for _ in walk(root):
            pass
    stats = nat._handle_stats()
    assert (stats["contended"], stats["detached"]) == (0, 0)


STAMP_TREE = "<r><a>at<p>pt<q>Q<s>S</s></q></p>ap</a></r>"


def _stamp_run(parse, gated):
    nat = native() if gated else None
    root = parse(STAMP_TREE)
    into_o, into_z = parse("<o/>"), parse("<z/>")
    a = root[0]
    p, q = a[0], a[0][0]
    it = root.itertext(with_tail=False)
    seen = []
    while not seen or seen[-1] != "Q":
        seen.append(next(it))
    into_o.append(q)
    seen.append(next(it))
    if gated:
        nat._pair_test_seam(1, False)
        nat._gate_arm()
        writer = threading.Thread(target=into_z.append, args=(p,))
        writer.start()
        while not nat._gate_reached():
            time.sleep(0.001)
        opener = threading.Timer(0.3, nat._gate_open)
        opener.start()
    else:
        into_z.append(p)
    try:
        seen.extend(it)
    except Exception as exc:
        seen.append(f"{type(exc).__name__}: {exc}")
    if gated:
        writer.join(20)
        opener.join(20)
        nat._pair_test_seam(0, False)
    return seen, [e.tag for e in root.iter()], [e.tag for e in into_z.iter()]


def test_a_walk_steps_on_while_a_move_of_an_ancestor_is_between_its_count_and_its_change():
    assert _stamp_run(native_parse, gated=True) == _stamp_run(
        upstream_parse, gated=False
    )
