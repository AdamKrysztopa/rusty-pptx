"""Verify the OPC test helpers import without modifying the module search path."""

import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[1]


def test_opc_imports_do_not_change_the_search_path():
    code = """
import sys
sys.path.insert(0, sys.argv[1])
before = sys.path[:]
import tests.opc.test_source_kinds
assert sys.path == before, [entry for entry in sys.path if entry not in before]
"""
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(REPO)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert done.returncode == 0, (done.stdout, done.stderr)
