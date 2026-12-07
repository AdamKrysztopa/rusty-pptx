"""Findings of the integration review of T16, each pinned by running the same calls on
python-pptx 1.0.2 (installed beside rusty_pptx in the development environment) and on rusty_pptx."""

from __future__ import annotations

import re

import pptx
import pytest
import rusty_pptx

DECK = "tests/corpus/upstream/sld-slides.pptx"
COLLECTIONS = ["slides", "slide_layouts", "slide_masters"]
CALLS = [
    ((), {}),
    ((0,), {}),
    ((0, 1), {}),
    ((0, 1, 2), {}),
    ((), {"idx": 0}),
    ((0,), {"idx": 0}),
    ((0, 1), {"idx": 0}),
    ((), {"wrong": 0}),
    ((0,), {"wrong": 0}),
    ((0, 1), {"wrong": 0}),
    ((), {"idx": 0, "wrong": 0}),
    ((0,), {"idx": 0, "wrong": 0}),
    ((0, 1), {"idx": 0, "wrong": 0}),
]


def outcome(pkg, collection, args, kwargs):
    target = getattr(pkg.Presentation(DECK), collection)
    try:
        return ("ok", type(target.__getitem__(*args, **kwargs)).__name__)
    except Exception as exc:  # noqa: BLE001
        return ("raised", type(exc).__name__, re.sub(r"0x[0-9a-f]+", "0x?", str(exc)))


@pytest.mark.parametrize("collection", COLLECTIONS)
@pytest.mark.parametrize(("args", "kwargs"), CALLS, ids=[f"{a}{k}" for a, k in CALLS])
def test_collection_getitem_argument_errors(collection, args, kwargs):
    assert outcome(rusty_pptx, collection, args, kwargs) == outcome(
        pptx, collection, args, kwargs
    )
