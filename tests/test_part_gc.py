"""A package and its parts form a reference cycle; the garbage collector must find and free it.

A crash in the traversal kills the interpreter, so each case runs in its own process."""

from __future__ import annotations

import gc
import pathlib
import subprocess
import sys
import weakref
from importlib import import_module

import pytest

DECK = pathlib.Path(__file__).resolve().parent / "corpus" / "upstream" / "minimal.pptx"

CASES = {
    "parts": "list(pkg.iter_parts())",
    "rels": "list(pkg.iter_rels()); pkg.main_document_part.rels",
    "elements": "[p._element for p in pkg.iter_parts() if hasattr(p, '_element')]; pkg.main_document_part._element[0]",
    "subclass": (
        "class Mine(XmlPart):\n"
        "        pass\n"
        "    PartFactory.part_type_for[CT.PML_SLIDE_MASTER] = Mine\n"
        "    pkg = OpcPackage.open(DECK)\n"
        "    list(pkg.iter_parts())\n"
        "    del PartFactory.part_type_for[CT.PML_SLIDE_MASTER]\n"
    ),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_cycle_is_collected(name):
    code = f"""
import gc, weakref
from rusty_pptx.opc.constants import CONTENT_TYPE as CT
from rusty_pptx.opc.package import OpcPackage, PartFactory, XmlPart
DECK = {str(DECK)!r}
for _ in range(25):
    pkg = OpcPackage.open(DECK)
    {CASES[name]}
    ref = weakref.ref(pkg)
    del pkg
    gc.collect()
    assert ref() is None, "the package outlived its last reference"
print("ok")
"""
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr[-1500:]


@pytest.mark.parametrize("library", ("pptx", "rusty_pptx"))
def test_a_slide_part_keeps_the_presentation_graph_and_its_user_attributes(library):
    deck = DECK.parents[3] / "bench" / "fixtures" / "deck300.pptx"
    presentation = import_module(library).Presentation(str(deck))
    part = presentation.part
    package = part.package
    slide = presentation.slides[0]
    shape = slide.shapes[0]
    slide.selected_shape = shape
    anchor = slide.part

    objects = (presentation, part, package, slide, shape)
    identities = tuple(weakref.ref(obj) for obj in objects)
    for obj, label in zip(
        objects, ("presentation", "part", "package", "slide", "shape")
    ):
        obj.user_attribute = label
    del presentation, part, package, slide, shape, objects, obj
    gc.collect()

    package = anchor.package
    part = package.main_document_part
    presentation = part.presentation
    slide = presentation.slides[0]
    shape = slide.selected_shape
    recovered = (presentation, part, package, slide, shape)
    assert all(obj is ref() for obj, ref in zip(recovered, identities))
    assert tuple(obj.user_attribute for obj in recovered) == (
        "presentation",
        "part",
        "package",
        "slide",
        "shape",
    )
    assert slide.shapes[0] is not shape
    assert not hasattr(slide.shapes[0], "user_attribute")
