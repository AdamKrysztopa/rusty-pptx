"""T29 fix round 1: a cyclic parent chain ends in RecursionError, and the action objects copy."""

from __future__ import annotations

import copy
import subprocess
import sys

import pptx
import pytest
import rusty_pptx

from tests.probe_stack import argv

LIMITS = (200, 1000, 10000)

CYCLE = """
import sys
from {lib}.action import {cls}

sys.setrecursionlimit({limit})
obj = {cls}(None, None)
obj._parent = obj
try:
    obj.part
except RecursionError:
    print("RecursionError")
"""


def run_cycle(lib, cls, limit):
    return subprocess.run(
        argv(CYCLE.format(lib=lib, cls=cls, limit=limit), isolated=False),
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("cls", ["ActionSetting", "Hyperlink"])
def test_action_parent_cycle_is_controlled(cls, limit):
    done = run_cycle("rusty_pptx", cls, limit)
    assert (done.returncode, done.stdout.strip()) == (0, "RecursionError"), done.stderr
    oracle = run_cycle("pptx", cls, limit)
    assert (oracle.returncode, oracle.stdout.strip()) == (0, "RecursionError")


def action_of(lib):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shape = slide.shapes.add_textbox(0, 0, 914400, 914400)
    return shape, shape.click_action


@pytest.mark.parametrize("lib", [pptx, rusty_pptx], ids=["pptx", "rusty_pptx"])
def test_action_shallow_copy(lib):
    shape, action = action_of(lib)
    link = action.hyperlink
    for original in (action, link):
        twin = copy.copy(original)
        assert twin is not original
        assert type(twin) is type(original)
        assert twin._parent is shape
        assert twin._element is original._element
        assert twin._hover is original._hover
        assert twin.part is original.part
    assert copy.copy(action).hyperlink is link
    assert copy.copy(link).address is None
    link.address = "https://example.com/"
    assert copy.copy(link).address == "https://example.com/"


@pytest.mark.parametrize("lib", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("optimize, reads", [(False, 8), (True, 7)])
def test_named_slide_only_reads_the_assertion_when_assertions_are_enabled(
    lib, optimize, reads
):
    code = f"""
from types import SimpleNamespace
from {lib}.action import ActionSetting

class Element:
    reads = 0

    @property
    def hlinkClick(self):
        self.reads += 1
        return SimpleNamespace(action_verb='hlinksldjump', rId='rId1')

element = Element()
part = SimpleNamespace(related_part=lambda rid: SimpleNamespace(slide=rid))
action = ActionSetting(element, SimpleNamespace(part=part))
print(action.target_slide, element.reads)
"""
    args = [sys.executable, "-I", "-O"] if optimize else [sys.executable, "-I"]
    done = subprocess.run(
        [*args, "-c", code], capture_output=True, text=True, timeout=10, check=False
    )
    assert (done.returncode, done.stdout.strip()) == (0, f"rId1 {reads}"), done.stderr


@pytest.mark.parametrize("lib", ["pptx", "rusty_pptx"])
def test_uninitialized_hlink_reads_hover_before_element(lib):
    from importlib import import_module

    cls = import_module(f"{lib}.action").ActionSetting
    action = cls.__new__(cls)
    with pytest.raises(AttributeError, match="'_hover'"):
        _ = action._hlink
