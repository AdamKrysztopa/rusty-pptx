"""Fail a test that leaves the process's recursion limit changed.

A probe that "restored" a constant instead of what it found made a later test overflow the
C stack, in a lane where each file passed alone.
"""

from __future__ import annotations

import sys

import pytest


@pytest.fixture(autouse=True)
def _recursion_limit_is_left_as_found():
    found = sys.getrecursionlimit()
    yield
    left = sys.getrecursionlimit()
    if left != found:
        sys.setrecursionlimit(found)
        pytest.fail(f"left the recursion limit at {left}, found {found}", pytrace=False)
