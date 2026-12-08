"""`to_markdown` list items: a paragraph with a bullet, nested under the items above it."""

from __future__ import annotations

import re

import pytest
from markdown_it import MarkdownIt
from rusty_pptx import fast

from tests import child_watch
from tests.fast import export_support as ex
from tests.fast import support

CORPUS = [*support.inputs(), *sorted((support.CORPUS / "vendored").glob("*.pptx"))]
LIST_MARKER = re.compile(r"(?m)^ *(?:- |1\. )")


@pytest.fixture(scope="module")
def decks(tmp_path_factory):
    out = tmp_path_factory.mktemp("markers")
    script = support.REPO / "tests" / "fast" / "make_bullet_deck.py"
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), str(out)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return {name: out / f"{name}.pptx" for name in ("chain", "faulty")}


def test_markdown_writes_a_bullet_as_a_list_item(decks):
    lines = fast.to_markdown(decks["chain"]).split("\n")
    wanted = [
        "- level 0",
        "  - level 1",
        "level 2",
        "- level 3",
        "1. from three",
        "- picture",
        "notes plain",
        "- notes styled",
        "- notes own",
        "| cell plain | - cell own | - cell styled |",
    ]
    assert [line for line in wanted if line not in lines] == []


def test_no_list_opens_four_or_more_spaces_deep(decks):
    """Four spaces after a blank line and outside a list are a code block."""
    nested = 0
    for path in (decks["chain"], decks["faulty"], *CORPUS):
        open_list = False
        for block in fast.to_markdown(path).split("\n\n"):
            marker = LIST_MARKER.match(block)
            if marker is None:
                open_list = False
                continue
            indent = len(marker[0]) - len(marker[0].lstrip(" "))
            assert open_list or indent < 4, (path.name, block)
            nested += open_list and indent > 0
            open_list = True
    assert nested > 100, nested


def test_markdown_differs_only_where_a_bullet_resolves(decks):
    marked = 0
    for path in (decks["chain"], decks["faulty"], *CORPUS):
        reference = ex.reference(path)
        for tables in (True, False):
            got = fast.to_markdown(path, notes=True, tables=tables)
            assert got == reference["markdown"][ex.key(True, tables)], path.name
        # Without tables every marker begins a line.
        bare = LIST_MARKER.sub("", got.replace("<!-- -->\n\n", ""))
        assert bare == reference["unmarked"], path.name
        marked += len(LIST_MARKER.findall(got))
    assert marked > 500, marked


@pytest.fixture(scope="module")
def listed(tmp_path_factory):
    out = tmp_path_factory.mktemp("lists") / "lists.pptx"
    script = support.REPO / "tests" / "fast" / "make_list_deck.py"
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), str(out)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return out


def rendered(markdown):
    """What a CommonMark reader sees: each list as (kind, start, parent item, items) in order,
    the number of code blocks and the table cells."""
    lists, cells, code = [], [], 0
    open_lists, open_items = [], []
    tokens = MarkdownIt("commonmark").enable("table").parse(markdown)
    for at, token in enumerate(tokens):
        if token.type in ("bullet_list_open", "ordered_list_open"):
            kind = token.type.split("_")[0]
            parent = open_items[-1] if open_items else None
            lists.append((kind, token.attrGet("start") or 1, parent, []))
            open_lists.append(lists[-1])
        elif token.type in ("bullet_list_close", "ordered_list_close"):
            open_lists.pop()
        elif token.type == "list_item_open":
            text = next(t.content for t in tokens[at:] if t.type == "inline")
            open_items.append(text)
            open_lists[-1][3].append(text)
        elif token.type == "list_item_close":
            open_items.pop()
        elif token.type in ("code_block", "fence"):
            code += 1
        elif token.type == "td_open" or token.type == "th_open":
            cells.append(tokens[at + 1].content)
    return lists, code, cells


def test_rendered_lists_end_at_frames_and_at_paragraphs_without_a_bullet(listed):
    first = fast.to_markdown(listed).split("## Slide 2")[0]
    lists, code, _ = rendered(first)
    assert code == 0
    assert lists == [
        ("ordered", 1, None, ["a1", "a2"]),
        ("ordered", 1, None, ["b1", "b2"]),
        ("ordered", 1, None, ["c1"]),
        ("ordered", 1, None, ["d1"]),
    ]


def test_a_line_break_inside_an_item_keeps_its_children(listed):
    second = fast.to_markdown(listed).split("## Slide 2")[1].split("## Slide 3")[0]
    lists, code, _ = rendered(second)
    assert code == 0
    broken, leading = "First<br><br>Second", "<br>leading"
    assert lists == [
        ("bullet", 1, None, ["top"]),
        ("bullet", 1, "top", [broken, leading]),
        ("bullet", 1, broken, ["under first"]),
        ("bullet", 1, leading, ["under leading"]),
    ]


def test_a_table_cell_renders_its_markers(listed):
    third = fast.to_markdown(listed).split("## Slide 3")[1]
    lists, _, cells = rendered(third)
    assert lists == []
    assert cells == ["1. First<br>2. Second", "- a<br>- b"]
