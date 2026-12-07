"""Every rule module, python-pptx on both sides: a failure here is a harness bug.

For each area one sweep over every operation per deck and twenty seeded programs run twice.
They must agree with themselves, every operation must reach a library call and every call it
records must return normally at least once (so no rule is vacuous or misspelled), and an
operation flagged `reads="pure"` must leave the saved package as it was while one flagged
`"mutates"` must change it at least once.
"""

from __future__ import annotations

import random
import re

import pytest

from tests.stateful import pptx_suite
from tests.stateful.machine import (
    differences,
    members,
    random_program,
    sweep_program,
)
from tests.stateful.support import oracle_only

OPS = pptx_suite.ops()
AREAS = sorted({area for area, _ in OPS})
RANDOM_PROGRAMS = 20
VARIANTS = 4
EXTRA_DECKS = {"placeholders": ("ph-unpopulated-placeholders.pptx",)}
CALL = re.compile(r"\d+:([a-z_]+)\.([a-z_]+):(.*)")
# (operation, call) that raises in every drawn state, and is meant to be compared as a raise.
ALWAYS_RAISES = {
    ("break_reference", "chart"),
}


def test_the_rule_modules_are_discovered():
    assert AREAS == [
        "actions",
        "chart_axes",
        "chart_title_legend",
        "charts",
        "dml",
        "notes",
        "oxml",
        "pictures",
        "placeholders",
        "shapes",
        "slides",
        "tables",
        "text",
    ]


def test_the_chart_rules_name_properties_python_pptx_has():
    """A misspelt name would be assigned as a plain instance attribute and read back."""
    from pptx.chart import axis, legend

    from tests.stateful import rules_chart_axes as axes
    from tests.stateful import rules_chart_title_legend as titles

    checks = [
        (axis._BaseAxis, axes.ANY_AXIS_NUMBERS + axes.AXIS_FLAGS + axes.AXIS_MARKS),
        (axis.ValueAxis, axes.VALUE_AXIS_NUMBERS + ("crosses",)),
        (axis.TickLabels, axes.TICK_LABEL_PROPERTIES),
        (legend.Legend, titles.LEGEND_PROPERTIES),
    ]
    for cls, names in checks:
        for name in names:
            assert isinstance(getattr(cls, name, None), property), (cls, name)


def programs(area: str) -> list:
    ops = [op for op in OPS.values() if op.area == area]
    rng = random.Random(f"rules:{area}")
    mixed = [*ops, OPS[("slides", "reopen")]]
    decks = ("rich", "default", *EXTRA_DECKS.get(area, ()))
    sweeps = [sweep_program(ops, VARIANTS, deck) for deck in decks]
    return sweeps + [random_program(rng, mixed, 8) for _ in range(RANDOM_PROGRAMS)]


def calls(area: str, outcome):
    """(operation, call label without its trailing number, returned normally) of every call."""
    for result in outcome.results:
        found = CALL.match(result["label"])
        if found and found[1] == area and found[3] != "end":
            yield found[2], found[3].rstrip("0123456789"), "raised" not in result


@pytest.mark.parametrize("area", AREAS)
def test_rules_oracle_self(request, area):
    batch = programs(area)
    results = oracle_only(request).run(batch)
    returned, changed = {}, set()
    for program, (first, second) in zip(batch, results):
        assert differences(first, second) == [], program
        for name, label, ok in calls(area, first):
            returned[name, label] = returned.get((name, label), False) or ok
        for index, (rule_area, name, _) in enumerate(program["steps"], 1):
            before = first.artifacts.get(f"out/step{index - 1:03}.pptx")
            after = first.artifacts.get(f"out/step{index:03}.pptx")
            # Elsewhere the first `slides` access creates the slide list or renames parts;
            # setting the rich deck up has already done that.
            if program["deck"] != "rich":
                continue
            if before and after and members(before) != members(after):
                changed.add((rule_area, name))
    mine = {key for key in OPS if key[0] == area}
    reached = {(area, name) for name, _ in returned}
    assert sorted(mine - reached) == [], "operations that never reached a library call"
    never = {key for key, ok in returned.items() if not ok}
    expected = {key for key in ALWAYS_RAISES if key[0] in {n for _, n in mine}}
    assert sorted(never - expected) == [], "calls python-pptx never returned from"
    flagged = {key: OPS[key].reads for key in mine if OPS[key].reads}
    wrong = {
        key[1]: reads
        for key, reads in flagged.items()
        if (key in changed) != (reads == "mutates")
    }
    assert wrong == {}, "read flags that python-pptx contradicts"
