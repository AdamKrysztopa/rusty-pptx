"""Pictures and placeholders: class structure, re-entrancy, threads and reference cycles. Every
behavioural assertion runs on python-pptx 1.0.2 as well, so the two sides are compared and a fact
is not merely believed."""

from __future__ import annotations

import gc
import io
import os
import subprocess
import sys
import threading
import weakref
from importlib import import_module

import pptx
import pptx.shapes.picture as upstream_picture
import pptx.shapes.placeholder as upstream_ph
import pytest
import rusty_pptx
import rusty_pptx.shapes.picture as ours_picture
import rusty_pptx.shapes.placeholder as ours_ph

from tests.oracle import images


def worded(message):
    """CPython names a function by its qualified name in these errors from 3.10 on."""
    if sys.version_info >= (3, 10):
        return message
    return message.split(".", 1)[1]


LIBS = pytest.mark.parametrize(
    ("lib", "ph", "picture"),
    [
        pytest.param(pptx, upstream_ph, upstream_picture, id="python-pptx"),
        pytest.param(rusty_pptx, ours_ph, ours_picture, id="rusty_pptx"),
    ],
)
PNG = images.png(30, 20)
NAMES = (
    "_InheritsDimensions",
    "_BaseSlidePlaceholder",
    "BasePlaceholder",
    "LayoutPlaceholder",
    "MasterPlaceholder",
    "NotesSlidePlaceholder",
    "SlidePlaceholder",
    "ChartPlaceholder",
    "PicturePlaceholder",
    "TablePlaceholder",
    "PlaceholderGraphicFrame",
    "PlaceholderPicture",
)


def test_the_placeholder_classes_have_upstream_s_bases_and_mro():
    for name in NAMES:
        theirs = getattr(upstream_ph, name)
        ours = getattr(ours_ph, name)
        assert [c.__name__ for c in ours.__bases__] == [
            c.__name__ for c in theirs.__bases__
        ], name
        assert [c.__name__ for c in ours.__mro__] == [
            c.__name__ for c in theirs.__mro__
        ], name


def test_picture_classes_have_upstream_s_bases():
    for name in ("_BasePicture", "Picture", "Movie"):
        theirs = getattr(upstream_picture, name)
        ours = getattr(ours_picture, name)
        assert [c.__name__ for c in ours.__mro__] == [
            c.__name__ for c in theirs.__mro__
        ]


@LIBS
def test_a_reading_that_adds_shapes_during_add_picture_gives_the_same_ids(
    lib, ph, picture
):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    class Reentrant(io.BytesIO):
        def read(self, *args):
            slide.shapes.add_textbox(0, 0, 10, 10)
            return super().read(*args)

    shape = slide.shapes.add_picture(Reentrant(PNG), 1, 2)
    assert [(s.shape_id, s.name) for s in slide.shapes] == [
        (2, "TextBox 1"),
        (3, "Picture 2"),
    ]
    assert shape.shape_id == 3


@LIBS
def test_pictures_added_from_two_threads_to_two_decks_do_not_deadlock(lib, ph, picture):
    results = []

    def work():
        prs = lib.Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        for i in range(20):
            slide.shapes.add_picture(io.BytesIO(PNG), i, i)
        results.append(len(slide.shapes))

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in threads)
    assert results == [20] * 4


@LIBS
def test_a_dropped_picture_and_its_deck_are_collected(lib, ph, picture):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[8])
    pic = slide.shapes.add_picture(io.BytesIO(PNG), 0, 0)
    inserted = slide.placeholders[1].insert_picture(io.BytesIO(PNG))
    refs = [weakref.ref(pic), weakref.ref(inserted), weakref.ref(prs.part.package)]
    del prs, slide, pic, inserted
    gc.collect()
    assert [r() for r in refs] == [None, None, None]


