"""The `IFDRational` stand-in, used without Pillow, against Pillow's class, operation by operation.

Pillow's class runs in a subprocess (`tests/ifd_rational_probe.py`, Pillow 13.0.0), the candidate
in this process; every result and every exception (type and message) must be equal.
"""

from __future__ import annotations

import json
import numbers
import pathlib
import subprocess
import sys

import pytest
from rusty_pptx import _foreign

from tests import ifd_rational_probe as probe

PROBE = pathlib.Path(probe.__file__)
IGNORED = {"__firstlineno__", "__static_attributes__"}


@pytest.fixture(scope="module")
def pillow():
    done = subprocess.run(
        [sys.executable, "-I", str(PROBE)], capture_output=True, text=True, check=True
    )
    return json.loads(done.stdout)


def test_surface_covers_every_name_pillow_defines_or_inherits(pillow):
    names = {
        n for n in pillow["surface"] if not n.startswith("_") or n.startswith("__")
    }
    names -= IGNORED
    assert set(probe.surface(_foreign.IFDRational)) >= names


def test_rational_mixin_is_inherited_not_reimplemented():
    cls = _foreign.IFDRational
    assert numbers.Rational in cls.__mro__
    assert cls.__abstractmethods__ == frozenset()
    mixin = {
        name
        for name, value in vars(numbers.Rational).items()
        if callable(value) and not getattr(value, "__isabstractmethod__", False)
    }
    mixin |= {"__divmod__", "__rdivmod__", "__complex__", "conjugate"}
    assert mixin <= set(dir(cls))


def test_every_operation_gives_pillows_result_or_exception(pillow):
    ours = probe.run(_foreign.IFDRational)
    expected = pillow["results"]
    assert ours.keys() == expected.keys()
    differ = [k for k in expected if ours[k] != expected[k]]
    assert not differ, [(k, expected[k], ours[k]) for k in differ[:10]]
