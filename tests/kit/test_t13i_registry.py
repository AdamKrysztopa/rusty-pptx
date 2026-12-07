"""T13i: the five text classes and the eleven text functions went through kit::register."""

from __future__ import annotations

from tests.binding_support import native
from tests.test_t13i_kit import CLASSES, FUNCTIONS


def test_text_classes_and_functions_are_kit_registered():
    module = native()
    classes = {name for _, name, _ in module._kit_classes()}
    functions = set(module._kit_functions())
    assert set(CLASSES) - classes == set()
    assert set(FUNCTIONS) - functions == set()