@LIBS
def test_the_replaced_placeholder_proxy_loses_its_element_and_keeps_its_class(
    lib, ph, picture
):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[8])
    original = slide.placeholders[1]
    alias = original
    returned = original.insert_picture(io.BytesIO(PNG))
    assert alias is original
    assert original._element is None
    assert type(original).__name__ == "PicturePlaceholder"
    assert type(returned).__name__ == "PlaceholderPicture"
    with pytest.raises(
        AttributeError, match="'NoneType' object has no attribute 'shape_name'"
    ):
        original.name  # noqa: B018


@LIBS
def test_a_float_subclass_with_its_own_comparison_is_cropped_as_upstream_does(
    lib, ph, picture
):
    class Weird(float):
        def __truediv__(self, other):
            return Weird(float(self) / other)

        def __lt__(self, other):
            return False

        def __gt__(self, other):
            return False

    CT_Picture = import_module(f"{lib.__name__}.oxml.shapes.picture").CT_Picture
    element = CT_Picture.new_pic(1, "n", "d", "rId1", 0, 0, 1, 1)
    assert element._fill_cropping((3, 2), (Weird(1.0), 2)) == (0.0, 0.0, 0.0, 0.0)


SIGNAL_PROBE = """
import os, sys
from importlib import import_module
root = os.environ["ROOT"]
ph = import_module(root + ".shapes.placeholder")
sh = import_module(root + ".shapes.autoshape")
ox = import_module(root + ".oxml")

class Loop(ph._InheritsDimensions, sh.Shape):
    _base_placeholder = property(lambda self: self)

element = ox.parse_xml(
    '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    '<p:nvSpPr/><p:spPr/></p:sp>'
)
obj = Loop(element, None)
if os.environ.get("LIMIT"):
    sys.setrecursionlimit(int(os.environ["LIMIT"]))
try:
    obj.height
except RecursionError as error:
    print("RecursionError", error)
"""


def cyclic(root, limit):
    done = subprocess.run(
        [sys.executable, "-I", "-c", SIGNAL_PROBE],
        env={"ROOT": root, "LIMIT": limit, "PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-500:]
    return done.stdout.strip()


@pytest.mark.parametrize("limit", ["60", "300", "8000", ""])
def test_cyclic_inheritance_raises_recursion_error(limit):
    ours = cyclic("rusty_pptx", limit)
    upstream = cyclic("pptx", limit)
    if sys.version_info < (3, 12):
        # The unit that overflows is a frame or a C call (words it "while calling a Python object")
        # according to where the limit falls in upstream's lap, which a native walk does not repeat.
        suffix = " while calling a Python object"
        ours, upstream = ours.removesuffix(suffix), upstream.removesuffix(suffix)
    assert ours == upstream == "RecursionError maximum recursion depth exceeded"


@LIBS
def test_unbound_insert_picture_accepts_self_keyword(lib, ph, picture):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[8])
    placeholder = slide.placeholders[1]
    made = ph.PicturePlaceholder.insert_picture(
        self=placeholder, image_file=io.BytesIO(PNG)
    )
    assert type(made).__name__ == "PlaceholderPicture"


@LIBS
@pytest.mark.parametrize(
    "name", ["insert_picture", "_new_placeholder_pic", "_get_or_add_image"]
)
def test_picture_placeholder_methods_word_their_argument_errors_as_upstream(
    lib, ph, picture, name
):
    method = getattr(ph.PicturePlaceholder, name)
    with pytest.raises(TypeError) as missing:
        method()
    with pytest.raises(TypeError) as extra:
        method(None, None, None)
    assert [str(missing.value), str(extra.value)] == [
        worded(
            f"PicturePlaceholder.{name}() missing 2 required positional arguments: 'self' and 'image_file'"
        ),
        worded(
            f"PicturePlaceholder.{name}() takes 2 positional arguments but 3 were given"
        ),
    ]


@LIBS
def test_bare_mixin_rejects_constructor_arguments(lib, ph, picture):
    for args, kwargs in (((1,), {}), ((), {"a": 1})):
        with pytest.raises(
            TypeError, match="_InheritsDimensions\\(\\) takes no arguments"
        ):
            ph._InheritsDimensions(*args, **kwargs)

    class Own(ph._InheritsDimensions):
        def __init__(self, value):
            self.value = value

    assert Own(3).value == 3


@LIBS
def test_exhausted_placeholder_iterator_releases_collection(lib, ph, picture):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[8])
    placeholders = slide.placeholders
    ref = weakref.ref(placeholders)
    iterator = iter(placeholders)
    list(iterator)
    del placeholders, slide, prs
    gc.collect()
    assert ref() is None


