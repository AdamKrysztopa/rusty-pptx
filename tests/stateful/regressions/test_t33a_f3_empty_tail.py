"""Minimised counterexample of the state machine: t33a_f3_empty_tail."""

from tests.stateful.support import agree

PROGRAM = {
    "deck": "rich",
    "steps": [
        ["oxml", "set_text", {"slide": 0, "at": 0, "value": "", "field": "tail"}],
        ["oxml", "walk", {"slide": 0, "at": 0}],
    ],
}


def test_t33a_f3_empty_tail(request):
    agree(request, PROGRAM)
