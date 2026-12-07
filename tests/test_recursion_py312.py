"""CPython 3.12 counts C recursion apart from the frame limit and stops it at 10000 units, so under a
raised frame limit python-pptx 1.0.2 stops there. 3.13 segfaults on the same chain and 3.14 stops
where the stack ends (DIV-102), so this agreement is 3.12's alone."""

from __future__ import annotations

import subprocess
import sys
from platform import machine

import pytest

PLACEHOLDERS = r"""
import importlib, sys
root, links = sys.argv[1], int(sys.argv[2])
ph = importlib.import_module(root + ".shapes.placeholder")
autoshape = importlib.import_module(root + ".shapes.autoshape")
element = importlib.import_module(root + ".oxml").parse_xml(
    '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    "<p:nvSpPr/><p:spPr/></p:sp>"
)

class Link(ph._InheritsDimensions, autoshape.Shape):
    _base_placeholder = None

chain = [Link(element, None) for _ in range(links)]
for first, second in zip(chain, chain[1:]):
    first._base_placeholder = second
sys.setrecursionlimit(int(sys.argv[3]))
try:
    print("returned", chain[0].height)
except RecursionError:
    print("RecursionError")
"""


# First failing length at limit 100000 on 3.12.16: 4996 in python-pptx, 4993 in rusty_pptx.
@pytest.mark.skipif(
    sys.version_info[:2] != (3, 12), reason="CPython 3.12's C recursion limit"
)
@pytest.mark.parametrize(
    "links, outcome",
    [(4900, "returned None"), (5100, "RecursionError"), (10000, "RecursionError")],
)
def test_a_deep_placeholder_chain_stops_where_upstream_stops(links, outcome):
    for root in ("pptx", "rusty_pptx"):
        assert _placeholder_outcome(root, links, 100000) == outcome


def _placeholder_outcome(root, links, limit):
    done = subprocess.run(
        [sys.executable, "-I", "-c", PLACEHOLDERS, root, str(links), str(limit)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, (root, links, done.stderr)
    return done.stdout.strip()


def test_div_298_placeholder_c_recursion_boundary():
    returned, raised = "returned None", "RecursionError"
    if (
        sys.version_info[:3] == (3, 12, 16)
        and sys.platform == "darwin"
        and machine() == "arm64"
    ):
        limit = 100000
        cases = [
            (4992, returned, returned),
            *((links, returned, raised) for links in (4993, 4994, 4995)),
            (4996, raised, raised),
        ]
    else:
        limit = 256
        cases = [(10, returned, returned), (300, raised, raised)]
    for links, oracle, candidate in cases:
        assert _placeholder_outcome("pptx", links, limit) == oracle, (limit, links)
        assert _placeholder_outcome("rusty_pptx", links, limit) == candidate, (
            limit,
            links,
        )
