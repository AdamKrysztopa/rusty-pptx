"""`Chart.title` and `ChartData.title` are what `chart.chart_title.text_frame.text` answers in
python-pptx 1.0.2, `None` where `has_title` is false. Reading that property adds a `c:tx` where
there is none, so the oracle scripts read the XML; the values below are python-pptx's own, one
fresh chart per form (probe of `make_title_deck.py`'s forms)."""

from __future__ import annotations

import json
import pickle

import msgspec
import pytest
from rusty_pptx import _native, fast
from rusty_pptx.fast import msgspec as mirror_msgspec
from rusty_pptx.fast import pydantic as mirror_pydantic

from tests import child_watch
from tests.fast import support
from tests.fast.tree import to_tree

EXPECTED = {
    "no title": None,
    "one run": "Sales",
    "two paragraphs": "One\nTwo",
    "break": "One\vTwo",
    "field": "Page 7",
    "no paragraph": "",
    "empty paragraph": "",
    "no tx": "",
    "empty tx": "",
    "strRef with a cache": "",
    "strRef without a cache": "",
    "no title, deleted=0": None,
    "no title, deleted=1": None,
    "title, deleted=1": "Kept",
    "title, deleted without val": "Kept",
}
ORACLE_FP7 = support.REPO / "tests" / "fast" / "oracle_fp7.py"

PYTHON_PPTX = """
import json, sys
from pptx import Presentation
def read(chart):
    return chart.chart_title.text_frame.text if chart.has_title else None
prs = Presentation(sys.argv[1])
json.dump([read(s.shapes[0].chart) for s in prs.slides], sys.stdout)
"""


@pytest.fixture(scope="module")
def titles(tmp_path_factory):
    out = tmp_path_factory.mktemp("titles") / "titles.pptx"
    script = support.REPO / "tests" / "fast" / "make_title_deck.py"
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), str(out)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return out


@pytest.fixture(scope="module")
def broken(tmp_path_factory):
    out = tmp_path_factory.mktemp("titles") / "broken.pptx"
    script = support.REPO / "tests" / "fast" / "make_title_deck.py"
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), str(out), "broken"],
        support.ORACLE_TIMEOUT,
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return out


REFUSES = """
import json, sys
from pptx import Presentation
def read(chart):
    try:
        return chart.chart_title.text_frame.text
    except Exception as error:
        return type(error).__name__
prs = Presentation(sys.argv[1])
json.dump([read(s.shapes[0].chart) for s in prs.slides], sys.stdout)
"""


def test_a_title_run_without_its_text_is_reported_not_dropped(broken):
    verdict = child_watch.run(
        [support.oracle_python(), "-I", "-c", REFUSES, str(broken)],
        support.ORACLE_TIMEOUT,
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    assert json.loads(verdict.stdout) == ["InvalidXmlError", "Page "]

    deck = fast.parse(broken)
    assert of_deck(deck) == ["Good", "Page "]
    found = [(d.code, d.slide_index, d.path) for d in deck.diagnostics]
    assert found == [("chart-malformed", 0, (0,))]
    package = _native._fast_parse_via_package(broken, strict=False)
    assert support.first_difference(to_tree(deck), to_tree(package)) is None
    first, second = fast.chart_data(broken)
    assert [d.code for d in first.diagnostics] == ["chart-malformed"]
    assert second.diagnostics == ()
    with pytest.raises(fast.ParseError, match="a:t"):
        fast.parse(broken, strict=True)


def of_deck(deck):
    return [slide.shapes[0].chart.title for slide in deck.slides]


def test_the_expected_values_are_python_pptx_s(titles):
    verdict = child_watch.run(
        [support.oracle_python(), "-I", "-c", PYTHON_PPTX, str(titles)],
        support.ORACLE_TIMEOUT,
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    assert json.loads(verdict.stdout) == list(EXPECTED.values())


def test_both_the_tree_and_the_chart_export_report_them(titles):
    assert dict(zip(EXPECTED, of_deck(fast.parse(titles, strict=True)))) == EXPECTED
    exported = [c.title for c in fast.chart_data(titles)]
    assert dict(zip(EXPECTED, exported)) == EXPECTED


def test_the_oracle_scripts_read_the_same_without_changing_the_package(titles):
    support.differential(titles)
    found = support.run_oracle(titles, ORACLE_FP7, mode="charts")
    assert found["changed_parts"] == []
    assert [c["title"] for c in found["charts"]] == list(EXPECTED.values())


def test_every_form_of_the_result_carries_the_title(titles):
    deck = fast.parse(titles)
    wanted = list(EXPECTED.values())
    package = _native._fast_parse_via_package(titles, strict=False)
    assert support.first_difference(to_tree(deck), to_tree(package)) is None
    for blob in (deck.to_json(), fast.to_json(titles)):
        charts = [s["shapes"][0]["chart"] for s in json.loads(blob)["slides"]]
        assert [c["title"] for c in charts] == wanted
        assert list(charts[0])[-1] == "title"
    untagged = _native._fast_parse_json(titles)
    for made in (
        msgspec.json.decode(untagged, type=mirror_msgspec.Deck),
        mirror_pydantic.Deck.model_validate_json(untagged),
        mirror_msgspec.from_native(deck),
        mirror_pydantic.from_native(deck),
    ):
        assert of_deck(made) == wanted
    assert of_deck(pickle.loads(pickle.dumps(deck))) == wanted
    data = fast.chart_data(titles)
    assert [c.title for c in pickle.loads(pickle.dumps(data))] == wanted
