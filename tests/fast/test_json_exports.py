"""`fast.to_json`, `Deck.to_dict` and `Deck.to_json` carry the tree of `fast.parse`."""

from __future__ import annotations

import collections
import json
import math
import re
import zipfile

import pytest
from rusty_pptx import fast

from tests.fast import support
from tests.fast.fields import FIELDS
from tests.fast.tree import to_tree

INDENTS = (0, 1, 2, 8, 32)


def ids(paths):
    return [str(p.relative_to(support.REPO)) for p in paths]


def inputs():
    return support.inputs()


def ordered(data: bytes):
    return json.loads(data, object_pairs_hook=collections.OrderedDict)


def order_problem(node, where="tree"):
    """The first object whose keys are not `_` followed by the schema fields of its class."""
    if isinstance(node, dict):
        name = node.get("_")
        if name is not None and list(node) != ["_", *FIELDS[name]]:
            return f"{where}: {list(node)} for {name}"
        for key, value in node.items():
            found = order_problem(value, f"{where}.{key}")
            if found:
                return found
    elif isinstance(node, list):
        for at, item in enumerate(node):
            found = order_problem(item, f"{where}[{at}]")
            if found:
                return found
    return None


def squeeze(text: str) -> str:
    """`text` without the line feeds and spaces that sit outside its strings."""
    out, inside, escaped = [], False, False
    for ch in text:
        if inside:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                inside = False
        elif ch == '"':
            inside = True
            out.append(ch)
        elif ch not in "\n ":
            out.append(ch)
    return "".join(out)


def never(name):
    raise AssertionError(f"{name} in JSON")


def load(data: bytes):
    return json.loads(data.decode("utf-8"), parse_constant=never)


@pytest.mark.parametrize("path", inputs(), ids=ids(inputs()))
def test_json_decodes_to_the_tree_of_parse_in_schema_order(path):
    data = fast.to_json(path)
    assert isinstance(data, bytes)
    assert not data.startswith(b"\xef\xbb\xbf") and not data.endswith(b"\n")
    tree = to_tree(fast.parse(path))
    assert support.first_difference(load(data), tree) is None
    assert order_problem(ordered(data)) is None


