"""Element wrappers are weakly interned per (package key, NodeId) (R25): one wrapper per live
node, collected when unreferenced, no reference cycles."""

from __future__ import annotations

import gc
import weakref

from tests.binding_support import native


def pkg():
    return native()._TestPackage.default()


def test_same_node_gives_the_same_wrapper_while_alive():
    p = pkg()
    root = p.element([])
    assert p.element([]) is root
    assert p.element([0]) is p.element([0])
    assert p.element([0]) is not root
    assert (
        root.tag
        == "{http://schemas.openxmlformats.org/presentationml/2006/main}presentation"
    )


def test_same_path_in_another_package_is_another_wrapper():
    a, b = pkg(), pkg()
    assert a.key != b.key
    assert a.element([]) is not b.element([])
    assert a.element([]).package_key == a.key


def test_dropped_wrapper_is_collected_without_gc():
    p = pkg()
    gc.disable()
    try:
        first = p.element([1])
        tag = first.tag
        ref = weakref.ref(first)
        del first
        assert ref() is None, "the registry kept the wrapper alive"
        assert p.element([1]).tag == tag
    finally:
        gc.enable()


def test_wrapper_keeps_its_package_alive():
    p = pkg()
    root = p.element([])
    del p
    gc.collect()
    assert root.tag.endswith("}presentation")


def test_no_cycles_or_garbage():
    gc.collect()
    gc.set_debug(gc.DEBUG_SAVEALL)
    try:
        p = pkg()
        wrappers = [p.element([i]) for i in range(3)] + [p.element([])]
        refs = [weakref.ref(w) for w in wrappers]
        del wrappers, p
        assert all(r() is None for r in refs)
        assert gc.collect() == 0
        assert gc.garbage == []
    finally:
        gc.set_debug(0)
        gc.garbage.clear()


def test_registry_stays_bounded_under_churn():
    nat = native()
    p = pkg()
    for _ in range(20):
        for i in range(500):
            p.element([i % 4])
            nat._TestPackage.default().element([])
    assert nat._registry_size() < 4096
