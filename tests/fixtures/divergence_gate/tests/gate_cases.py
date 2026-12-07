"""Fixture for tests/test_check_task.py: pytest nodes that exit 0 without passing."""

import pytest


def test_passes():
    pass


@pytest.mark.skip(reason="fixture")
def test_skipped():
    pass


@pytest.mark.xfail(reason="fixture")
def test_xfail():
    raise AssertionError


@pytest.mark.xfail(reason="fixture")
def test_xpass():
    pass


@pytest.mark.parametrize("value", [1, pytest.param(2, marks=pytest.mark.skip)])
def test_half_skipped(value):
    pass
