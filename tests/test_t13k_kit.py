"""T13k: actions and notes (T29) on the binding kit.

Characterization tests run the same call on python-pptx 1.0.2 and on rusty_pptx and are green before
and after the migration; structural tests check the kit form and are red before it. The file is
plain Python 3.9.
"""

from __future__ import annotations

import ast
import gc
import os
import pathlib
import re
import subprocess
import sys
import weakref

import pptx
import pytest
import rusty_pptx

LIBS = (pptx, rusty_pptx)
LIB_IDS = ("python-pptx", "rusty_pptx")
BOTH = pytest.mark.parametrize("lib", LIBS, ids=LIB_IDS)
REPO = pathlib.Path(__file__).resolve().parent.parent
PY = REPO / "python" / "rusty_pptx"

SHARED_RUST = ("slide.rs", "slide_parts.rs", "presentation.rs", "oxml_slide.rs")
OWN_RUST = ("action.rs", "notes.rs")
T29_MEMBERS = (
    "ActionSetting",
    "Hyperlink.address",
    "NotesSlide",
    "NotesMaster",
    "Slide.has_notes_slide",
    "Slide.notes_slide",
    "SlidePart.has_notes_slide",
    "SlidePart._add_notes_slide_part",
    "Presentation.notes_master",
)
T29_MEMBER_RE = re.compile(
    r"(?<!\w)(?:" + "|".join(re.escape(member) for member in T29_MEMBERS) + ")"
)
T29_SOURCE_WORDS = re.compile(
    r"notes_slide|notes_master|NotesSlide|NotesMaster|ct_notes_|_add_notes_slide_part"
)


def outcome(call):
    try:
        value = call()
    except Exception as exc:  # noqa: BLE001
        return "raised", type(exc).__name__, str(exc)
    return "ok", type(value).__name__


def deck(lib):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    return prs, slide, slide.shapes.add_textbox(0, 0, 100, 100)


def check_bindings_lines():
    done = subprocess.run(
        [sys.executable, "-I", str(REPO / "scripts" / "check_bindings.py")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=120,
        cwd=REPO,
        check=False,
    )
    return [line for line in done.stdout.splitlines() if line.strip()]


def own_check_bindings_lines():
    named = []
    for line in check_bindings_lines():
        path, _, rest = line.partition(":")
        name = pathlib.PurePosixPath(path).name
        if name in OWN_RUST or path == "python/rusty_pptx/action.py":
            named.append(line)
        elif name in SHARED_RUST:
            number = rest.split(":", 1)[0]
            source = (REPO / "crates" / "rusty-pptx-py" / "src" / name).read_text(
                "utf-8"
            )
            if number.isdigit() and T29_SOURCE_WORDS.search(
                source.splitlines()[int(number) - 1]
            ):
                named.append(line)
        elif path.startswith("python/rusty_pptx/") and T29_MEMBER_RE.search(rest):
            named.append(line)
    return named


def test_no_check_bindings_line_names_an_action_or_notes_file():
    assert own_check_bindings_lines() == []


def property_calls(path):
    tree = ast.parse((PY / path).read_text("utf-8"))
    found = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "property"
        ):
            found.append(ast.unparse(node.targets[0]))
    return found


def test_python_holds_no_property_line_for_a_notes_or_action_member():
    members = {
        "action.py": {
            "ActionSetting.action",
            "ActionSetting.target_slide",
            "Hyperlink.address",
        },
        "slide.py": {
            "Slide.has_notes_slide",
            "Slide.notes_slide",
            "NotesSlide.notes_placeholder",
            "NotesSlide.notes_text_frame",
        },
        "parts/slide.py": {"SlidePart.has_notes_slide"},
        "presentation.py": {"Presentation.notes_master"},
    }
    left = {
        path: sorted(names & set(property_calls(path)))
        for path, names in members.items()
    }
    assert {path: found for path, found in left.items() if found} == {}
    text = (PY / "action.py").read_text("utf-8")
    for banned in ("__init__", "__signature__", "inspect"):
        assert banned not in text, banned


