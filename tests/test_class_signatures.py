"""`inspect.signature` of each class python-pptx has answers what it answers for the
upstream class, on every interpreter (a native class has no `__text_signature__` before 3.10)."""

import importlib
import inspect
import json
import pathlib

import pytest

CONTRACTS = pathlib.Path(__file__).resolve().parents[1] / "contracts"

# Private classes of python-pptx that rusty_pptx does not bind; the list only shrinks.
NOT_BOUND = {
    "pptx.shapes.shapetree._MoviePicElementCreator",
    "pptx.shapes.shapetree._OleObjectElementCreator",
    "pptx.text.fonts._BaseTable",
    "pptx.text.fonts._Font",
    "pptx.text.fonts._HeadTable",
    "pptx.text.fonts._NameTable",
    "pptx.text.fonts._Stream",
}


def class_ids():
    found = []
    for name in ("public.json", "private-signatures.json"):
        rows = json.loads((CONTRACTS / name).read_text("utf-8"))["rows"]
        found += [
            (r["id"], name == "public.json") for r in rows if r["kind"] == "class"
        ]
    return [pair for pair in found if pair[0].startswith("pptx.")]


def resolve(root, dotted):
    parts = dotted.split(".")
    module = importlib.import_module(".".join([root, *parts[1:-1]]))
    return getattr(module, parts[-1])


def signature_text(cls):
    try:
        return str(inspect.signature(cls))
    except ValueError as exc:
        return f"ValueError: {exc}".split("<class")[0]


@pytest.mark.parametrize("dotted", [c[0] for c in class_ids()])
def test_the_signature_of_a_class_is_upstreams(dotted):
    upstream = resolve("pptx", dotted)
    try:
        ours = resolve("rusty_pptx", dotted)
    except (AttributeError, ImportError):
        if dotted not in NOT_BOUND:
            raise
        pytest.skip("a private class that is not bound")
    assert signature_text(ours) == signature_text(upstream)


@pytest.mark.parametrize(
    "name", ["_ContentTypeMap", "_ContentTypesItem", "PartFactory"]
)
def test_a_subclass_with_its_own_init_has_its_own_signature(name):
    shown = []
    for root in ("pptx", "rusty_pptx"):
        module = "opc.serialized" if name == "_ContentTypesItem" else "opc.package"
        base = getattr(importlib.import_module(f"{root}.{module}"), name)

        class WithInit(base):
            def __init__(self, a, b=1):
                pass

        class Plain(base):
            pass

        shown.append(
            [str(inspect.signature(cls)) for cls in (WithInit,)]
            + [signature_text(Plain) == signature_text(base)]
        )
    assert shown[0] == shown[1]
    assert shown[0][1] is True
