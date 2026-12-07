"""T13m: what one walk of deck300's shape trees costs, counted rather than timed."""

from __future__ import annotations

import contextlib
import gc
import io
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest

from tests.binding_support import native
from tests.oracle import images

DECK = Path(__file__).resolve().parents[2] / "bench" / "fixtures" / "deck300.pptx"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
SHAPES = {P + t for t in ("sp", "grpSp", "graphicFrame", "cxnSp", "pic", "contentPart")}


def fixture_counts():
    """(member shapes, shape trees, trees ending in an element that is no shape)."""
    members = trees = tails = 0
    with zipfile.ZipFile(DECK) as deck:
        for name in deck.namelist():
            if not re.fullmatch(r"ppt/slides/slide\d+\.xml", name):
                continue
            root = ElementTree.fromstring(deck.read(name))
            for tree in [
                *root.iter(P + "spTree"),
                *root.iter(P + "grpSp"),
            ]:
                trees += 1
                members += sum(child.tag in SHAPES for child in tree)
                tails += len(tree) > 0 and tree[-1].tag not in SHAPES
    return members, trees, tails


def walk(group_class, shapes, seen):
    for shape in shapes:
        seen.append(shape)
        if isinstance(shape, group_class):
            walk(group_class, shape.shapes, seen)


def test_deck300_walk_structure():
    nat = native()
    from rusty_pptx import Presentation
    from rusty_pptx.shapes.group import GroupShape

    members, trees, tails = fixture_counts()
    assert members > 1_000 and trees > 300
    prs = Presentation(DECK)
    collections = [slide.shapes for slide in prs.slides]
    gc.collect()
    seen: list = []
    nat._handle_stats_reset()
    before = nat._handle_stats()
    for shapes in collections:
        walk(GroupShape, shapes, seen)
    after = nat._handle_stats()
    entries = after["fast"] + after["contended"] - before["fast"] - before["contended"]
    wrappers = after["wrappers"] - before["wrappers"]
    pins = after["pins"] - before["pins"]
    print(
        f"members {members} trees {trees} tails {tails}: "
        f"entries {entries}, wrappers {wrappers}, pins {pins}"
    )
    assert len(seen) == members
    assert entries <= (members + trees) * 101 // 100
    assert wrappers <= members + trees + tails
    assert pins <= members + trees + tails


def one_of_each():
    """A slide holding one member of each class the slide factory answers, and a group holding
    one of each the base factory answers."""
    from rusty_pptx import Presentation
    from rusty_pptx.enum.shapes import MSO_CONNECTOR
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    def fill(shapes):
        shapes.add_textbox(0, 0, 1, 1)
        shapes.add_picture(io.BytesIO(images.png()), 0, 0)
        shapes.add_connector(MSO_CONNECTOR.STRAIGHT, 0, 0, 1, 1)
        shapes.add_group_shape()

    def frame(shapes):
        shapes.add_table(1, 1, 0, 0, 100, 100)

    def placeholder(shape, kind):
        nv_pr = shape._element.xpath("./*[1]/p:nvPr")[0]
        ph = parse_xml(f'<p:ph {nsdecls("p")} type="{kind}"/>')
        nv_pr.insert(0, ph)

    fill(slide.shapes)
    frame(slide.shapes)
    slide.shapes.add_movie(io.BytesIO(b"video"), 0, 0, 1, 1)
    for kind in ("body", "pic", "chart", "tbl"):
        placeholder(slide.shapes.add_textbox(0, 0, 1, 1), kind)
    frame(slide.shapes)
    placeholder(slide.shapes[-1], "obj")
    placeholder(slide.shapes.add_picture(io.BytesIO(images.png()), 0, 0), "pic")
    group = slide.shapes.add_group_shape()
    fill(group.shapes)
    inner = group._element
    inner.append(parse_xml(f"<p:graphicFrame {nsdecls('p')}/>"))
    return slide, group


def test_every_class_is_made_in_the_walk_s_one_entry():
    nat = native()
    slide, group = one_of_each()
    made = set()
    for shapes in (slide.shapes, group.shapes):
        members = len(shapes)
        gc.collect()
        nat._handle_stats_reset()
        # An iterator of the walk: `list(shapes)` would also count the members for `len`.
        walked = list(iter(shapes))
        stats = nat._handle_stats()
        assert stats["fast"] + stats["contended"] == members
        made |= {type(shape).__name__ for shape in walked}
    assert made == {
        "ChartPlaceholder",
        "Connector",
        "GraphicFrame",
        "GroupShape",
        "Movie",
        "Picture",
        "PicturePlaceholder",
        "PlaceholderGraphicFrame",
        "PlaceholderPicture",
        "Shape",
        "SlidePlaceholder",
        "TablePlaceholder",
    }


def frames():
    count, frame = 0, sys._getframe()
    while frame is not None:
        count, frame = count + 1, frame.f_back
    return count


@contextlib.contextmanager
def called_factory(shapes, forced):
    """With `forced`, an instance attribute holding the collection's own factory: the walk
    calls it and the class, as it does for any collection a program changed."""
    if forced:
        shapes._shape_factory = shapes._shape_factory
    try:
        yield
    finally:
        if forced:
            del shapes._shape_factory


def room_for_next(shapes, forced):
    """The fewest spare frames with which the first `next` of a walk succeeds."""
    old = sys.getrecursionlimit()
    with called_factory(shapes, forced):
        for room in range(1, 200):
            walk = iter(shapes)
            try:
                # Before 3.12 a limit under the depth in use is a `RecursionError` too.
                sys.setrecursionlimit(frames() + room)
                next(walk)
                return room
            except RecursionError:
                pass
            finally:
                sys.setrecursionlimit(old)
    raise AssertionError("no room was enough")


def test_a_proxy_made_in_the_walk_costs_the_recursion_a_class_call_costs():
    slide, group = one_of_each()
    for shapes in (slide.shapes, group.shapes):
        for position in range(len(shapes)):
            first = shapes._spTree.xpath(
                "./p:sp|./p:grpSp|./p:graphicFrame|./p:cxnSp|./p:pic"
            )
            if position:
                shapes._spTree.append(first[0])
            kind = type(next(iter(shapes))).__name__
            made = room_for_next(shapes, forced=False)
            called = room_for_next(shapes, forced=True)
            assert made == called, kind


def nested_levels(room, forced):
    """Group levels a recursive walk reaches with `room` spare frames."""
    from rusty_pptx import Presentation

    prs = Presentation()
    top = tree = prs.slides.add_slide(prs.slide_layouts[6]).shapes
    for _ in range(300):
        tree = tree.add_group_shape().shapes
    reached = []

    def walk(shapes):
        with called_factory(shapes, forced):
            for shape in shapes:
                reached.append(1)
                walk(shape.shapes)

    old = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(frames() + room)
        with pytest.raises(RecursionError):
            walk(top)
    finally:
        sys.setrecursionlimit(old)
    return len(reached)


@pytest.mark.parametrize("room", [60, 200])
def test_nested_group_walks_stop_at_the_depth_called_factories_stop(room):
    assert nested_levels(room, forced=False) == nested_levels(room, forced=True)
