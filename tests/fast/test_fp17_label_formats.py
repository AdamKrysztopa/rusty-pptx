"""The data-label number formats of `fast.chart_data`, on the decks of `make_label_deck.py`.
Expected values come from the XML."""

from __future__ import annotations

import pickle

import pytest
from rusty_pptx import fast
from rusty_pptx.fast import msgspec as mirror_msgspec
from rusty_pptx.fast import pydantic as mirror_pydantic

from tests import child_watch
from tests.fast import support
from tests.fast.tree import to_tree

ORACLE_FP7 = support.REPO / "tests" / "fast" / "oracle_fp7.py"
CACHES = ("cat", "val", "yVal", "xVal", "bubbleSize")

# (path under the chart frame, source, code, source_linked); per plot the cache formats come
# first, in series order, then the label formats in the order of the XML
BAR = [
    ((0, 0), "val", "0.000", None),
    ((0, 1), "val", "General", None),
    ((0, 0, 2), "dLbl", "#,##0", True),
    ((0, 0, 1), "dLbl", "", True),
    ((0, 0), "dLbls", "0%", None),
    ((0, 1, 2), "dLbl", "General", False),
    ((0,), "dLbls", "0.0", False),
]
XY = [
    ((0, 0), "yVal", "General", None),
    ((0, 0), "xVal", "General", None),
    ((0, 0), "dLbls", "0.00E+00", False),
]
# the first series in the file is the second one of the plot
REORDERED = [
    ((0, 0), "val", "General", None),
    ((0, 1), "val", "0.000", None),
    ((0, 1), "dLbls", "first in the file", None),
    ((0, 0), "dLbls", "second in the file", None),
    ((0,), "dLbls", "plot", None),
]


@pytest.fixture(scope="module")
def decks(tmp_path_factory):
    out = tmp_path_factory.mktemp("labels")
    script = support.REPO / "tests" / "fast" / "make_label_deck.py"
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), str(out)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    names = ("labels", "faulty", "reordered", "area3d")
    return {name: out / f"{name}.pptx" for name in names}


def entries(chart):
    return [
        (f.path[len(chart.path) :], f.source, f.code, f.source_linked)
        for f in chart.number_formats
    ]


def test_label_formats_sit_among_the_cache_formats(decks):
    bar, xy = fast.chart_data(decks["labels"])
    assert entries(bar) == BAR
    assert entries(xy) == XY
    assert bar.diagnostics == xy.diagnostics == ()


def test_label_formats_follow_the_file_and_keep_the_series_paths(decks):
    (chart,) = fast.chart_data(decks["reordered"])
    assert entries(chart) == REORDERED
    assert chart.diagnostics == ()


def test_series_and_point_labels_do_not_wait_for_a_series_reader(decks):
    (chart,) = fast.chart_data(decks["area3d"])
    assert [plot.series for plot in chart.plots] == [()]
    assert [e for e in entries(chart) if e[1] not in CACHES] == [
        ((0, 0, 0), "dLbl", "0.00", None),
        ((0, 0), "dLbls", "0%", None),
        ((0,), "dLbls", "0.0%", None),
    ]
    assert [d.code for d in chart.diagnostics] == ["chart-unknown-plot"]


def test_the_cache_entries_are_what_they_were(decks):
    for chart in fast.chart_data(decks["labels"]):
        caches = [e for e in entries(chart) if e[1] in CACHES]
        assert [e[3] for e in caches] == [None] * len(caches)
        assert caches == [e for e in BAR + XY if e[1] in CACHES and e in entries(chart)]


def test_what_cannot_be_read_is_skipped_and_reported(decks):
    (chart,) = fast.chart_data(decks["faulty"])
    assert [e for e in entries(chart) if e[1] not in CACHES] == [
        ((0, 0, 1), "dLbl", "kept", None)
    ]
    assert [d.code for d in chart.diagnostics] == [
        *["chart-malformed"] * 4,
        "bad-enum",
        "chart-malformed",
    ]
    fast.parse(decks["faulty"], strict=True)


@pytest.mark.parametrize("name", ["labels", "faulty", "reordered"])
def test_the_oracle_script_reads_the_same_formats(decks, name):
    found = support.run_oracle(decks[name], ORACLE_FP7, mode="charts")
    assert found["changed_parts"] == []
    candidate = [to_tree(c)["number_formats"] for c in fast.chart_data(decks[name])]
    assert candidate == [c["number_formats"] for c in found["charts"]]
    support.differential(decks[name])


def test_every_form_of_a_format_carries_source_linked(decks):
    data = fast.chart_data(decks["labels"])
    again = pickle.loads(pickle.dumps(data))
    assert [entries(c) for c in again] == [BAR, XY]
    for module in (mirror_msgspec, mirror_pydantic):
        assert [entries(module.from_native(c)) for c in data] == [BAR, XY]
    first = next(f for f in data[0].number_formats if f.source == "dLbl")
    assert to_tree(first) == {
        "_": "ChartNumberFormat",
        "path": [*data[0].path, 0, 0, 2],
        "source": "dLbl",
        "code": "#,##0",
        "source_linked": True,
    }
