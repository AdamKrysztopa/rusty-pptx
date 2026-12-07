"""The re-entry comparisons count an oracle run only when it ran its script to the end, or overflowed
in a cell the test names: each is run here over a planted failure of python-pptx."""

from __future__ import annotations

import signal
import subprocess

import pytest

from tests import (
    test_t26a_recursion as t26a,
)
from tests import (
    test_t26b_recursion as t26b,
)
from tests import (
    test_t27a_recursion as t27a,
)
from tests import (
    test_t27b_recursion as t27b,
)
from tests import (
    test_t27c_recursion as t27c,
)

COMPARISONS = {
    "t26a": lambda: t26a.test_reentry_ends_like_upstream(t26a.FRAME, 200, "direct"),
    "t26b-categories": lambda: (
        t26b.test_categories_calling_xml_bytes_ends_like_upstream("PIE", 200, "direct")
    ),
    "t26b-format": lambda: t26b.test_format_calling_add_chart_ends_like_upstream(
        200, "direct"
    ),
    "t26b-hierarchy": lambda: t26b.test_a_deep_hierarchy_ends_like_upstream(200, 3000),
    "t27a": lambda: t27a.test_reentry_ends_like_upstream("name", 200, "direct"),
    "t27b-deep": lambda: t27b.test_deep_levels_end_like_upstream(
        "walk", 200, 100, "direct"
    ),
    "t27b-reentry": lambda: t27b.test_reentry_ends_like_upstream(
        "gap_width", 200, "direct"
    ),
    "t27c": lambda: t27c.test_reentry_ends_like_upstream("size", 200, "direct"),
}

NATIVE = "RecursionError\n1\nfinished\n"


@pytest.mark.parametrize(
    ("returncode", "stdout"),
    [
        (1, ""),
        (-signal.SIGABRT, ""),
        (-11, ""),
        (0, "RecursionError\n1\n"),
        (0, "NameError\n1\nfinished\n"),
    ],
    ids=["import error", "abort", "unnamed overflow", "cut short", "other outcome"],
)
@pytest.mark.parametrize("comparison", COMPARISONS)
def test_a_failed_oracle_run_fails_the_comparison(
    monkeypatch, comparison, returncode, stdout
):
    runs = iter(
        [
            subprocess.CompletedProcess([], 0, NATIVE, ""),
            subprocess.CompletedProcess([], returncode, stdout, "ImportError: oracle"),
        ]
    )
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: next(runs))
    with pytest.raises(AssertionError):
        COMPARISONS[comparison]()
