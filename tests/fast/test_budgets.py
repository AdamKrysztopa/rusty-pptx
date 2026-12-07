"""Every limit raises `ParseError`, with and without `strict`."""

from __future__ import annotations

import re

import pytest
from rusty_pptx import fast

from tests.fast import support

CHARTS = support.CHARTS
MAX_ARCHIVE_BYTES = 512 << 20
MAX_GROUP_DEPTH = 64
MAX_CHART_POINTS = 1_000_000


def nested(depth: int) -> bytes:
    return (
        b'<p:grpSp><p:nvGrpSpPr><p:cNvPr id="9" name="g"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        * depth
        + b"</p:grpSp>" * depth
    )


def with_groups(base, depth: int) -> bytes:
    def edit(data: bytes) -> bytes:
        marker = b"</p:spTree>"
        assert data.count(marker) == 1
        return data.replace(marker, nested(depth) + marker)

    return support.rewrite(base, {"ppt/slides/slide1.xml": edit})


def test_group_depth_at_the_limit_parses_and_one_over_is_a_parse_error(generated):
    deck = fast.parse(with_groups(generated, MAX_GROUP_DEPTH))
    node = deck.slides[0].shapes[-1]
    depth = 1
    while node.shapes:
        node, depth = node.shapes[0], depth + 1
    assert depth == MAX_GROUP_DEPTH
    for strict in (False, True):
        with pytest.raises(fast.ParseError, match="nested groups"):
            fast.parse(with_groups(generated, MAX_GROUP_DEPTH + 1), strict=strict)


def with_point_count(count: str) -> bytes:
    def edit(data: bytes) -> bytes:
        found = re.search(rb'<c:ptCount val="3"/>', data)
        assert found, "the fixture's bar chart changed"
        assert b"<c:stockChart/>" in data
        data = data.replace(b"<c:stockChart/>", b"")
        found = re.search(rb'<c:ptCount val="3"/>', data)
        return (
            data[: found.start()]
            + f'<c:ptCount val="{count}"/>'.encode()
            + data[found.end() :]
        )

    name = next(
        n
        for n in support_members()
        if n.startswith("ppt/charts/chart") and n.endswith(".xml")
    )
    return support.rewrite(CHARTS, {name: edit})


def support_members():
    import zipfile

    with zipfile.ZipFile(CHARTS) as z:
        return z.namelist()


@pytest.mark.parametrize(
    "count", [str(MAX_CHART_POINTS + 1), "99999999999999999999999"]
)
def test_a_chart_cache_count_over_the_limit_is_a_parse_error(count):
    for strict in (False, True):
        with pytest.raises(fast.ParseError, match="limit"):
            fast.parse(with_point_count(count), strict=strict)


def test_a_file_over_the_size_limit_is_a_parse_error_before_it_is_read(tmp_path):
    sparse = tmp_path / "big.pptx"
    with open(sparse, "wb") as f:
        f.truncate(MAX_ARCHIVE_BYTES + 1)
    with pytest.raises(fast.ParseError, match="byte limit"):
        fast.parse(sparse)


def test_a_stream_over_the_size_limit_is_a_parse_error_while_it_is_read():
    class Endless:
        chunk = bytes(65536)
        calls = 0

        def read(self, n=-1):
            Endless.calls += 1
            return self.chunk

    with pytest.raises(fast.ParseError, match="byte limit"):
        fast.parse(Endless())
    assert Endless.calls <= MAX_ARCHIVE_BYTES // 65536 + 2
