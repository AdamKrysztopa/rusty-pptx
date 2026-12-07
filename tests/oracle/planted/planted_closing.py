"""One scenario for the plugin's own ratchet test (see test_a_closing_tasks_own_ratchet_entry_is_not_stale)."""

from tests.oracle.harness import scenario


@scenario
def scn_ratchet(m, out):
    return 5
