"""A version 1 pickle written before a field existed restores it to the declared default, and the
schema generator accepts exactly the defaults the binding's validator does.

Version 1 declares none yet, so a hook restores against a table that declares one."""

from __future__ import annotations

import sys

import pytest
from rusty_pptx import _native, fast

from tests.fast import support
from tests.fast.native_walk import SCHEMA, TYPES
from tests.fast.test_value_protocols import state_template

sys.path.insert(0, str(support.REPO / "scripts"))

import fast_schema

restore = _native._fast_restore_defaulting_for_test
DEFAULTS = {"None": None, "()": (), "False": False, "0": 0}


def old_state(name: str, field: str) -> dict:
    state = state_template(name)
    del state[field]
    return state


def test_old_named_state_restores_the_new_field_to_its_default():
    placeholder = restore("Placeholder", "idx", "0", {"type": "TITLE"})
    assert type(placeholder) is fast.Placeholder
    assert (placeholder.type, placeholder.idx) == ("TITLE", 0)
    stated = restore("Placeholder", "idx", "0", {"type": "TITLE", "idx": 3})
    assert stated.idx == 3
    with pytest.raises(ValueError, match="no field type"):
        restore("Placeholder", "idx", "0", {"idx": 3})
    with pytest.raises(ValueError, match="no field idx"):
        _native._fast_restore(1, "Placeholder", {"type": "TITLE"})


@pytest.mark.parametrize("kind", sorted(DEFAULTS))
def test_the_generator_and_the_validator_take_the_same_defaults(kind):
    value = DEFAULTS[kind]
    taken = {True: 0, False: 0}
    for name, fields in SCHEMA.items():
        for field in fields:
            fits = fast_schema.default_fits(
                value, fast_schema.parse_type(TYPES[name][field])
            )
            taken[fits] += 1
            if fits:
                got = getattr(restore(name, field, kind, old_state(name, field)), field)
                assert (type(got), got) == (type(value), value), (name, field)
            else:
                with pytest.raises(TypeError, match=f"{name}.{field}: expected"):
                    restore(name, field, kind, old_state(name, field))
    assert taken[True] and taken[False], taken
