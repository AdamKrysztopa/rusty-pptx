"""the shape collections and the value check of shape setters answer from native code,
so two things python-pptx does through Python-level dispatch are not reproduced for subclasses and
for objects whose `repr` is observed. Each test runs the same calls on python-pptx 1.0.2 and on
rusty_pptx."""

from __future__ import annotations

import importlib

import pptx
import pptx.shapes.shapetree as upstream_tree
import rusty_pptx
import rusty_pptx.shapes.shapetree as ours_tree

DECK = "tests/corpus/upstream/shp-shapes.pptx"


def shapes_of(module, lib):
    slide = lib.Presentation(DECK).slides[1]

    class First(module.SlideShapes):
        def _iter_member_elms(self):
            return iter(list(super()._iter_member_elms())[:1])

    return First(slide.shapes._spTree, slide)


def names(items):
    return [shape.name for shape in items]


def hooked(module, lib, hooks):
    slide = lib.Presentation(DECK).slides[1]
    cls = type("Hooked", (module.SlideShapes,), hooks)
    return cls(slide.shapes._spTree, slide)


def test_iteration_follows_a_subclass_override_of_iter_member_elms():
    def first(self):
        return iter(list(super(type(self), self)._iter_member_elms())[:1])

    outcomes = []
    for module, lib in ((upstream_tree, pptx), (ours_tree, rusty_pptx)):
        shapes = hooked(module, lib, {"_iter_member_elms": first})
        outcomes.append((len(shapes), names(shapes), names(list(shapes))))
    assert outcomes[0] == outcomes[1]
    assert len(outcomes[0][1]) == 1


def test_iteration_and_len_follow_a_subclass_override_of_is_member_elm():
    outcomes = []
    for module, lib in ((upstream_tree, pptx), (ours_tree, rusty_pptx)):
        seen = []

        def only_pictures(shape_elm, seen=seen):
            seen.append(shape_elm.tag)
            return shape_elm.tag.endswith("}pic")

        shapes = hooked(module, lib, {"_is_member_elm": staticmethod(only_pictures)})
        outcomes.append((len(shapes), names(shapes), len(seen)))
    assert outcomes[0] == outcomes[1]


def test_an_instance_attribute_overrides_the_hooks_too():
    outcomes = []
    for module, lib in ((upstream_tree, pptx), (ours_tree, rusty_pptx)):
        shapes = hooked(module, lib, {})
        shapes._iter_member_elms = lambda: iter([])
        outcomes.append((len(shapes), list(shapes)))
        shapes = hooked(module, lib, {})
        shapes._is_member_elm = lambda shape_elm: False
        outcomes.append((len(shapes), list(shapes)))
    assert outcomes[0] == outcomes[2]
    assert outcomes[1] == outcomes[3]
    assert outcomes[0] == (0, [])


def test_the_override_runs_when_the_first_item_is_asked_for():
    calls = []
    outcomes = []
    for module, lib in ((upstream_tree, pptx), (ours_tree, rusty_pptx)):
        calls.clear()

        def traced(self, calls=calls):
            calls.append("called")
            return iter([])

        shapes = hooked(module, lib, {"_iter_member_elms": traced})
        iterator = iter(shapes)
        before = list(calls)
        list(iterator)
        outcomes.append((before, list(calls)))
    assert outcomes[0] == outcomes[1] == ([], ["called"])


def test_a_collection_with_no_override_iterates_as_before():
    for module, lib in ((upstream_tree, pptx), (ours_tree, rusty_pptx)):
        shapes = hooked(module, lib, {})
        assert names(shapes) == names(lib.Presentation(DECK).slides[1].shapes)


def test_a_graphic_frame_with_a_chart_reports_it():
    deck = "tests/corpus/upstream/cht-axis-props.pptx"
    frame = next(
        s for s in rusty_pptx.Presentation(deck).slides[0].shapes if s.shape_id == 2
    )
    assert next(
        s for s in pptx.Presentation(deck).slides[0].shapes if s.shape_id == 2
    ).has_chart
    assert frame.has_chart is True
    assert frame.has_table is False


def test_an_int_past_the_digit_limit_in_a_message_is_refused_as_cpython_refuses_it():
    import sys

    def outcome(lib, exponent):
        cls = importlib.import_module(lib.__name__ + ".oxml.shapes.autoshape").CT_Shape
        try:
            cls.new_placeholder_sp(2, "x", 10**exponent, "horz", "full", 0)
        except Exception as exc:  # noqa: BLE001
            return type(exc).__name__, str(exc)
        return "ok", ""

    previous = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(640)
        upstream = {n: outcome(pptx, n) for n in (640, 20000)}
        ours = {n: outcome(rusty_pptx, n) for n in (640, 20000)}
    finally:
        sys.set_int_max_str_digits(previous)
    for n in (640, 20000):
        assert upstream[n][0] == "ValueError"
        assert upstream[n][1].startswith("Exceeds the limit (640")
    assert ours == upstream


def test_the_filtered_walk_reads_the_tree_when_its_first_item_is_asked_for():
    reads = []
    outcomes = []
    for module, lib in ((upstream_tree, pptx), (ours_tree, rusty_pptx)):
        reads.clear()

        class Counted(module.SlideShapes):
            @staticmethod
            def _is_member_elm(shape_elm):
                return True

            @property
            def _spTree(self):
                reads.append(1)
                return self._element

            @_spTree.setter
            def _spTree(self, value):
                pass

        slide = lib.Presentation(DECK).slides[1]
        shapes = Counted(slide.shapes._element, slide)
        reads.clear()
        walk = shapes._iter_member_elms()
        before = len(reads)
        list(walk)
        outcomes.append((before, len(reads)))
    assert outcomes[0] == outcomes[1] == (0, 1)
