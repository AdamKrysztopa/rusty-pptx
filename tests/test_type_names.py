"""A message or stored text that names a type keeps the type's own text unless the type is one of this
package's classes: the reviewer's frozen metaclass case, run on python-pptx and rusty_pptx."""

from __future__ import annotations

import subprocess
import sys

import pytest

SCRIPT = """
import importlib, sys
lib = importlib.import_module(sys.argv[1])

class Meta(type):
    def __str__(cls):
        return "user type <class 'rusty_pptx.example'>"

class Value(metaclass=Meta):
    pass

prop = sys.argv[2]
prs = lib.Presentation()
target = prs if prop.startswith("slide_") else prs.core_properties
try:
    setattr(target, prop, Value())
except Exception as e:
    print(type(e).__name__, str(e))
else:
    print("accepted")
"""

PROPERTIES = ["created", "modified", "last_printed", "slide_width", "slide_height"]


def outcome(root: str, prop: str) -> str:
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT, root, prop],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return done.stdout


@pytest.mark.parametrize("prop", PROPERTIES)
def test_metaclass_text_is_preserved(prop):
    got = outcome("rusty_pptx", prop)
    assert "user type <class 'rusty_pptx.example'>" in got
    assert got == outcome("pptx", prop)


ABC_SCRIPT = """
import importlib, sys
lib = importlib.import_module(sys.argv[1])
prop = sys.argv[2]
prs = lib.Presentation()
value = prs.part.rels
assert type(type(value)).__name__ == "ABCMeta"
target = prs if prop.startswith("slide_") else prs.core_properties
try:
    setattr(target, prop, value)
except Exception as e:
    print(type(e).__name__, str(e))
else:
    print("accepted")
"""


def abc_outcome(root: str, prop: str) -> str:
    done = subprocess.run(
        [sys.executable, "-c", ABC_SCRIPT, root, prop],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return done.stdout


@pytest.mark.parametrize("prop", PROPERTIES)
def test_package_abc_type_names(prop):
    got = abc_outcome("rusty_pptx", prop)
    assert "pptx.opc.package._Relationships" in got
    assert "rusty_pptx" not in got
    assert got == abc_outcome("pptx", prop)


SURROGATE_SCRIPT = """
import importlib, sys
lib = importlib.import_module(sys.argv[1])

class Meta(type):
    def __str__(cls):
        return "user type <class 'rusty_pptx.example'>"

class Value(metaclass=Meta):
    pass

Value.__module__ = chr(0xD800)

prop = sys.argv[2]
prs = lib.Presentation()
target = prs if prop.startswith("slide_") else prs.core_properties
try:
    setattr(target, prop, Value())
except Exception as e:
    print(type(e).__name__, ascii(str(e)))
else:
    print("accepted")
"""


@pytest.mark.parametrize("prop", PROPERTIES)
def test_unused_default_repr_does_not_replace_custom_metaclass_text(prop):
    def run(root):
        return subprocess.run(
            [sys.executable, "-c", SURROGATE_SCRIPT, root, prop],
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        ).stdout

    got = run("rusty_pptx")
    assert "user type" in got
    assert got == run("pptx")


CALLBACK_SCRIPT = """
import importlib, json, sys

root, prop, mode = sys.argv[1:4]
log = []


def callback(name):
    def method(self, *args):
        log.append("text." + name)
        raise RuntimeError("unexpected text." + name)

    return method


names = {"eq": "__eq__", "str": "__str__", "rmod": "__rmod__", "startswith": "startswith", "replace": "replace", "len": "__len__"}
Text = type("Text", (str,), {} if mode == "subclass" else {names[mode]: callback(mode)})


class Meta(type):
    def __str__(cls):
        log.append("metaclass.__str__")
        return Text(type.__repr__(cls) if sys.argv[4] == "default" else "user type")


class Value(metaclass=Meta):
    pass


Value.__module__ = root + ".review"
prs = importlib.import_module(root).Presentation()
target = prs if prop.startswith("slide_") else prs.core_properties
try:
    setattr(target, prop, Value())
except Exception as e:
    result = [type(e).__name__, ascii(str(e))]
else:
    result = ["accepted", ""]
print(json.dumps([result, log]))
"""

MODES = ["subclass", "eq", "str", "rmod", "startswith", "replace", "len"]


def callback_outcome(root, prop, mode, style):
    return subprocess.run(
        [sys.executable, "-c", CALLBACK_SCRIPT, root, prop, mode, style],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    ).stdout


@pytest.mark.parametrize("style", ["custom", "default"])
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("prop", PROPERTIES)
def test_metaclass_text_subclass_does_not_run_extra_callbacks(prop, mode, style):
    got = callback_outcome("rusty_pptx", prop, mode, style)
    assert got == callback_outcome("pptx", prop, mode, style)
    assert "unexpected" not in got


MODULE_SCRIPT = """
import importlib, json, sys

root, prop, mode = sys.argv[1:4]
log = []


class Module(str):
    def __eq__(self, other):
        log.append("module.__eq__")
        raise RuntimeError("unexpected module.__eq__")

    __hash__ = str.__hash__

    def startswith(self, *args):
        log.append("module.startswith")
        raise RuntimeError("unexpected module.startswith")


if mode == "builtins":
    Value = type("rusty_pptx.user.Value", (), {"__module__": "builtins"})
elif mode == "module-subclass":
    Value = type("Value", (), {"__module__": Module(root + ".review")})
elif mode == "module-property":

    class Meta(type):
        @property
        def __module__(cls):
            log.append("metaclass.__module__")
            raise RuntimeError("unexpected metaclass.__module__")

    Value = Meta("Value", (), {})
    type.__dict__["__dict__"].__get__(Value)
else:
    Value = type("Value", (), {"__module__": root + ".review"})

prs = importlib.import_module(root).Presentation()
target = prs if prop.startswith("slide_") else prs.core_properties
try:
    setattr(target, prop, Value())
except Exception as e:
    result = [type(e).__name__, ascii(str(e))]
else:
    result = ["accepted", ""]
print(json.dumps([result, log]))
"""


def module_outcome(root, prop, mode):
    return subprocess.run(
        [sys.executable, "-c", MODULE_SCRIPT, root, prop, mode],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    ).stdout


@pytest.mark.parametrize(
    "mode", ["builtins", "module-subclass", "module-property", "plain"]
)
@pytest.mark.parametrize("prop", PROPERTIES)
def test_package_membership_comes_from_the_class_dict(prop, mode):
    got = module_outcome("rusty_pptx", prop, mode)
    expected = module_outcome("pptx", prop, mode)
    assert got == expected
    assert "unexpected" not in got
    if mode == "builtins":
        assert "rusty_pptx.user.Value" in got
