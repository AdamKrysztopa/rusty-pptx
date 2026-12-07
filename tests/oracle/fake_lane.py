"""Pytest plugin for the harness's own tests: the candidate lane against the synthetic libraries.

    pytest -p tests.oracle.fake_lane --oracle-contracts DIR tests/oracle/planted/planted_cases.py

`RUSTY_PPTX_FAKE_SIDES` is `ab` (oracle fakelib_a, candidate fakelib_b: they differ) or `aa`; the
`--oracle-self` and `--perturb` lanes run fakelib_a on both sides.
"""

import os
import pathlib
import sys

import pytest

from tests.oracle.harness import Side

FAKES = str(pathlib.Path(__file__).resolve().with_name("fakes"))


def _fake(root):
    return Side(
        root,
        sys.executable,
        root,
        require_site_packages=False,
        extra_path=[FAKES],
    )


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    d = config._differential
    sides = os.environ.get("RUSTY_PPTX_FAKE_SIDES", "ab")
    d.oracle = _fake("fakelib_a")
    d.candidate = _fake("fakelib_" + (sides[1] if d.lane == "candidate" else "a"))
    d.verify_candidate = lambda: None