@LIBS
def test_placeholder_methods_iterator_and_mixin_are_what_upstream_has(lib, ph, picture):
    import inspect

    for cls, name in (
        (ph.PicturePlaceholder, "insert_picture"),
        (ph.PicturePlaceholder, "_new_placeholder_pic"),
        (ph.PicturePlaceholder, "_get_or_add_image"),
        (ph._BaseSlidePlaceholder, "_replace_placeholder_with"),
        (ph._InheritsDimensions, "_effective_value"),
        (ph._InheritsDimensions, "_inherited_value"),
    ):
        assert inspect.isfunction(cls.__dict__[name]), (cls, name)
    bare = ph._InheritsDimensions()
    bare.anything = 1
    assert bare.__dict__ == {"anything": 1}
    assert weakref.ref(bare)() is bare


@LIBS
def test_slide_placeholders_getitem_words_its_argument_errors_as_upstream(
    lib, ph, picture
):
    prs = lib.Presentation()
    placeholders = prs.slides.add_slide(prs.slide_layouts[8]).placeholders
    messages = []
    for args in ((), (1, 2)):
        with pytest.raises(TypeError) as error:
            placeholders.__getitem__(*args)
        messages.append(str(error.value))
    assert messages == [
        worded(
            "SlidePlaceholders.__getitem__() missing 1 required positional argument: 'idx'"
        ),
        worded(
            "SlidePlaceholders.__getitem__() takes 2 positional arguments but 3 were given"
        ),
    ]
    assert type(placeholders).__getitem__.__name__ == "__getitem__"
    with pytest.raises(TypeError) as error:
        prs.slides[0].shapes._add_pic_from_image_part(1, 2, 3, 4, 5, 6, 7)
    assert str(error.value) == worded(
        "_BaseGroupShapes._add_pic_from_image_part() takes 7 positional arguments but 8 were given"
    )


@LIBS
def test_placeholder_iterator_refuses_reentry_and_ends_after_an_error(lib, ph, picture):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[8])
    cls = type(slide.placeholders[0])
    original = cls.__init__
    seen = []

    def hooked(self, *args, **kwargs):
        original(self, *args, **kwargs)
        if not seen:
            seen.append(1)
            try:
                next(iterator)
            except ValueError as error:
                seen.append(str(error))

    iterator = iter(slide.placeholders)
    cls.__init__ = hooked
    try:
        first = next(iterator)
    finally:
        del cls.__init__
    assert seen == [1, "generator already executing"]
    assert first is not None
    broken = iter(slide.placeholders)

    def failing(self, *args, **kwargs):
        raise RuntimeError("boom")

    cls.__init__ = failing
    try:
        with pytest.raises(RuntimeError, match="boom"):
            next(broken)
    finally:
        del cls.__init__
    with pytest.raises(StopIteration):
        next(broken)
    assert iter(broken) is broken


@LIBS
def test_placeholder_iterator_resolves_each_item_when_asked_for(lib, ph, picture):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[8])
    iterator = iter(slide.placeholders)
    first = next(iterator)
    slide.shapes.add_textbox(0, 0, 1, 1)
    rest = list(iterator)
    assert [first.placeholder_format.idx] + [
        p.placeholder_format.idx for p in rest
    ] == [0, 1, 2]
    with pytest.raises(StopIteration):
        next(iterator)
