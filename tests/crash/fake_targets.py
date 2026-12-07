"""Targets over the synthetic libraries in tests/crash/fakes, for the runner's own tests."""

import importlib

from tests.crash.targets import LIMITS, SHAPES, VIAS, Target, depth_of


def _only(shapes, via, limit):
    omit = {f"shape:{s}": "fake" for s in SHAPES if s not in shapes}
    omit.update({f"via:{v}": "fake" for v in VIAS if v != via})
    omit.update({f"limit:{lim}": "fake" for lim in LIMITS if lim != limit})
    return omit


def _build(lib, cell):
    return importlib.import_module(lib)


def _build_two(lib, cell):
    if cell["shape"] == "wide":
        raise AttributeError("can't set attribute")
    return importlib.import_module(lib)


def _drive(module, cell):
    module.walk(depth_of(cell["shape"]) if cell["shape"].startswith("deep") else 0)


def _fake(id, shapes=("deep3000",), build=_build, **kw):
    return Target(
        id=id,
        rows=(),
        sites=(),
        build=build,
        drive=_drive,
        shapes=shapes,
        limits=("default",),
        omit=_only(shapes, "direct", "default"),
        **kw,
    )


TWO = ("deep3000", "wide")
WIDE = "wide/direct/default"
DEEP = "deep3000/direct/default"

TARGETS = {
    "fake": _fake("fake"),
    "fake-deep2": _fake("fake-deep2", ("deep3000", "deep10000")),
    "fake-no-cells": _fake("fake-no-cells", shapes=()),
    "fake-waived": _fake(
        "fake-waived",
        waivers={DEEP: ("DIV-001", "drive:RecursionError", "drive:ValueError")},
    ),
    "fake-depth-waived": _fake(
        "fake-depth-waived",
        waivers={
            "depth": ("DIV-096", "first failing depth 2000", "first failing depth 1500")
        },
    ),
    "fake-two": _fake("fake-two", TWO, _build_two),
    "fake-two-listed": _fake(
        "fake-two-listed",
        TWO,
        _build_two,
        build_only={WIDE: "the constructor rejects the shape on python-pptx"},
    ),
    "fake-two-stale": _fake(
        "fake-two-stale",
        TWO,
        _build_two,
        build_only={WIDE: "listed and unbuildable", DEEP: "listed but it drives"},
    ),
    "fake-two-unknown": _fake(
        "fake-two-unknown",
        TWO,
        _build_two,
        build_only={"narrow/direct/default": "no such cell"},
    ),
}