ARGUMENT_ERRORS = (
    ("create_default()", lambda m: m.NotesMasterPart.create_default()),
    ("create_default(1, 2)", lambda m: m.NotesMasterPart.create_default(1, 2)),
    ("create_default(pkg=1)", lambda m: m.NotesMasterPart.create_default(pkg=1)),
    ("_new()", lambda m: m.NotesMasterPart._new()),
    ("_new_theme_part()", lambda m: m.NotesMasterPart._new_theme_part()),
    ("new()", lambda m: m.NotesSlidePart.new()),
    ("new(1)", lambda m: m.NotesSlidePart.new(1)),
    ("new(1, 2, 3)", lambda m: m.NotesSlidePart.new(1, 2, 3)),
    ("new(1, slide_part=2, x=3)", lambda m: m.NotesSlidePart.new(1, slide_part=2, x=3)),
    ("_add_notes_slide_part()", lambda m: m.NotesSlidePart._add_notes_slide_part()),
)
INIT_ERRORS = (
    ("ActionSetting()", lambda a: a.ActionSetting()),
    ("ActionSetting(1)", lambda a: a.ActionSetting(1)),
    ("ActionSetting(1, 2, 3, 4)", lambda a: a.ActionSetting(1, 2, 3, 4)),
    ("Hyperlink(1, 2, hover=True, x=1)", lambda a: a.Hyperlink(1, 2, hover=True, x=1)),
)


def modules(lib):
    import importlib

    return (
        importlib.import_module(f"{lib.__name__}.parts.slide"),
        importlib.import_module(f"{lib.__name__}.action"),
    )


@BOTH
@pytest.mark.parametrize(
    "name,call", ARGUMENT_ERRORS, ids=[n for n, _ in ARGUMENT_ERRORS]
)
def test_classmethod_argument_errors_match_python_pptx(lib, name, call):
    parts, _ = modules(lib)
    reference = outcome(lambda: call(modules(pptx)[0]))
    assert reference[0] == "raised"
    assert outcome(lambda: call(parts)) == reference


@BOTH
@pytest.mark.parametrize("name,call", INIT_ERRORS, ids=[n for n, _ in INIT_ERRORS])
def test_init_argument_errors_match_python_pptx(lib, name, call):
    _, action = modules(lib)
    reference = outcome(lambda: call(modules(pptx)[1]))
    assert reference[0] == "raised"
    assert outcome(lambda: call(action)) == reference


@BOTH
@pytest.mark.parametrize("args", [(), (1,), (1, 2, 3)], ids=["none", "one", "three"])
def test_notes_slide_shape_factory_argument_errors_match_python_pptx(lib, args):
    import importlib

    def call(module):
        tree = importlib.import_module(f"{module.__name__}.shapes.shapetree")
        return outcome(lambda: tree._NotesSlideShapeFactory(*args))

    reference = call(pptx)
    assert reference[0] == "raised"
    assert call(lib) == reference


def instance_errors(lib):
    _prs, slide, _ = deck(lib)
    notes = slide.notes_slide
    group = slide.shapes.add_group_shape()
    return [
        outcome(lambda: notes.clone_master_placeholders()),
        outcome(lambda: notes.shapes.ph_basename()),
        outcome(lambda: group.click_action),
    ]


def test_instance_argument_errors_match_python_pptx():
    ours, theirs = instance_errors(rusty_pptx), instance_errors(pptx)
    assert ours == theirs
    assert [o[0] for o in theirs] == ["raised"] * 3


def unbound_errors(lib):
    return [
        outcome(lambda: lib.slide.NotesSlide.clone_master_placeholders()),
        outcome(lambda: lib.shapes.shapetree.NotesSlideShapes.ph_basename()),
    ]


def test_unbound_calls_of_native_methods_are_worded_as_python_pptx_words_them():
    theirs = unbound_errors(pptx)
    assert [o[0] for o in theirs] == ["raised"] * 2
    assert unbound_errors(rusty_pptx) == theirs


