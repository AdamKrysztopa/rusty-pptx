"""kit::gc: the reference walk of a class is generated from its fields, so every field that holds a
Python object is visited by `tp_traverse` and let go of by `tp_clear`."""

from __future__ import annotations

import gc
import weakref

import pytest

from tests.binding_support import native

HAVE_GC = 1 << 14


class Thing:
    pass


def referents(holder):
    return {id(x) for x in gc.get_referents(holder)}


def test_every_kind_of_field_is_visited():
    n = native()
    plain, shared, many, left, pair = (Thing() for _ in range(5))
    holder = n._KitHolder(plain, "label")
    holder.set_shared(shared)
    holder.push_many(many)
    holder.set_left(left)
    holder.push_pair(pair, 7)
    seen = referents(holder)
    for value in (plain, shared, many, left, pair):
        assert id(value) in seen
    assert holder.held() == (plain, True, 1, 1, "label")


SLOTS = {
    "plain": lambda n, target: n._KitHolder(target, "x"),
    "shared": lambda n, target: with_slot(n, target, "set_shared"),
    "many": lambda n, target: with_slot(n, target, "push_many"),
    "left of the nested state": lambda n, target: with_slot(n, target, "set_left"),
    "pair of the nested state": lambda n, target: with_slot(n, target, "push_pair", 1),
    "py variant of an enum state": lambda n, target: with_slot(n, target, "set_state"),
}


def with_slot(n, target, method, *extra):
    holder = n._KitHolder(None, "x")
    getattr(holder, method)(target, *extra)
    return holder


@pytest.mark.parametrize("slot", sorted(SLOTS))
def test_a_cycle_through_each_kind_of_field_is_collected(slot):
    n = native()
    gc.collect()
    probe = Thing()
    probe.holder = SLOTS[slot](n, probe)
    ref = weakref.ref(probe)
    del probe
    gc.collect()
    assert ref() is None


def test_a_cycle_through_the_holder_itself_is_collected():
    n = native()
    holder = n._KitHolder(None, "self")
    holder.set_shared(holder)
    ref = weakref.ref(holder)
    del holder
    gc.collect()
    assert ref() is None


def test_every_class_added_through_the_kit_is_gc_tracked_when_the_kit_says_so():
    classes = native()._kit_classes()
    assert len(classes) > 20
    import importlib

    for module, name, tracked in classes:
        cls = getattr(importlib.import_module("rusty_pptx._native"), name, None)
        if cls is None:
            cls = getattr(importlib.import_module(module), name)
        if tracked:
            assert cls.__flags__ & HAVE_GC, (
                f"{module}.{name} is walked but not GC-tracked"
            )


def test_the_fast_diff_classes_walk_exactly_what_they_hold():
    walked = {name: tracked for _, name, tracked in native()._kit_classes()}
    assert walked["FastSlideRef"] is False
    assert walked["FastTextSpan"] is True
    for name in ("FastSlideMove", "FastDeckDiff", "FastShapeChange", "FastTextChange"):
        assert walked[name] is True, name


def test_every_native_class_of_the_package_was_added_through_the_kit():
    n = native()
    added = {name for _, name, _ in n._kit_classes()}
    import inspect

    own = {
        name
        for name, obj in vars(n).items()
        if inspect.isclass(obj)
        and getattr(obj, "__module__", "").startswith("rusty_pptx")
        and not name.startswith("_Test")
    }
    assert own - added == set() or own - added <= {"_ClassSignature"}


CHAIN = r"""
import sys
from rusty_pptx import _native
n = int(sys.argv[1])
node = _native._KitHolder(None, "end")
for _ in range(n):
    child = _native._KitHolder(None, "link")
    child.set_parent(node)
    node = child
del node, child
print("freed")
"""


def test_a_chain_of_300000_holders_is_freed_without_a_crash():
    import os
    import subprocess
    import sys

    done = subprocess.run(
        [sys.executable, "-I", "-c", CHAIN, "300000"],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert (done.returncode, done.stdout.strip()) == (0, "freed"), done.stderr[-300:]


def test_a_chain_of_holders_still_frees_its_members():
    n = native()
    probe = Thing()
    ref = weakref.ref(probe)
    node = n._KitHolder(probe, "end")
    del probe
    for _ in range(50):
        child = n._KitHolder(None, "link")
        child.set_parent(node)
        node = child
    assert ref() is not None
    del node, child
    assert ref() is None


def test_a_shared_arc_is_reported_by_no_holder():
    n = native()
    item = Thing()
    first = n._KitArc(None)
    first.push(item)
    assert id(item) in referents(first)
    second = n._KitArc(first)
    assert id(item) not in referents(first)
    assert id(item) not in referents(second)
    del second
    assert id(item) in referents(first)


def test_a_cycle_through_an_unshared_arc_is_collected():
    n = native()
    gc.collect()
    holder = n._KitArc(None)
    holder.push(holder)
    ref = weakref.ref(holder)
    del holder
    gc.collect()
    assert ref() is None


LOCKED = r"""
import threading, time
from rusty_pptx import _native

class Thing:
    pass

holder = _native._KitHolder(Thing(), "locked")
holder.push_many(Thing())
started = threading.Event()

def hold():
    started.set()
    holder.hold_many(3.0)

thread = threading.Thread(target=hold)
thread.start()
started.wait()
time.sleep(0.2)
begun = time.monotonic()
holder.clear_now()
print("waited %.2f" % (time.monotonic() - begun))
thread.join()
"""


def test_clear_skips_a_locked_mutex():
    import os
    import subprocess
    import sys

    done = subprocess.run(
        [sys.executable, "-I", "-c", LOCKED],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-300:]
    assert float(done.stdout.split()[-1]) < 1.0, done.stdout
