"""A zoo-shaped case whose owners come from ledger rows, for the plugin's own tests."""

import pytest

from tests.oracle.harness import job


class RowCase:
    isolated = True

    def __init__(self, id, rows, ref):
        self.id, self.key, self.rows = id, f"sweep:{id}", rows
        self.jobs = (("read", job(ref)),)


PLANTED = RowCase(
    "planted.row", ("r.open",), "tests.oracle.planted.planted_cases:scn_differs"
)


@pytest.mark.parametrize("case", [PLANTED], ids=lambda c: c.id)
def test_planted_rows(case, differential):
    differential.check(case)
