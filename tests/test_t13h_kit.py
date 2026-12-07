"""T13h: pictures and placeholders on the binding kit.

Characterization tests run the same call on python-pptx 1.0.2 and on rusty_pptx and are green before
and after the migration; structural tests check the kit form and are red before it. The file is
plain Python 3.9.
"""

from __future__ import annotations

import gc
import importlib
import inspect
import io
import os
import pathlib
import re
import subprocess
import sys
import weakref

import pptx
import pytest
import rusty_pptx

from tests.oracle import images
from tests.test_t20c_divergences import generator_transcript

LIBS = (pptx, rusty_pptx)
LIB_IDS = ("python-pptx", "rusty_pptx")
BOTH = pytest.mark.parametrize("lib", LIBS, ids=LIB_IDS)
REPO = pathlib.Path(__file__).resolve().parent.parent
PNG = images.png(30, 20)
PLACEHOLDER_CLASSES = (
    "_InheritsDimensions",
    "_BaseSlidePlaceholder",
    "BasePlaceholder",
    "LayoutPlaceholder",
    "MasterPlaceholder",
    "NotesSlidePlaceholder",
    "SlidePlaceholder",
    "ChartPlaceholder",
    "PicturePlaceholder",
    "PlaceholderPicture",
)
NOT_HERE = {
    "insert_chart",
    "_new_chart_graphicFrame",
    "insert_table",
    "_new_placeholder_table",
}
SKIPPED_NAMES = {
    "__module__",
    "__doc__",
    "__dict__",
    "__weakref__",
    "__firstlineno__",
    "__static_attributes__",
    "__abstractmethods__",
    "_abc_impl",
    "__parameters__",
    "__orig_bases__",
    "__annotations__",
    "__qualname__",
    "__slots__",
}
CYCLIC_READS = {
    "pptx": {"60": 17, "200": 64, "300": 97, "1000": 331},
    "rusty_pptx": {"60": 20, "200": 66, "300": 100, "1000": 333},
}

CYCLE_PROBE = """
import os, sys
from importlib import import_module
root = os.environ["ROOT"]
ph = import_module(root + ".shapes.placeholder")
autoshape = import_module(root + ".shapes.autoshape")
calls = []

class Loop(ph._InheritsDimensions, autoshape.Shape):
    @property
    def _base_placeholder(self):
        calls.append(1)
        return self

element = import_module(root + ".oxml").parse_xml(
    '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    "<p:nvSpPr/><p:spPr/></p:sp>"
)
obj = Loop(element, None)
sys.setrecursionlimit(int(os.environ["LIMIT"]))
try:
    obj.height
except RecursionError as error:
    print("RecursionError", error, len(calls))
"""


def module_of(lib, name):
    return importlib.import_module(f"{lib.__name__}.shapes.{name}")


def slide_of(lib, layout=8):
    prs = lib.Presentation()
    return prs, prs.slides.add_slide(prs.slide_layouts[layout])


def kind_of(value):
    if isinstance(value, property):
        return "property-rw" if value.fset else "property-ro"
    if isinstance(value, classmethod):
        return "classmethod"
    if isinstance(value, staticmethod):
        return "staticmethod"
    if inspect.isfunction(value) or type(value).__name__ in (
        "method_descriptor",
        "builtin_function_or_method",
    ):
        return "function"
    if type(value).__name__ == "lazyproperty":
        return "lazyproperty"
    return type(value).__name__


def class_of(lib, name):
    if name in ("_BasePicture", "Picture"):
        return getattr(module_of(lib, "picture"), name)
    return getattr(module_of(lib, "placeholder"), name)


def outcome(call):
    try:
        value = call()
    except Exception as exc:  # noqa: BLE001
        return "raised", type(exc).__name__, str(exc)
    if hasattr(value, "name") and hasattr(value, "placeholder_format"):
        return "shape", value.name
    return "ok", type(value).__name__, value if isinstance(value, (int, str)) else ""


