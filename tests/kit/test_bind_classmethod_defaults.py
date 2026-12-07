"""T13j-I2: `kit::bind!` of a classmethod row with defaults counts `cls` as the lead, so the
receiver's name and the argument counts are python-pptx's.

The oracle is python-pptx 1.0.2: `CT_Table.new_tbl(rows, cols, width, height, tableStyleId=None)`
is a classmethod with a default."""

from __future__ import annotations

import pytest
from pptx.oxml.table import CT_Table

from tests.binding_support import native

# Calls whose binding fails: python-pptx words the error before it runs the body.
FAILING = [
    ((1, 2, 3, 4), {"cls": 1}),
    ((1, 2, 3, 4), {"self": 1}),
    ((), {}),
    ((1,), {}),
    ((1, 2, 3), {}),
    ((1, 2, 3, 4, 5, 6), {}),
    ((1, 2, 3, 4), {"rows": 1}),
    ((1, 2, 3), {"height": 4, "cols": 2}),
    ((1, 2, 3, 4), {"nope": 1}),
    ((1, 2, 3, 4), {"nope": 1, "cls": 2}),
    ((), {"rows": 1, "cols": 2, "width": 3}),
    ((), {"cls": 1, "rows": 1, "cols": 2, "width": 3, "height": 4}),
]


def error_of(call, *args, **kwargs):
    try:
        call(*args, **kwargs)
    except TypeError as exc:
        return str(exc)
    return None


@pytest.mark.parametrize("args,kwargs", FAILING, ids=repr)
def test_a_failing_call_is_worded_as_python_pptx_words_it(args, kwargs):
    want = error_of(CT_Table.new_tbl, *args, **kwargs)
    assert want is not None, "the case must fail upstream"
    assert error_of(native()._kit_bind_classmethod_defaults, *args, **kwargs) == want


@pytest.mark.parametrize(
    "args,kwargs,given",
    [
        ((1, 2, 3, 4), {}, [1, 2, 3, 4, None]),
        ((1, 2, 3, 4, 5), {}, [1, 2, 3, 4, 5]),
        ((1, 2, 3), {"height": 4}, [1, 2, 3, 4, None]),
        (
            (),
            {"tableStyleId": 5, "height": 4, "width": 3, "cols": 2, "rows": 1},
            [1, 2, 3, 4, 5],
        ),
    ],
    ids=repr,
)
def test_a_binding_call_gives_each_parameter_its_argument(args, kwargs, given):
    assert native()._kit_bind_classmethod_defaults(*args, **kwargs) == given
