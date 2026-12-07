"""`chart_data` and `parse(effective=True)` read the same through the lean reader, the `Package`
reader and any worker count."""

from __future__ import annotations

import os

import pytest
from rusty_pptx import _native, fast

from tests.fast import support
from tests.fast.tree import to_tree

PACKAGE_CHARTS = _native._fast_chart_data_via_package
PACKAGE_DECK = _native._fast_parse_via_package


@pytest.mark.parametrize("workers", [1, 2, 8])
def test_chart_data_reads_alike_on_any_worker_count(fp7_charts, workers):
    expected = to_tree(PACKAGE_CHARTS(str(fp7_charts)))
    assert expected
    found, _ = _native._fast_chart_data_threads(str(fp7_charts), workers=workers)
    assert support.first_difference(to_tree(found), expected) is None
    assert to_tree(fast.chart_data(fp7_charts)) == expected


@pytest.mark.parametrize("workers", [1, 2, 8])
def test_the_requested_workers_are_the_threads_that_read_charts(workers):
    found, threads = _native._fast_chart_data_threads(
        str(support.DECK300), workers=workers
    )
    assert to_tree(found) == to_tree(PACKAGE_CHARTS(str(support.DECK300)))
    if workers == 1:
        assert threads == 1
    else:
        assert 1 <= threads <= workers


def test_the_default_chart_export_uses_more_than_one_thread_on_a_large_deck():
    if (os.cpu_count() or 1) < 2:
        pytest.skip("one CPU")
    _, threads = _native._fast_chart_data_threads(str(support.DECK300))
    assert threads > 1


@pytest.mark.parametrize("workers", [1, 2, 8])
@pytest.mark.parametrize("strict", [False, True])
def test_effective_values_read_alike_on_the_lean_reader(fp7_fonts, workers, strict):
    expected = to_tree(PACKAGE_DECK(str(fp7_fonts), strict=strict, effective=True))
    deck, _ = _native._fast_parse_timed(
        str(fp7_fonts), strict=strict, effective=True, workers=workers
    )
    assert support.first_difference(to_tree(deck), expected) is None
    assert to_tree(fast.parse(fp7_fonts, strict=strict, effective=True)) == expected
    plain = to_tree(fast.parse(fp7_fonts, strict=strict))
    assert plain != expected


@pytest.mark.parametrize("workers", [1, 8])
def test_effective_values_on_a_large_deck_do_not_depend_on_the_worker_count(workers):
    expected = to_tree(PACKAGE_DECK(str(support.DECK300), effective=True))
    deck, _ = _native._fast_parse_timed(
        str(support.DECK300), effective=True, workers=workers
    )
    assert support.first_difference(to_tree(deck), expected) is None
