"""The T16 divergence test, and the frozen selectors of the review rounds, now asserting parity:
each runs the same calls on python-pptx 1.0.2, installed beside rusty_pptx in the development
environment."""

from __future__ import annotations

import gc
import inspect
import re
import weakref

import pptx
import pytest
import rusty_pptx

DECK = "tests/corpus/upstream/sld-slides.pptx"


def pair():
    return pptx.Presentation(DECK), rusty_pptx.Presentation(DECK)


def message_of(call):
    with pytest.raises(ValueError) as caught:
        call()
    return re.sub(r"0x[0-9a-f]+", "0x?", str(caught.value))


def shown(p, owner):
    return re.sub(r"0x[0-9a-f]+", "0x?", repr(getattr(p, owner)[0]))


def test_div_090_package_objects_print_the_real_import_root():
    upstream, ours = pair()
    other_upstream, other_ours = pair()
    expected = message_of(lambda: upstream.slides.index(other_upstream.slides[0]))
    actual = message_of(lambda: ours.slides.index(other_ours.slides[0]))
    assert expected == "<pptx.slide.Slide object at 0x?> is not in slide collection"
    assert actual == expected
    for owner in ("slide_layouts", "slide_masters"):
        assert shown(ours, owner) == shown(upstream, owner)


def test_div_091_slide_collection_iterators_are_not_generators():
    upstream, ours = pair()
    sources = (
        ("slides", lambda p: iter(p.slides)),
        ("slide_masters", lambda p: iter(p.slide_masters)),
        ("slide_layouts", lambda p: iter(p.slide_layouts)),
        (
            "cloneable placeholders",
            lambda p: p.slide_layouts[0].iter_cloneable_placeholders(),
        ),
        ("layout placeholders", lambda p: iter(p.slide_layouts[0].placeholders)),
    )
    for label, make in sources:
        assert inspect.isgenerator(make(upstream)), label
        assert not inspect.isgenerator(make(ours)), label
        for name in ("send", "throw", "close"):
            assert callable(getattr(make(ours), name)), (label, name)
        assert type(make(ours)) is not type(make(upstream)), label
        seen = [type(x).__name__ for x in make(upstream)]
        assert [type(x).__name__ for x in make(ours)] == seen, label
        done = make(ours)
        done.close()
        with pytest.raises(StopIteration):
            next(done)


def test_div_092_slide_id_list_hand_members_are_not_on_elements():
    upstream, ours = pair()
    for p in (upstream, ours):
        lst = p.slides._sldIdLst
        assert lst._next_id == 259
        assert callable(lst.add_sldId)
        assert p.slides[0]._element.bg is None


def kept_after_the_last_relationship_is_removed(M):
    class Target:
        pass

    a = M.Presentation()
    part = a.slides.add_slide(a.slide_layouts[6]).part
    target = Target()
    ref = weakref.ref(target)
    rid = part.relate_to(target, "http://example.test/not-a-part")
    del target
    gc.collect()
    while_related = ref() is not None
    part.rels.pop(rid)
    gc.collect()
    after_pop = ref() is not None
    del a, part
    gc.collect()
    return [while_related, after_pop, ref() is not None]


def test_div_092_a_package_keeps_targets_that_are_not_parts():
    assert kept_after_the_last_relationship_is_removed(pptx) == [True, False, False]
    assert kept_after_the_last_relationship_is_removed(rusty_pptx) == [
        True,
        True,
        False,
    ]
