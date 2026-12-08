"""The requested reader features together, from one `fast.parse` in a process that never imports
python-pptx (`reader_features.py`)."""

from __future__ import annotations

import json
import sys

import pytest

from tests import child_watch
from tests.fast import support

SCRIPT = support.REPO / "tests" / "fast" / "reader_features.py"
VENDORED = support.CORPUS / "vendored"

# the sequence Bar_List's author typed; its data part stores the connections out of order
BAR_LIST = [
    [0, "One"],
    [1, "Eleven"],
    [1, "Twelve"],
    [1, "Thirteen"],
    [0, "Two"],
    [1, "Twenty-one"],
    [1, "Twenty-two"],
    [0, "Three"],
    [0, "Four"],
    [1, "Forty-one"],
    [1, "Forty-two"],
]


def make(tmp_path_factory, script, name):
    out = tmp_path_factory.mktemp("features") / name
    if not out.suffix:
        out.mkdir()
    verdict = child_watch.run(
        [
            support.oracle_python(),
            "-I",
            str(support.REPO / "tests/fast" / script),
            str(out),
        ],
        support.ORACLE_TIMEOUT,
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return out


def run(mode, path):
    verdict = child_watch.run(
        [sys.executable, "-I", str(SCRIPT), mode, str(path)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return json.loads(verdict.stdout)


def test_one_parse_gives_every_fact_by_slide_id(tmp_path_factory):
    got = run("facts", make(tmp_path_factory, "make_feature_deck.py", "features.pptx"))
    assert got["sections"] == [["Start", [256]], ["Rest", [257]]]
    first, second = got["slides"]["256"], got["slides"]["257"]
    assert (first["hidden"], second["hidden"]) == (True, False)
    assert (first["hidden_shapes"], second["hidden_shapes"]) == ([], [3])
    assert second["alt"] == {"2": ["a green square", "square"]}
    assert second["chart_titles"] == ["Revenue"]


def test_label_formats_come_from_chart_data(tmp_path_factory):
    out = make(tmp_path_factory, "make_label_deck.py", "labels")
    got = run("labels", out / "labels.pptx")
    assert ["dLbls", "0%", None] in got and ["dLbl", "#,##0", True] in got


def test_smartart_text_comes_through_read_part_in_its_authored_order():
    slides = run("facts", VENDORED / "Bar_List.pptx")["slides"]
    assert [d for s in slides.values() for d in s["smartart"]] == [BAR_LIST]


def test_every_diagram_of_a_real_deck_is_read():
    slides = run("facts", VENDORED / "60810.pptx")["slides"]
    diagrams = [d for s in slides.values() for d in s["smartart"]]
    assert len(diagrams) == 4
    assert all(len(nodes) >= 4 and all(text for _, text in nodes) for nodes in diagrams)


def test_a_run_that_parses_twice_fails(tmp_path):
    source = SCRIPT.read_text("utf-8")
    once = "    deck = fast.parse(path)\n"
    assert source.count(once) == 1
    planted = tmp_path / "planted.py"
    planted.write_text(source.replace(once, once + "    fast.parse(path)\n"), "utf-8")
    verdict = child_watch.run(
        [sys.executable, "-I", str(planted), "facts", str(VENDORED / "Bar_List.pptx")],
        support.ORACLE_TIMEOUT,
    )
    assert verdict.kind != "ok"
    assert "AssertionError: ['parse', 'parse']" in verdict.stderr, verdict.stderr[
        -2000:
    ]


# an optional import that fails and is caught, as the reader's own start-up could make
CAUGHT = """
class Absent:
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] == "pptx":
            raise ImportError(name)


sys.meta_path.insert(1, Absent())
try:
    import pptx
except ImportError:
    pass
"""


@pytest.mark.parametrize(
    "before, planted_code",
    [
        ("    mode, deck = sys.argv[1:]\n", "    import pptx.util\n"),
        ("from rusty_pptx import fast", CAUGHT),
    ],
    ids=["while reading", "caught at start-up"],
)
def test_a_run_that_imports_python_pptx_fails(tmp_path, before, planted_code):
    source = SCRIPT.read_text("utf-8")
    assert source.count(before) == 1
    planted = tmp_path / "planted.py"
    at = source.index(before)
    if before.endswith("\n"):
        at += len(before)
    planted.write_text(source[:at] + planted_code + source[at:], "utf-8")
    verdict = child_watch.run(
        [sys.executable, "-I", str(planted), "facts", str(VENDORED / "Bar_List.pptx")],
        support.ORACLE_TIMEOUT,
    )
    assert verdict.kind != "ok"
    assert "AssertionError: ['pptx'" in verdict.stderr, verdict.stderr[-2000:]
