"""Payloads written before FP17 (`make_v1_payloads.py`) still load at schema version 1: the
pickles through the native restorer, their JSON through the pydantic and msgspec mirrors, and the
mirrors' own pickles (`make_v1_mirrors.py`). Every field added since reads as its restore
default."""

from __future__ import annotations

import json
import pickle

import msgspec
import pytest
from rusty_pptx.fast import msgspec as mirror_msgspec
from rusty_pptx.fast import pydantic as mirror_pydantic

from tests.fast import support
from tests.fast.native_walk import children

V1 = support.REPO / "tests" / "fast" / "fixtures" / "v1"
DECKS = ("charts", "exports")

ADDED = {
    ("Slide", "hidden"): False,
    ("SlideText", "hidden"): False,
    ("Shape", "hidden"): False,
    ("Shape", "alt_text"): None,
    ("Shape", "alt_title"): None,
    ("Chart", "title"): None,
    ("ChartData", "title"): None,
    ("ChartNumberFormat", "source_linked"): None,
    ("Deck", "sections"): (),
    ("Paragraph", "bullet"): None,
}
"""(class, field) -> what an older payload reads it as."""


def old_form(value, where):
    """`value` as a build before FP17 saw it: plain dicts without the added fields."""
    if isinstance(value, tuple):
        return [old_form(v, where) for v in value]
    if not type(value).__module__.startswith("rusty_pptx.fast"):
        return value
    name = type(value).__name__
    fields = where[name]
    return {
        f: old_form(getattr(value, f), where) for f in fields if (name, f) not in ADDED
    }


@pytest.fixture(scope="module")
def schema():
    ledger = json.loads((support.REPO / "contracts" / "fast.json").read_text("utf-8"))
    return {c["name"]: [f["name"] for f in c["fields"]] for c in ledger["classes"]}


@pytest.fixture(scope="module")
def objects():
    return pickle.loads((V1 / "objects.pickle").read_bytes())


def roots(objects):
    for name in DECKS:
        yield objects[name]["deck"]
        yield from objects[name]["slide_texts"]
        yield from objects[name]["chart_data"]


def test_the_added_fields_are_exactly_the_ones_the_ledger_restores():
    ledger = json.loads((support.REPO / "contracts" / "fast.json").read_text("utf-8"))
    declared = {
        (c["name"], f["name"]): f["restore_default"]
        for c in ledger["classes"]
        for f in c["fields"]
        if "restore_default" in f
    }
    assert declared == {k: [] if v == () else v for k, v in ADDED.items()}


def test_an_old_pickle_restores_every_added_field_to_its_default(objects):
    seen = set()
    for obj in children(tuple(roots(objects))):
        for (cls, field), default in ADDED.items():
            if type(obj).__name__ == cls:
                assert getattr(obj, field) == default, (cls, field)
                assert type(getattr(obj, field)) is type(default), (cls, field)
                seen.add((cls, field))
    assert seen == set(ADDED)


@pytest.mark.parametrize("name", DECKS)
def test_an_old_pickle_keeps_what_it_held(objects, schema, name):
    old = json.loads((V1 / f"{name}.json").read_bytes())

    def untagged(value):
        if isinstance(value, list):
            return [untagged(v) for v in value]
        if isinstance(value, dict):
            return {k: untagged(v) for k, v in value.items() if k != "_"}
        return value

    deck = objects[name]["deck"]
    again = json.loads(json.dumps(old_form(deck, schema), default=str))
    wanted = untagged(old)
    core = wanted["core_properties"]
    for stamp in ("created", "modified", "last_printed"):
        if core and core[stamp] is not None:
            core[stamp] = core[stamp].replace("T", " ")
    assert again == wanted


@pytest.mark.parametrize("name", DECKS)
def test_both_mirrors_decode_old_json(name):
    blob = (V1 / f"{name}.json").read_bytes()
    for deck in (
        msgspec.json.decode(blob, type=mirror_msgspec.Deck),
        mirror_pydantic.Deck.model_validate_json(blob),
    ):
        assert deck.slides
        found = [deck, *deck.slides]
        for slide in deck.slides:
            found += slide.shapes
        for obj in found:
            for (cls, field), default in ADDED.items():
                if type(obj).__name__ == cls:
                    assert_default(obj, field, default)


def mirrored(value, schema):
    """Every mirror object in `value`, parents first, read through the current fields."""
    if isinstance(value, tuple):
        for item in value:
            yield from mirrored(item, schema)
    elif type(value).__module__.startswith("rusty_pptx.fast."):
        yield value
        for name in schema[type(value).__name__]:
            yield from mirrored(getattr(value, name), schema)


def dumped(obj):
    if isinstance(obj, msgspec.Struct):
        return msgspec.json.decode(msgspec.json.encode(obj))
    return obj.model_dump(mode="json")


@pytest.mark.parametrize("kind", ["pydantic", "msgspec"])
def test_an_old_mirror_pickle_restores_every_added_field(schema, kind):
    made = pickle.loads((V1 / f"mirrors-{kind}.pickle").read_bytes())
    seen = set()
    for obj in mirrored(tuple(roots(made)), schema):
        name = type(obj).__name__
        assert set(dumped(obj)) == set(schema[name]), name
        for (cls, field), default in ADDED.items():
            if name == cls:
                assert_default(obj, field, default)
                seen.add((cls, field))
    assert seen == set(ADDED)


@pytest.mark.parametrize("name", DECKS)
def test_an_old_mirror_pickle_holds_what_the_old_json_does(name):
    blob = (V1 / f"{name}.json").read_bytes()
    read = {
        "pydantic": mirror_pydantic.Deck.model_validate_json(blob),
        "msgspec": msgspec.json.decode(blob, type=mirror_msgspec.Deck),
    }
    for kind, wanted in read.items():
        made = pickle.loads((V1 / f"mirrors-{kind}.pickle").read_bytes())
        assert dumped(made[name]["deck"]) == dumped(wanted), kind


def assert_default(obj, field, default):
    where = (type(obj).__module__, type(obj).__name__, field)
    assert getattr(obj, field) == default, where
    assert type(getattr(obj, field)) is type(default), where


def test_both_mirrors_take_the_old_form_of_every_class_that_grew(objects, schema):
    grown = {cls for cls, _ in ADDED}
    seen = set()
    for obj in children(tuple(roots(objects))):
        name = type(obj).__name__
        if name not in grown or name in seen:
            continue
        seen.add(name)
        state = old_form(obj, schema)
        blob = json.dumps(state, default=str)
        msgspec_class = getattr(mirror_msgspec, name)
        pydantic_class = getattr(mirror_pydantic, name)
        for made in (
            msgspec.convert(state, msgspec_class),
            pydantic_class.model_validate(state),
            msgspec.json.decode(blob, type=msgspec_class),
            pydantic_class.model_validate_json(blob),
        ):
            for (cls, field), default in ADDED.items():
                if cls == name:
                    assert_default(made, field, default)
    assert seen == grown
