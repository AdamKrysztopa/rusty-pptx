"""Messages of T26b's members that once differed from python-pptx."""

import importlib

import pytest


def message(root):
    base = importlib.import_module(root + ".parts.embeddedpackage").EmbeddedPackagePart

    class Package:
        def next_partname(self, template):
            return template

    with pytest.raises(AttributeError) as raised:
        base.new(b"x", Package())
    return str(raised.value)


def test_new_on_the_base_class_names_the_class_as_python_pptx_does():
    assert message("rusty_pptx") == message("pptx")
