"""Minimised counterexample of the state machine: t33a_f2_malformed_attribute_name."""

from tests.stateful.support import agree

PROGRAM = {
    "deck": "rich",
    "steps": [
        [
            "oxml",
            "set_attribute",
            {"slide": 0, "at": 2, "name": "mc:Ignorable", "value": "v"},
        ]
    ],
}


def test_t33a_f2_malformed_attribute_name(request):
    agree(request, PROGRAM)