@pytest.mark.parametrize("path", inputs(), ids=ids(inputs()))
def test_deck_methods_carry_the_same_tree(path):
    deck = fast.parse(path)
    tree = to_tree(deck)
    plain = deck.to_dict()
    assert support.first_difference(plain, tree) is None
    assert list(plain) == ["_", *FIELDS["Deck"]]
    data = deck.to_json()
    assert isinstance(data, bytes)
    assert support.first_difference(load(data), tree) is None
    assert order_problem(ordered(data)) is None
    assert data == json.dumps(
        plain, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


@pytest.mark.parametrize("path", inputs(), ids=ids(inputs()))
@pytest.mark.parametrize("indent", INDENTS)
def test_indented_json_is_the_compact_tree_with_layout_whitespace(path, indent):
    compact = fast.to_json(path)
    data = fast.to_json(path, indent=indent)
    assert support.first_difference(load(data), load(compact)) is None
    assert order_problem(ordered(data)) is None
    assert squeeze(data.decode("utf-8")) == compact.decode("utf-8")
    step = indent or 1
    for line in data.decode("utf-8").split("\n")[1:]:
        lead = len(line) - len(line.lstrip(" "))
        assert lead % step == 0 if indent else lead == 0, (indent, line[:40])


def generated_decks(generated, exports_deck):
    return [generated, exports_deck]


def test_generated_decks_cover_the_cases_the_exports_must_keep(generated, exports_deck):
    for path in generated_decks(generated, exports_deck):
        tree = to_tree(fast.parse(path))
        data = fast.to_json(path)
        assert support.first_difference(load(data), tree) is None
    generated_tree = load(fast.to_json(generated))
    ids_seen = [
        s["shape_id"] for s in support.walk(generated_tree) if s.get("_") == "Shape"
    ]
    assert len(ids_seen) != len(set(ids_seen)), "duplicate shape ids"
    paths = {
        tuple(s["path"]) for s in support.walk(generated_tree) if s.get("_") == "Shape"
    }
    assert any(len(p) >= 3 for p in paths), "a path three steps deep"
    notes = [s for s in support.walk(generated_tree) if s.get("_") == "Notes"]
    assert notes and any(n["text_frame"] for n in notes)
    assert any(
        s["x_values"] is None
        for s in support.walk(generated_tree)
        if s.get("_") == "Series"
    )
    assert generated_tree["core_properties"]["created"] == "2020-01-02T03:04:05"
    text = fast.to_json(exports_deck).decode("utf-8")
    assert "Zażółć gęślą jaźń 😀" in text and "\\u000b" in text
    assert all(ord(c) >= 0x20 for c in text)


def without_core_properties() -> bytes:
    def drop(data: bytes) -> bytes:
        cut = re.sub(rb"<Relationship [^>]*core-properties[^>]*/>", b"", data)
        assert cut != data
        return cut

    return support.rewrite(support.CHARTS, {"_rels/.rels": drop})


def test_datetimes_are_naive_iso_when_present_and_null_when_absent(generated):
    seen = {"no properties": 0, "absent": 0, "present": 0}
    for path in [*inputs(), generated, without_core_properties()]:
        deck = fast.parse(path)
        written = load(fast.to_json(path))["core_properties"]
        if deck.core_properties is None:
            assert written is None
            seen["no properties"] += 1
            continue
        for field in ("created", "modified", "last_printed"):
            value = getattr(deck.core_properties, field)
            if value is None:
                assert written[field] is None
                seen["absent"] += 1
            else:
                assert written[field] == value.isoformat()
                assert value.tzinfo is None
                seen["present"] += 1
    assert all(seen.values()), seen
    props = load(fast.to_json(generated))["core_properties"]
    assert props["created"] == "2020-01-02T03:04:05"
    assert props["revision"] == 10**20 and isinstance(props["revision"], int)


def test_sparse_chart_slots_are_null():
    tree = load(fast.to_json(support.CHARTS))
    sparse = [
        s["values"]
        for s in support.walk(tree)
        if s.get("_") == "Series" and None in s["values"] and s["values"] != [None]
    ]
    assert sparse and any(v is not None for v in sparse[0])


def chart_member():
    with zipfile.ZipFile(support.CHARTS) as z:
        return next(n for n in z.namelist() if n.startswith("ppt/charts/chart"))


def with_values(values: list[str]) -> bytes:
    """The charts deck with the first series' value cache replaced by `values`."""

    def edit(data: bytes) -> bytes:
        marker = b"<c:val>"
        start = data.index(marker)
        end = data.index(b"</c:val>", start)
        pts = "".join(
            f'<c:pt idx="{i}"><c:v>{v}</c:v></c:pt>' for i, v in enumerate(values)
        )
        cache = (
            "<c:numRef><c:f>S!A1</c:f><c:numCache><c:formatCode>General</c:formatCode>"
            f'<c:ptCount val="{len(values)}"/>{pts}</c:numCache></c:numRef>'
        )
        return data[: start + len(marker)] + cache.encode() + data[end:]

    return support.rewrite(support.CHARTS, {chart_member(): edit})


def first_series(deck):
    for slide in deck.slides:
        for shape in slide.shapes:
            if shape.chart is not None and shape.chart.plots:
                for plot in shape.chart.plots:
                    if plot.series:
                        return plot.series[0]
    raise AssertionError("no series")


NUMBERS = [
    "0.1",
    "-0",
    "5e-324",
    "1.7976931348623157e308",
    "123456789.12345678",
    "1e16",
    "3",
]


def test_floats_survive_exactly_with_signed_zero_and_a_float_token():
    blob = with_values(NUMBERS)
    expected = [float(n) for n in NUMBERS]
    assert first_series(fast.parse(blob)).values == tuple(expected)
    data = fast.to_json(blob)
    found = next(
        s for s in support.walk(load(data)) if s.get("_") == "Series" and s["values"]
    )
    assert [type(v) for v in found["values"]] == [float] * len(NUMBERS)
    assert found["values"] == expected
    assert math.copysign(1.0, found["values"][1]) == -1.0
    for plain in (fast.parse(blob).to_dict(), load(fast.parse(blob).to_json())):
        series = next(
            s for s in support.walk(plain) if s.get("_") == "Series" and s["values"]
        )
        assert series["values"] == expected
        assert math.copysign(1.0, series["values"][1]) == -1.0


def test_non_finite_cache_points_are_none_with_a_diagnostic_in_every_export():
    blob = with_values(["NaN", "inf", "-Infinity", "1e999", "2.5"])
    deck = fast.parse(blob)
    assert first_series(deck).values == (None, None, None, None, 2.5)
    assert [d.code for d in deck.diagnostics].count("chart-bad-number") == 1
    for data in (fast.to_json(blob), fast.to_json(blob, indent=2), deck.to_json()):
        series = next(
            s
            for s in support.walk(load(data))
            if s.get("_") == "Series" and s["values"]
        )
        assert series["values"] == [None, None, None, None, 2.5]
    assert load(fast.to_json(blob)) == load(deck.to_json())
    with pytest.raises(fast.ParseError, match="chart-bad-number"):
        fast.parse(blob, strict=True)


def test_to_dict_returns_fresh_containers_each_call_and_a_mutation_changes_nothing():
    deck = fast.parse(support.DECK300)
    before = to_tree(deck)
    first = deck.to_dict()
    second = deck.to_dict()
    assert first == second and first is not second
    assert first["slides"] is not second["slides"]
    first["slides"].append("junk")
    first["slides"][0]["shapes"].clear()
    first["slides"][0]["name"] = "changed"
    first["parts"][0]["relationships"].append(1)
    first["diagnostics"].append(1)
    assert to_tree(deck) == before
    assert deck.to_dict() == second
    assert deck.slides[0].name != "changed" and len(deck.slides[0].shapes) > 0


def test_plain_trees_hold_only_json_types():
    plain = fast.parse(support.CHARTS).to_dict()

    def check(node):
        assert type(node) in (dict, list, str, int, float, bool, type(None)), type(node)
        if isinstance(node, dict):
            assert all(type(k) is str for k in node)
            for v in node.values():
                check(v)
        elif isinstance(node, list):
            for v in node:
                check(v)

    check(plain)


@pytest.mark.parametrize("bad", [-1, 33, 10**30, -(10**30)])
def test_indent_out_of_range_is_a_value_error(bad):
    with pytest.raises(ValueError):
        fast.to_json(support.CHARTS, indent=bad)


@pytest.mark.parametrize("bad", ["2", 2.0, True, False, [2], b"2", object()])
def test_indent_of_another_type_is_a_type_error(bad):
    with pytest.raises(TypeError):
        fast.to_json(support.CHARTS, indent=bad)


def test_indent_is_checked_before_the_source_is_touched(tmp_path):
    class Spy:
        calls = 0

        def read(self, n=-1):
            Spy.calls += 1
            return b""

    for bad, error in ((99, ValueError), ("x", TypeError)):
        with pytest.raises(error):
            fast.to_json(Spy(), indent=bad)
        with pytest.raises(error):
            fast.to_json(tmp_path / "missing.pptx", indent=bad)
        with pytest.raises(error):
            fast.to_json(3, indent=bad)
    assert Spy.calls == 0


def test_indent_is_keyword_only_and_zero_still_breaks_lines():
    with pytest.raises(TypeError):
        fast.to_json(support.CHARTS, 2)
    assert fast.to_json(support.CHARTS, indent=None) == fast.to_json(support.CHARTS)
    text = fast.to_json(support.CHARTS, indent=0).decode("utf-8")
    assert "\n" in text and not text.startswith(" ") and "\n " not in text


def scatter_with_negative_zero_x(tmp_path):
    """The charts deck with `-0` as the first X point of its first scatter series."""

    def edit(data: bytes) -> bytes:
        start = data.index(b"<c:xVal>")
        at = data.index(b"<c:v>", start)
        end = data.index(b"</c:v>", at)
        return data[: at + len(b"<c:v>")] + b"-0" + data[end:]

    blob = support.rewrite(support.CHARTS, {"ppt/charts/chart3.xml": edit})
    path = tmp_path / "negative-zero-x.pptx"
    path.write_bytes(blob)
    return path


def first_x_series(tree):
    return next(s for s in support.walk(tree) if s.get("x_values"))


def make_positive(tree):
    first_x_series(tree)["x_values"][0] = 0.0


def test_the_comparison_reads_a_signed_zero_in_an_x_cache(tmp_path):
    path = scatter_with_negative_zero_x(tmp_path)
    x = first_x_series(support.candidate_tree(fast.parse(path)))["x_values"][0]
    assert x == 0.0 and math.copysign(1.0, x) == -1.0
    support.differential(path)
    for side in ("plant_candidate", "plant_expected"):
        with pytest.raises(AssertionError, match=r"x_values\[0\]"):
            support.differential(path, **{side: make_positive})


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (-0.0, 0.0),
        ([1.0, -0.0], [1.0, 0.0]),
        ({"k": [{"v": 0.0}]}, {"k": [{"v": -0.0}]}),
    ],
)
def test_the_tree_comparison_tells_float_zeros_apart_by_sign(a, b):
    assert support.first_difference(a, b) is not None
    assert support.first_difference(b, a) is not None
    assert support.first_difference(a, a) is None


def test_the_tree_comparison_still_treats_equal_numbers_as_equal():
    assert support.first_difference([0.0, 1.5, None], [0.0, 1.5, None]) is None
    assert support.first_difference(1, 1.0) is not None
