"""DIV-220: `pptx.types` takes `Protocol` from `typing`, python-pptx from `typing_extensions`.
Also the DIV-074 cells that surface once T26's rows must agree."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import typing

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
PROTOCOLS = ("ProvidesExtents", "ProvidesPart")
REFUSAL = "Instance and class checks can only be used with @runtime_checkable protocols"


NO_TYPING_EXTENSIONS = (
    "import sys; sys.modules['typing_extensions'] = None; "
    "import rusty_pptx.types as t; print(t.ProvidesPart.__mro__[1].__module__)"
)


def libraries():
    import pptx.types
    import rusty_pptx.types
    import typing_extensions

    return pptx.types, rusty_pptx.types, typing_extensions


def test_div_220_the_protocol_base_and_its_metaclass_are_typings():
    theirs, ours, typing_extensions = libraries()
    assert ours.Protocol is typing.Protocol
    assert theirs.Protocol is typing_extensions.Protocol
    assert theirs.Protocol is not typing.Protocol
    for name in PROTOCOLS:
        a, b = getattr(theirs, name), getattr(ours, name)
        assert a.__mro__[1] is typing_extensions.Protocol
        assert b.__mro__[1] is typing.Protocol
        assert a.__mro__[2:] == b.__mro__[2:] == (typing.Generic, object)
        assert type(a).__module__ == "typing_extensions"
        assert type(b).__module__ == "typing"
        members = [k for k in vars(a) if not k.startswith("_")]
        assert members == [k for k in vars(b) if not k.startswith("_")]
        assert [type(vars(a)[k]) for k in members] == [
            type(vars(b)[k]) for k in members
        ]


# One process per library and protocol: the ABC caches make an answer depend on the calls before.
CLASS_CHECKS = """
import importlib, json, sys
root, name = sys.argv[1:]
cls = getattr(importlib.import_module(root + ".types"), name)
class Sub(cls): pass
class Duck: height = width = part = 1
def outcome(check):
    try:
        return check()
    except TypeError as error:
        return str(error)
print(json.dumps([outcome(check) for kind in (int, Duck, Sub) for check in (
    lambda: issubclass(kind, cls),
    lambda: isinstance(kind(), cls),
    lambda: issubclass(kind, cls),
)]))
"""
# issubclass, isinstance, issubclass again, for a stranger, a duck and a subclass.
ON_3_9 = [REFUSAL, False, False, REFUSAL, True, REFUSAL, REFUSAL, True, REFUSAL]


def class_checks(root, name):
    done = subprocess.run(
        [sys.executable, "-I", "-c", CLASS_CHECKS, root, name],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.parametrize("name", PROTOCOLS)
def test_div_220_isinstance_answers_before_3_10(name):
    assert class_checks("pptx", name) == [REFUSAL] * 9
    ours = ON_3_9 if sys.version_info < (3, 10) else [REFUSAL] * 9
    assert class_checks("rusty_pptx", name) == ours


@pytest.mark.parametrize("name", PROTOCOLS)
def test_div_220_protocol_attrs_are_absent_before_3_12(name):
    theirs, ours, _ = libraries()
    assert hasattr(getattr(theirs, name), "__protocol_attrs__")
    assert hasattr(getattr(ours, name), "__protocol_attrs__") == (
        sys.version_info >= (3, 12)
    )


def test_div_220_the_module_needs_no_typing_extensions():
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            NO_TYPING_EXTENSIONS,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "typing"