@pytest.mark.parametrize("name", [*PLACEHOLDER_CLASSES, "_BasePicture", "Picture"])
def test_surface_of_each_class_matches_upstream(name):
    ours, theirs = class_of(rusty_pptx, name), class_of(pptx, name)
    upstream = {
        k: kind_of(v)
        for k, v in vars(theirs).items()
        if k not in SKIPPED_NAMES and k not in NOT_HERE
    }
    found = {k: kind_of(v) for k, v in vars(ours).items() if k not in SKIPPED_NAMES}
    lazy_ok = {"line"}
    missing = {
        k: v
        for k, v in upstream.items()
        if found.get(k) != v and not (k in lazy_ok and found.get(k) == "lazyproperty")
    }
    assert not missing
    if name != "Picture" and name != "_BasePicture":
        assert [c.__name__ for c in ours.__bases__] == [
            c.__name__ for c in theirs.__bases__
        ]
        assert [c.__name__ for c in ours.__mro__] == [
            c.__name__ for c in theirs.__mro__
        ]


def test_mixin_members_are_the_ones_the_walk_compares():
    for lib in LIBS:
        ph = module_of(lib, "placeholder")
        mixin = vars(ph._InheritsDimensions)
        assert isinstance(mixin["height"], property)
        for name in (
            "height",
            "left",
            "top",
            "width",
            "_effective_value",
            "_inherited_value",
        ):
            assert inspect.getattr_static(ph.SlidePlaceholder, name) is mixin[name]
            assert inspect.getattr_static(ph.LayoutPlaceholder, name) is mixin[name]


def inherited_and_own_dimensions(lib):
    _prs, slide = slide_of(lib)
    util = importlib.import_module(f"{lib.__name__}.util")
    placeholder = slide.placeholders[1]
    layout_placeholder = placeholder._base_placeholder
    master_placeholder = layout_placeholder._base_placeholder
    names = ("left", "top", "width", "height")
    first = [getattr(placeholder, n) for n in names]
    assert first == [getattr(layout_placeholder, n) for n in names]
    assert {type(v) for v in first} == {util.Emu}
    assert master_placeholder is not None
    assert all(getattr(layout_placeholder, n) is not None for n in names)
    placeholder.height = util.Emu(100)
    return first, [
        (getattr(placeholder, n), type(getattr(placeholder, n)).__name__) for n in names
    ]


def test_inherited_and_own_dimensions():
    ours, theirs = (inherited_and_own_dimensions(lib) for lib in (rusty_pptx, pptx))
    assert ours[0] == theirs[0]
    assert ours[1] == theirs[1]
    assert ours[1][3] == (100, "Emu")


