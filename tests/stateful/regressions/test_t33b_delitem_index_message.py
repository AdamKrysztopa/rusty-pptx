"""Minimised counterexample of the state machine: t33b_delitem_index_message."""

from tests.stateful.support import agree

PROGRAM = {
    "deck": "tbl-cell.pptx",
    "steps": [
        [
            "actions",
            "address",
            {"slide": 0, "shape": 3, "address": "http://example.com/"},
        ],
        [
            "oxml",
            "remove_element",
            {"slide": 0, "how": "delete", "at": 5, "index": True},
        ],
    ],
}


def test_t33b_delitem_index_message(request):
    agree(request, PROGRAM)
