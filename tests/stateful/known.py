"""Open findings the state machine may meet again.

A finding explains one recorded result at a time: the exact pair python-pptx and the candidate
give where the finding applies. `explain` sets aside those results and nothing else; every other
difference, a later value and a saved package included, is still reported. An open finding's
regression is a strict xfail, so the fix that closes it deletes the entry here and moves the
program into `regressions/` as a plain test. Differences that are registered divergences are not
listed: the rules do not draw them.
A candidate that crashes, hangs or passes the memory ceiling is explained by no finding.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from typing import Callable

from tests.oracle.outcome import Outcome, diff_values

LABEL = re.compile(r"^(\d+):([a-z_]+\.[a-z_]+):(.+)$")


@dataclass(frozen=True)
class Finding:
    ident: str
    explains: Callable[[list, dict, dict], bool]
    """`explains(steps up to the result's own, oracle result, candidate result)`; each step is
    `[area, operation, arguments]`."""


FINDINGS: tuple[Finding, ...] = ()


def explain(program: dict, oracle: Outcome, candidate: Outcome) -> tuple[Outcome, set]:
    """`candidate` with each result a finding explains replaced by the oracle's, and the
    identifiers of the findings that explained one."""
    used: set = set()
    if candidate.status != "ok":
        return candidate, used
    results = list(candidate.results)
    for at, (left, right) in enumerate(zip(oracle.results, candidate.results)):
        found = LABEL.match(left["label"])
        if found is None or not diff_values(left, right):
            continue
        steps = program["steps"][: int(found[1])]
        for finding in FINDINGS:
            if finding.explains(steps, left, right):
                results[at] = left
                used.add(finding.ident)
                break
    return dataclasses.replace(candidate, results=results), used
