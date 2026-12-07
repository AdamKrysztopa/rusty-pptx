"""T13k: the eight action and notes classes and the seventeen functions are in the kit's record
(the test-hooks build; every test under tests/kit is in the hooks lane)."""

from __future__ import annotations

from tests.binding_support import native

CLASSES = (
    "ActionSetting",
    "Hyperlink",
    "NotesMaster",
    "NotesSlide",
    "NotesSlideShapes",
    "NotesSlidePlaceholders",
    "NotesMasterPart",
    "NotesSlidePart",
)
FUNCTIONS = (
    "_action_setting_hyperlink",
    "_action_setting_slide",
    "_action_setting_slide_index",
    "_action_setting_slides",
    "_base_shape_click_action",
    "_group_shape_click_action",
    "_notes_slide_placeholders",
    "_notes_slide_shapes",
    "_notes_master_part_notes_master",
    "_notes_slide_part_notes_master",
    "_notes_slide_part_notes_slide",
    "_slide_part_notes_slide",
    "_presentation_part_notes_master",
    "_presentation_part_notes_master_part",
    "_NotesSlideShapeFactory",
    "_ct_notes_slide_new",
    "_ct_notes_master_new_default",
)


def test_action_and_notes_classes_and_functions_are_kit_registered():
    module = native()
    classes = {name for _, name, _ in module._kit_classes()}
    functions = set(module._kit_functions())
    assert len(CLASSES) == 8 and len(FUNCTIONS) == 17
    assert sorted(set(CLASSES) - classes) == []
    assert sorted(set(FUNCTIONS) - functions) == []
