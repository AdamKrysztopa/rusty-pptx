"""How a re-entry comparison judges python-pptx's run. It counts only when the run ended in an
outcome its test expects, except in a cell the test names as one where the interpreter overflows
the C stack."""

from __future__ import annotations

import signal
import sys


def oracle_finished(run, overflows, case, limit):
    """True when `run` ran its script to the end; False when it overflowed in a named cell.
    `overflows` maps a CPython minor to the cases that overflow at each recursion limit."""
    if run.returncode != 0:
        named = case in overflows.get(sys.version_info[:2], {}).get(limit, ())
        assert named and run.returncode == -signal.SIGSEGV, (
            "python-pptx failed",
            case,
            limit,
            run.returncode,
            run.stderr[-600:],
        )
        return False
    lines = run.stdout.split("\n")
    assert lines[-2:] == ["finished", ""], ("the oracle did not run to its end", lines)
    return True


def oracle_recursed(run, overflows, case, limit, outcomes=("RecursionError",)):
    """True when `run` ended in one of `outcomes`, as a re-entry must; False when it
    overflowed in a named cell."""
    if not oracle_finished(run, overflows, case, limit):
        return False
    lines = run.stdout.split("\n")
    assert lines[0] in outcomes, ("the oracle ended in another outcome", lines)
    return True
