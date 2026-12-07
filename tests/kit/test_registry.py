"""Every class and function the extension module exports went through kit::register.

The kit records what it registers (the test hooks build) and this walks the module that was
built: an export the record does not know reached the module another way. The clippy rules of
crates/rusty-pptx-py/clippy.toml and the sealed traits of kit::register make that impossible to
write; this is the proof on the artifact."""

from __future__ import annotations

import inspect

from tests.binding_support import native


def exports(module):
    classes, functions = {}, {}
    for name in dir(module):
        value = getattr(module, name)
        if name.startswith("__") and name.endswith("__"):
            continue
        if isinstance(value, type):
            classes[name] = value
        elif inspect.isroutine(value) or callable(value):
            functions[name] = value
    return classes, functions


def test_every_exported_class_was_registered_by_the_kit():
    module = native()
    classes, _ = exports(module)
    registered = {name for _, name, _ in module._kit_classes()}
    assert sorted(set(classes) - registered) == []


def test_every_exported_function_was_registered_by_the_kit():
    module = native()
    _, functions = exports(module)
    registered = set(module._kit_functions())
    assert sorted(set(functions) - registered) == []


def test_the_walk_sees_both_kinds_and_the_record_is_not_empty():
    module = native()
    classes, functions = exports(module)
    assert len(classes) > 50 and len(functions) > 50
    assert len(module._kit_classes()) >= len(classes)


def test_an_export_the_kit_did_not_register_would_be_found():
    module = native()
    classes, functions = exports(module)
    classes["Forged"] = type("Forged", (), {})
    functions["_forged"] = lambda: None
    registered_classes = {name for _, name, _ in module._kit_classes()}
    registered_functions = set(module._kit_functions())
    assert set(classes) - registered_classes == {"Forged"}
    assert set(functions) - registered_functions == {"_forged"}


def test_a_mixin_class_and_its_functions_are_in_the_record():
    module = native()
    classes = {name: (mod, tracked) for mod, name, tracked in module._kit_classes()}
    assert classes["_KitInheritsDimensions"] == ("rusty_pptx.shapes.placeholder", False)
    assert classes["_KitFreeform"][1] is False
    functions = set(module._kit_functions())
    assert {
        "_InheritsDimensions._effective_value",
        "_InheritsDimensions._inherited_value",
        "FreeformBuilder.__init__",
        "FreeformBuilder.new",
        "FreeformBuilder.__len__",
    } <= functions
    assert "_kit_sources" in functions
