"""T13k-G1: a private classmethod row has no `cls` in the ledger, and `kit::bind!` still binds it as
a classmethod, so the count in "takes N positional arguments" includes the receiver.

The oracle is the Python classmethod written as upstream writes it."""

from __future__ import annotations

import pytest

from tests.binding_support import native


class NotesMasterPart:
    @classmethod
    def _new_theme_part(cls, package):
        return 1


def error_of(call, *args, **kwargs):
    try:
        return ("value", call(*args, **kwargs))
    except TypeError as exc:
        return ("TypeError", str(exc))


CALLS = [
    ((1,), {}),
    ((), {}),
    ((1, 2), {}),
    ((1, 2, 3), {}),
    ((), {"package": 1}),
    ((1,), {"package": 1}),
    ((), {"other": 1}),
]


@pytest.mark.parametrize("args,kwargs", CALLS, ids=repr)
def test_a_private_classmethod_row_counts_its_receiver_as_python_does(args, kwargs):
    want = error_of(NotesMasterPart._new_theme_part, *args, **kwargs)
    got = error_of(native()._kit_bind_private_classmethod, *args, **kwargs)
    assert got == want, (want, got)
