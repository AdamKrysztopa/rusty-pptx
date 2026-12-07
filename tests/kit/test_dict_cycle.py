"""A cycle that runs through the instance `__dict__` of a kit class is collected.

Every proxy of T17-T29 keeps Python state in its dict; if the generated `tp_traverse` did not visit
the dict slot, `a.me = a` would leak for ever."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

PROBE = r"""
import gc, importlib, json, weakref
from rusty_pptx import _native
out = {}
for module, name, _ in _native._kit_classes():
    base = getattr(_native, name, None)
    if base is None:
        try:
            base = getattr(importlib.import_module(module), name, None)
        except ImportError:
            base = None
    if not isinstance(base, type) or base.__dictoffset__ == 0:
        continue
    for label, cls in (("class", base), ("subclass", type("Sub", (base,), {}))):
        try:
            a = cls.__new__(cls)
        except TypeError:
            out[f"{module}.{name} {label}"] = "uninstantiable"
            continue
        a.me = a
        ref = weakref.ref(a)
        del a
        gc.collect()
        out[f"{module}.{name} {label}"] = "collected" if ref() is None else "leaked"
print(json.dumps(out))
"""


@pytest.fixture(scope="module")
def outcomes():
    done = subprocess.run(
        [sys.executable, "-I", "-c", PROBE],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


def test_the_kit_has_instantiable_classes_with_an_instance_dict(outcomes):
    assert any(v == "collected" for v in outcomes.values()), outcomes


def test_a_cycle_through_the_instance_dict_is_collected(outcomes):
    assert [k for k, v in outcomes.items() if v == "leaked"] == []


def test_a_python_subclass_is_covered_as_well(outcomes):
    assert any(k.endswith("subclass") and v == "collected" for k, v in outcomes.items())