def cyclic_reads(root, limit):
    done = subprocess.run(
        [sys.executable, "-I", "-c", CYCLE_PROBE],
        env={"ROOT": root, "LIMIT": limit, "PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-500:]
    return done.stdout.split()


@pytest.mark.skipif(
    sys.version_info[:2] != (3, 13),
    reason="the counts were measured on CPython 3.13; the frame and C-stack accounting of "
    "other versions words the error differently and counts differently, on python-pptx too",
)
@pytest.mark.parametrize("limit", ["60", "200", "300", "1000"])
@pytest.mark.parametrize("root", ["pptx", "rusty_pptx"])
def test_cyclic_count_is_recorded(root, limit):
    words = cyclic_reads(root, limit)
    assert words[:5] == ["RecursionError", "maximum", "recursion", "depth", "exceeded"]
    assert int(words[5]) == CYCLIC_READS[root][limit]


def iterator_transcript(lib):
    def fresh():
        return slide_of(lib)[1].placeholders

    def names(it):
        return [p.name for p in it]

    out = {}
    phs = fresh()
    out["names"] = names(phs)
    out["len"] = len(phs)
    out["item"] = outcome(lambda: phs[0])
    out["missing"] = outcome(lambda: phs[99])
    out["huge"] = outcome(lambda: phs[10**100])
    out["str_idx"] = outcome(lambda: phs["x"])
    it = iter(fresh())
    out["first"] = next(it).name
    out["rest"] = names(it)
    out["after_end"] = outcome(lambda: next(it))
    out["iter_is_self"] = iter(it) is it
    it2 = iter(fresh())
    out["list"] = names(list(it2))
    out["empty_after_list"] = list(it2)
    return out


def test_placeholder_iterator_base_transcript():
    assert iterator_transcript(rusty_pptx) == iterator_transcript(pptx)


@BOTH
def test_the_iterator_sorts_when_iter_is_called_and_builds_each_shape_when_asked(lib):
    _, slide = slide_of(lib)
    phs = slide.placeholders
    it = iter(phs)
    elements = list(phs._element.iter_ph_elms())
    elements[0].getparent().remove(elements[0])
    assert len(list(it)) == 3


@BOTH
def test_a_failing_shape_factory_ends_the_iterator(lib):
    _, slide = slide_of(lib)
    it = iter(slide.placeholders)
    cls = type(slide.placeholders[0])
    original = cls.__init__

    def failing(self, *args, **kwargs):
        raise KeyError("boom")

    cls.__init__ = failing
    try:
        with pytest.raises(KeyError, match="boom"):
            next(it)
    finally:
        cls.__init__ = original
    with pytest.raises(StopIteration):
        next(it)


@BOTH
def test_picture_surface(lib):
    _prs, slide = slide_of(lib, 6)
    picture = slide.shapes.add_picture(io.BytesIO(PNG), 0, 0)
    seen = {}
    for side in ("crop_left", "crop_right", "crop_top", "crop_bottom"):
        seen[side] = [getattr(picture, side)]
        setattr(picture, side, 0.25)
        seen[side].append(getattr(picture, side))
    assert all(v == [0.0, 0.25] for v in seen.values())
    assert type(picture.image).__name__ == "Image"
    assert picture.shape_type == 13 or picture.shape_type.name == "PICTURE"
    assert picture.auto_shape_type.name == "RECTANGLE"
    assert picture.ln is None


def test_picture_signature_and_get_or_add_ln_errors_match_upstream():
    def run(lib):
        _, slide = slide_of(lib, 6)
        picture = slide.shapes.add_picture(io.BytesIO(PNG), 0, 0)
        base = module_of(lib, "picture")._BasePicture
        return [
            list(inspect.signature(base).parameters),
            list(inspect.signature(base.get_or_add_ln).parameters),
            outcome(lambda: base.get_or_add_ln(picture, self=picture)),
            outcome(lambda: base.get_or_add_ln(picture, 1)),
            outcome(lambda: base.__init__(picture)),
            outcome(lambda: base.__init__(picture, 1, 2, 3)),
        ]

    assert run(rusty_pptx) == run(pptx)


def read(path):
    return (REPO / "python" / "rusty_pptx" / "shapes" / path).read_text("utf-8")


@pytest.mark.parametrize("name", ["placeholder", "picture", "shapetree"])
def test_declaration_modules_hold_no_hand_mechanism(name):
    text = read(f"{name}.py")
    for banned in (
        r"_native\._function",
        r"_NativeMethod",
        r"\binspect\b",
        r"(?<!lazy)property\(",
        r"\bsetattr\(",
        r"\._init\b",
    ):
        if name == "shapetree" and banned == r"(?<!lazy)property\(":
            continue
        found = re.findall(banned, text)
        assert not found, (name, banned)


def test_retired_native_names_are_gone():
    native = rusty_pptx._native
    retired = {"_slide_placeholders_item", "_slide_placeholders_iter"}
    left = [
        n
        for n in dir(native)
        if n.startswith(("_ph_", "_base_placeholder_"))
        or n.endswith("_ph_base_placeholder")
        or n in retired
    ]
    assert left == []
    base = module_of(rusty_pptx, "picture")._BasePicture
    assert not hasattr(base, "_init")
    assert not [n for n in vars(base) if n.startswith("_set_crop")]
    assert not hasattr(module_of(rusty_pptx, "picture").Picture, "_set_auto_shape_type")


def test_the_placeholder_iterator_is_a_kit_generator():
    iterator = iter(slide_of(rusty_pptx)[1].placeholders)
    for name in ("close", "send", "throw"):
        assert callable(getattr(iterator, name, None)), name


CYCLE_THROUGH_ITERATOR = """
import gc, weakref
import rusty_pptx
prs = rusty_pptx.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[8])
phs = slide.placeholders
it = iter(phs)
next(it)
phs.keep = it
refs = [weakref.ref(it), weakref.ref(phs), weakref.ref(prs.part.package)]
kept = it if KEEP else None
del it, phs, slide, prs
gc.collect()
print([r() is None for r in refs])
"""


def collected_through_the_iterator(keep):
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            CYCLE_THROUGH_ITERATOR.replace("KEEP", repr(keep)),
        ],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_a_cycle_through_a_suspended_placeholder_iterator_is_collected():
    assert collected_through_the_iterator(False) == "[True, True, True]"


def test_the_cycle_probe_sees_a_live_iterator():
    assert collected_through_the_iterator(True) == "[False, False, False]"


@BOTH
def test_a_picture_placeholder_cycle_through_the_replaced_proxy_is_collected(lib):
    prs, slide = slide_of(lib)
    inserted = slide.placeholders[1].insert_picture(io.BytesIO(PNG))
    inserted.keep = inserted
    ref = weakref.ref(inserted)
    del prs, slide, inserted
    gc.collect()
    assert ref() is None


def test_a_name_that_is_not_a_string_is_worded_by_the_interpreter():
    def run(lib):
        _, slide = slide_of(lib)
        placeholder = slide.placeholders[1]
        return [
            outcome(lambda: placeholder._effective_value(1)),
            outcome(lambda: placeholder._effective_value(None)),
            outcome(lambda: placeholder._inherited_value(1)),
            outcome(lambda: placeholder._inherited_value(b"left")),
            outcome(lambda: placeholder._effective_value("no_such_name")),
            outcome(lambda: placeholder._inherited_value("no_such_name")),
        ]

    assert run(rusty_pptx) == run(pptx)


def test_the_placeholder_iterator_words_a_bare_send_as_a_generator_does():
    assert generator_transcript("rusty_pptx", True) == generator_transcript(
        "pptx", True
    )


def test_the_picture_line_getter_is_upstreams_callable():
    def run(lib):
        _, slide = slide_of(lib, 6)
        picture = slide.shapes.add_picture(io.BytesIO(PNG), 0, 0)
        fget = module_of(lib, "picture")._BasePicture.line._fget
        return [
            str(inspect.signature(fget)),
            re.sub(r"0x[0-9a-f]+", "ADDR", repr(fget)),
            outcome(lambda: type(fget(self=picture)).__name__),
        ]

    assert run(rusty_pptx) == run(pptx)


def element_outcome(call):
    """`outcome` with an oxml element named as one, not by class: DIV-073 (one element class)."""
    result = outcome(call)
    return ("element",) if result[:1] == ("ok",) and hasattr(call(), "xml") else result


def picture_callables(lib):
    _, slide = slide_of(lib, 6)
    picture = slide.shapes.add_picture(io.BytesIO(PNG), 0, 0)
    base = module_of(lib, "picture")._BasePicture
    crop = base.crop_left
    return [
        str(inspect.signature(crop.fget)),
        str(inspect.signature(crop.fset)),
        crop.fset.__name__,
        outcome(lambda: crop.fget(self=picture)),
        outcome(lambda: crop.fset(self=picture, value=0.5)),
        element_outcome(lambda: base.get_or_add_ln(self=picture)),
        outcome(
            lambda: module_of(lib, "picture").Picture.shape_type.fget(self=picture)
        ),
    ]


def test_native_picture_callables_are_upstreams():
    theirs = picture_callables(pptx)
    assert theirs[:3] == [
        "(self) -> 'float'",
        "(self, value: 'float')",
        "crop_left",
    ]
    assert [kind[0] for kind in theirs[3:]] == ["ok", "ok", "element", "ok"]
    assert picture_callables(rusty_pptx) == theirs


def keyword_control(lib):
    def run(call):
        it = iter(slide_of(lib)[1].placeholders)
        return [outcome(lambda: call(it)), outcome(lambda: next(it))]

    return [
        run(lambda it: it.send(value=None)),
        run(lambda it: it.throw(typ=ValueError("x"))),
        run(lambda it: it.throw(ValueError, val=None)),
    ]


def test_the_placeholder_iterator_refuses_keywords_in_send_and_throw():
    theirs = keyword_control(pptx)
    assert [steps[0][:2] for steps in theirs] == [("raised", "TypeError")] * 3
    assert [steps[1] for steps in theirs] == [("shape", "Title 1")] * 3
    assert keyword_control(rusty_pptx) == theirs


def test_a_bare_mixin_has_the_repr_object_gives_under_upstreams_module():
    def run(lib):
        mixin = module_of(lib, "placeholder")._InheritsDimensions
        return re.sub(r"0x[0-9a-f]+", "ADDR", repr(mixin()))

    assert (
        run(rusty_pptx)
        == run(pptx)
        == ("<pptx.shapes.placeholder._InheritsDimensions object at ADDR>")
    )