def cached_names(obj):
    """What `lazyproperty` stored on the instance: DIV-099 and the proxies' native state keep
    `_element`, `_part` and `_parent` out of `vars()`, which is not what this file pins."""
    return sorted(k for k in vars(obj) if k not in ("_element", "_part", "_parent"))


def identity_transcript(lib):
    prs, slide, shape = deck(lib)
    ca = shape.click_action
    out = {
        "click_action": shape.click_action is ca,
        "hyperlink": ca.hyperlink is ca.hyperlink,
        "slides": ca._slides is ca._slides,
        "slide": ca._slide is ca._slide,
        "slide_index": ca._slide_index == ca._slide_index == 0,
        "ca_vars": cached_names(ca),
        "has_before": slide.has_notes_slide,
    }
    notes = slide.notes_slide
    out["has_after"] = slide.has_notes_slide
    out["notes_slide"] = slide.notes_slide is notes
    out["part_notes_slide"] = slide.part.notes_slide is notes
    out["shapes"] = notes.shapes is notes.shapes
    out["placeholders"] = notes.placeholders is notes.placeholders
    out["shapes_type"] = type(notes.shapes).__name__
    out["placeholders_type"] = type(notes.placeholders).__name__
    out["notes_vars"] = cached_names(notes)
    out["master"] = prs.notes_master is prs.notes_master
    out["part_master"] = prs.part.notes_master is prs.notes_master
    out["master_part"] = type(prs.part.notes_master_part).__name__
    out["master_part_same"] = prs.part.notes_master_part is prs.part.notes_master_part
    out["notes_text"] = notes.notes_text_frame.text
    return out


def test_cached_members_are_one_object():
    ours, theirs = identity_transcript(rusty_pptx), identity_transcript(pptx)
    assert ours == theirs
    assert all(
        v is True
        for k, v in theirs.items()
        if isinstance(v, bool) and k != "has_before"
    )
    assert theirs["has_before"] is False and theirs["has_after"] is True


def test_notes_slide_init_is_inherited():
    for lib in LIBS:
        notes = lib.slide.NotesSlide
        assert "__init__" not in vars(notes), lib.__name__
        assert notes.__init__ is lib.slide._BaseSlide.__init__, lib.__name__


@BOTH
def test_has_notes_slide_creates_nothing(lib):
    prs, slide, _ = deck(lib)
    names = sorted(p.partname for p in prs.part.package.iter_parts())
    assert slide.has_notes_slide is False
    assert slide.has_notes_slide is False
    assert sorted(p.partname for p in prs.part.package.iter_parts()) == names


@BOTH
def test_notes_slide_creates_part_relationship_and_placeholders_once(lib):
    prs, slide, _ = deck(lib)
    notes = slide.notes_slide
    parts = sorted(str(p.partname) for p in prs.part.package.iter_parts())
    assert "/ppt/notesSlides/notesSlide1.xml" in parts
    assert "/ppt/notesMasters/notesMaster1.xml" in parts
    first = [p.name for p in notes.placeholders]
    assert slide.notes_slide is notes
    assert [p.name for p in notes.placeholders] == first
    assert len(first) == 3


COLLECT = """
import gc, weakref
import rusty_pptx
prs = rusty_pptx.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[5])
shape = slide.shapes.add_textbox(0, 0, 100, 100)
ca = shape.click_action
link = ca.hyperlink
notes = slide.notes_slide
ca.keep = ca
link.keep = link
notes.keep = notes
notes.shapes.keep = notes.shapes
master = prs.notes_master
master.keep = master
refs = [weakref.ref(x) for x in (ca, link, notes, notes.shapes, master, prs.part.package)]
del ca, link, notes, master, shape, slide, prs
gc.collect()
print([r() is None for r in refs])
"""


def test_cycles_through_actions_and_notes_are_collected():
    done = subprocess.run(
        [sys.executable, "-I", "-c", COLLECT],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == str([True] * 6)


def test_a_collected_notes_slide_leaves_no_weak_reference():
    prs = rusty_pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    notes = slide.notes_slide
    ref = weakref.ref(notes)
    del notes, slide, prs
    gc.collect()
    assert ref() is None
