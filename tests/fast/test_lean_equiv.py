"""The lean reader (`fast.parse`) and the `Package` reader give the same deck."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import threading

import pytest
from rusty_pptx import _native, fast

from tests.fast import support
from tests.fast.test_parse_oracle import ids
from tests.fast.tree import to_tree

PACKAGE = _native._fast_parse_via_package

DIFFERENT = {}
"""Inputs where the readers may differ: a part the parse never reads is corrupt (the `Package`
reader fails on it, the lean one does not). Named with the reason; none in the corpus today."""


def outcome(read, source, strict=False):
    try:
        return {"kind": "ok", "value": to_tree(read(source, strict=strict))}
    except fast.ParseError as error:
        return {"kind": "error", "value": str(error)}


def assert_same_outcome(path, strict):
    lean = outcome(fast.parse, path, strict)
    package = outcome(PACKAGE, path, strict)
    if path.name in DIFFERENT:
        assert lean != package, f"{path.name} no longer differs: {DIFFERENT[path.name]}"
        return
    found = support.first_difference(lean, package)
    assert found is None, found


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_lean_tree_equals_the_package_tree(path):
    assert_same_outcome(path, False)


@pytest.mark.parametrize("path", support.inputs(), ids=ids(support.inputs()))
def test_lean_strict_outcome_equals_the_package_outcome(path):
    assert_same_outcome(path, True)


def test_generated_deck_reads_alike(generated):
    assert_same_outcome(generated, False)
    assert_same_outcome(generated, True)


def test_diagnostics_are_compared_in_order(generated):
    for path in [*support.inputs(), generated]:
        lean = fast.parse(path).diagnostics
        package = PACKAGE(path).diagnostics
        assert [to_tree(d) for d in lean] == [to_tree(d) for d in package]


def test_the_comparison_sees_a_planted_difference():
    lean = to_tree(fast.parse(support.CHARTS))
    package = to_tree(PACKAGE(support.CHARTS))
    package["slides"][0]["shapes"][0]["name"] += "!"
    assert support.first_difference(lean, package) is not None


def test_the_corpus_inventory_is_complete():
    found = {
        tier: len(list((support.CORPUS / tier).rglob("*.pptx")))
        for tier in support.CORPUS_INVENTORY
    }
    assert found == support.CORPUS_INVENTORY
    assert len(support.inputs()) == sum(found.values()) + support.EXTRA_INPUTS


def test_every_deck_of_the_inventory_is_compared():
    compared = []
    for path in support.inputs():
        lean = outcome(fast.parse, path)
        assert lean["kind"] == "ok", f"{path.name}: {lean['value']}"
        assert support.first_difference(lean, outcome(PACKAGE, path)) is None
        compared.append(path.name)
    assert (
        len(compared) == sum(support.CORPUS_INVENTORY.values()) + support.EXTRA_INPUTS
    )


@pytest.mark.parametrize("workers", [1, 2, 8])
def test_the_worker_count_does_not_change_the_tree(workers):
    expected = to_tree(PACKAGE(support.DECK300))
    deck, _ = _native._fast_parse_timed(str(support.DECK300), workers=workers)
    assert support.first_difference(to_tree(deck), expected) is None


@pytest.mark.parametrize("workers", [1, 2, 8])
def test_the_requested_workers_are_the_threads_that_extract(workers):
    threads = _native._fast_parse_threads(str(support.DECK300), workers=workers)
    if workers == 1:
        assert threads == 1
    else:
        assert 2 <= threads <= workers


def test_the_default_parse_uses_more_than_one_thread_on_a_large_deck():
    if (os.cpu_count() or 1) < 2:
        pytest.skip("one CPU")
    assert _native._fast_parse_threads(str(support.DECK300)) > 1


def test_every_input_type_reads_alike():
    data = support.DECK300.read_bytes()
    expected = to_tree(fast.parse(support.DECK300))
    sources = [data, bytearray(data), memoryview(data), io.BytesIO(data)]
    for source in sources:
        assert support.first_difference(to_tree(fast.parse(source)), expected) is None


def test_threads_parsing_at_once_agree():
    expected = to_tree(fast.parse(support.DECK300))
    results: list = [None] * 8
    errors: list = []

    def work(i):
        try:
            results[i] = to_tree(fast.parse(support.DECK300))
        except Exception as error:  # noqa: BLE001 - a worker's failure is the result
            errors.append(error)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert all(support.first_difference(r, expected) is None for r in results)


FORK = """
import os, sys
from rusty_pptx import fast
from tests.fast.tree import to_tree
path = sys.argv[1]
before = to_tree(fast.parse(path))
pid = os.fork()
if pid == 0:
    try:
        os._exit(0 if to_tree(fast.parse(path)) == before else 1)
    except BaseException:
        os._exit(2)
_, status = os.waitpid(pid, 0)
sys.exit(os.waitstatus_to_exitcode(status))
"""


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no fork")
def test_a_child_forked_after_a_parse_can_parse():
    done = subprocess.run(
        [sys.executable, "-c", FORK, str(support.DECK300)],
        cwd=support.REPO,
        env={**os.environ, "PYTHONPATH": str(support.REPO)},
        timeout=120,
        check=False,
        capture_output=True,
    )
    assert done.returncode == 0, done.stderr.decode()[-2000:]
