"""`fast.fill_template` against the pinned python-pptx and its own contract."""

from __future__ import annotations

import inspect
import io
import os
import pathlib
import re
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from rusty_pptx import fast

from tests.fast import edit_fixtures, noncanonical, support, template_fixtures
from tests.fast import template_support as ts
from tests.fast.edit_support import changed_between, members, names

WORKBOOK = "ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"
CHART = "ppt/charts/chart1.xml"
SLIDES = [f"ppt/slides/slide{n}.xml" for n in (1, 2, 3, 4)]
NOTES = "ppt/notesSlides/notesSlide1.xml"
EVERY_MEMBER_THE_FULL_FILL_CHANGES = {SLIDES[0], SLIDES[1], NOTES, CHART, WORKBOOK}


@pytest.fixture(scope="module")
def deck(tmp_path_factory) -> pathlib.Path:
    return template_fixtures.build(tmp_path_factory.mktemp("fill") / "template.pptx")


def run(src, tmp_path, data, **options):
    dst = tmp_path / "out.pptx"
    return fast.fill_template(src, dst, data, **options), dst


def without(data: dict, *keys: str) -> dict:
    return {k: v for k, v in data.items() if k not in keys}


def slot_text(facts: dict, slide: int, shape: int) -> list[list[str]]:
    return facts["slides"][slide]["shapes"][shape]["paragraphs"]


# ------------------------------------------------------------------------------ the contract


def test_the_runtime_signature():
    signature = inspect.signature(fast.fill_template)
    assert list(signature.parameters) == ["template", "dst", "data", "missing"]
    kinds = {n: p.kind for n, p in signature.parameters.items()}
    positional = inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert [kinds[n] for n in ("template", "dst", "data")] == [positional] * 3
    assert kinds["missing"] is inspect.Parameter.KEYWORD_ONLY
    assert signature.parameters["missing"].default == "error"
    assert (fast.fill_template.__module__, fast.fill_template.__name__) == (
        "rusty_pptx.fast",
        "fill_template",
    )
    assert {"fill_template", "FillReport"} <= set(fast.__all__)


def test_the_report_is_frozen_final_and_constructorless(deck, tmp_path):
    report, _ = run(deck, tmp_path, ts.FULL)
    cls = type(report)
    assert cls is fast.FillReport
    assert (cls.__name__, cls.__qualname__, cls.__module__) == (
        "FillReport",
        "FillReport",
        "rusty_pptx.fast",
    )
    with pytest.raises(TypeError):
        cls()
    with pytest.raises(TypeError):
        type("Sub", (cls,), {})
    with pytest.raises(AttributeError):
        report.replacements = 0
    assert isinstance(report.missing_keys, tuple)
    assert isinstance(report.changed_parts, tuple)
    assert "FillReport" in repr(report)


# ------------------------------------------------------------------------------ the full fill


def test_the_full_fill_agrees_with_python_pptx_and_reads_back(deck, tmp_path):
    report, dst = run(deck, tmp_path, ts.FULL)
    assert (
        report.replacements,
        report.row_templates_expanded,
        report.rows_inserted,
        report.charts_updated,
        report.missing_keys,
    ) == (19, 2, 3, 1, ())
    assert report.changed_parts == tuple(
        f"/{n}"
        for n in names(deck.read_bytes())
        if n in EVERY_MEMBER_THE_FULL_FILL_CHANGES
    )
    changed = ts.agree(deck, dst, report, ts.FULL).changed
    assert set(changed) == EVERY_MEMBER_THE_FULL_FILL_CHANGES
    facts = ts.facts(dst)
    first = slot_text(facts, 0, 0)
    assert first[0] == ["Hello Ada", ", welcome to ", "Acme"]
    assert first[1] == [r"literal {{name}} and \Ada and {{ spaced }}"]
    assert first[2] == ["see https://example.com/x"]
    assert first[3] == ["a ZZ b"]
    assert facts["slides"][0]["shapes"][1]["children"][0]["paragraphs"] == [
        ["grouped Ada"]
    ]
    assert facts["slides"][0]["notes"] == "Notes for Ada\nsecond Acme"
    table = facts["slides"][1]["shapes"][0]
    assert table["table"] == [
        ["Item", "Amount"],
        ["\nA", "1 USD"],
        ["\nB & <b>", "2 EUR"],
        ["\nC", "3 USD"],
        ["Footer Ada", "total 6"],
    ]
    assert table["frame_height"] == sum(table["row_heights"]) == 5 * 457200
    chart = facts["slides"][2]["shapes"][0]["chart"]
    assert chart["categories"] == ["Q1", "Q2", "Q3"]
    assert chart["series"] == [
        {"name": "North", "values": [1.5, None, 3.0]},
        {"name": "South <&>", "values": [4.0, 5.0, 6.0]},
    ]
    assert chart["workbook"] == {
        "B1": "North",
        "C1": "South <&>",
        "A2": "Q1",
        "B2": "1.5",
        "C2": "4",
        "A3": "Q2",
        "C3": "5",
        "A4": "Q3",
        "B4": "3",
        "C4": "6",
    }
    assert facts["slides"][3]["shapes"][0]["paragraphs"] == [["an untouched slide"]]


def test_the_hyperlink_and_run_formatting_survive(deck, tmp_path):
    _, dst = run(deck, tmp_path, ts.FULL)
    body = members(dst.read_bytes())[SLIDES[0]].decode()
    assert 'b="1"' in body and 'i="1"' in body
    assert "https://example.com/start" not in body
    rels = members(dst.read_bytes())["ppt/slides/_rels/slide1.xml.rels"].decode()
    assert "https://example.com/start" in rels
    assert body.count("<a:hlinkClick") == 1


CASES = {
    "keep one": (without(ts.FULL, "missing_one"), {"missing": "keep"}),
    "empty one": (without(ts.FULL, "missing_one"), {"missing": "empty"}),
    "keep the rows": (without(ts.FULL, "items", "more"), {"missing": "keep"}),
    "empty the rows": (without(ts.FULL, "items", "more"), {"missing": "empty"}),
    "keep the chart": (without(ts.FULL, "sales"), {"missing": "keep"}),
    "empty the chart": (without(ts.FULL, "sales"), {"missing": "empty"}),
    "nothing at all": ({}, {"missing": "keep"}),
    "empty list": ({**ts.FULL, "items": []}, {}),
    "one record": ({**ts.FULL, "items": ts.ITEMS[:1]}, {}),
    "no currency": (without(ts.FULL, "currency"), {"missing": "keep"}),
    "metacharacters": (
        {**ts.FULL, "name": "<&> \"q\" 'a' ]]>", "company": "Straße 𝄞 é"},
        {},
    ),
    "control and newline": ({**ts.FULL, "name": "a\x0bb\x01c\nd\te"}, {}),
    "value looks like a token": ({**ts.FULL, "name": "{{company}}"}, {}),
    "identity": ({**ts.FULL, "name": "{{name}}"}, {}),
    "chart one series": (
        {
            **ts.FULL,
            "sales": {"categories": ["x"], "series": [{"name": "s", "values": [2]}]},
        },
        {},
    ),
    "chart grows": (
        {
            **ts.FULL,
            "sales": {
                "categories": ["a", "b", "c", "d"],
                "series": [
                    {"name": f"S{n}", "values": [n, None, n + 0.25, -1e-7]}
                    for n in range(5)
                ],
            },
        },
        {},
    ),
    "chart text that looks like a formula or a url": (
        {
            **ts.FULL,
            "sales": {
                "categories": ["=1+1", "http://example.com/a", "007"],
                "series": [{"name": "=SUM(A1)", "values": [1, 2, 3]}],
            },
        },
        {},
    ),
}


@pytest.mark.parametrize("case", CASES)
def test_the_fill_agrees_with_python_pptx(case, deck, tmp_path):
    data, options = CASES[case]
    report, dst = run(deck, tmp_path, data, **options)
    ts.agree(deck, dst, report, data, **options)
    ts.facts(dst)


def test_the_missing_modes_report_and_leave_what_they_must(deck, tmp_path):
    data = without(ts.FULL, "missing_one", "more")
    keep, dst = run(deck, tmp_path, data, missing="keep")
    assert keep.missing_keys == ("missing_one", "more")
    facts = ts.facts(dst)
    assert slot_text(facts, 0, 0)[3] == ["a {{missing_one}} b"]
    assert facts["slides"][1]["shapes"][0]["table"][-1][0].startswith("{{#more}}")
    (tmp_path / "e").mkdir()
    empty, dst = run(deck, tmp_path / "e", data, missing="empty")
    assert empty.missing_keys == ("missing_one", "more")
    facts = ts.facts(dst)
    assert slot_text(facts, 0, 0)[3] == ["a  b"]
    assert len(facts["slides"][1]["shapes"][0]["table"]) == 5


def test_an_explicit_empty_list_expands_to_nothing_in_every_mode(deck, tmp_path):
    for mode in ("error", "keep", "empty"):
        out = tmp_path / mode
        out.mkdir()
        report, _ = run(deck, out, ts.FULL, missing=mode)
        assert report.row_templates_expanded == 2


def test_an_error_names_the_key_and_the_place_and_creates_nothing(deck, tmp_path):
    dst = tmp_path / "out.pptx"
    with pytest.raises(KeyError) as caught:
        fast.fill_template(deck, dst, without(ts.FULL, "missing_one"))
    assert caught.value.args[0] == "missing_one"
    assert "slide1.xml" in caught.value.args[1]
    assert not dst.exists()
    with pytest.raises(KeyError):
        fast.fill_template(deck, dst, without(ts.FULL, "items"))
    with pytest.raises(KeyError):
        fast.fill_template(deck, dst, without(ts.FULL, "sales"))
    assert not dst.exists()


def test_a_value_of_the_wrong_kind_is_a_type_error_in_every_mode(deck, tmp_path):
    for mode in ("error", "keep", "empty"):
        for key, value in (
            ("name", 5),
            ("name", ["x"]),
            ("name", {"a": "b"}),
            ("items", "text"),
            ("items", 5),
            ("items", [5]),
            ("sales", "text"),
            ("sales", {"categories": ["a"]}),
            ("items", [{"title": 5, "amount": "1"}]),
        ):
            dst = tmp_path / f"{mode}-{key}-{abs(hash(repr(value)))}.pptx"
            with pytest.raises(TypeError):
                fast.fill_template(deck, dst, {**ts.FULL, key: value}, missing=mode)
            assert not dst.exists()


def test_unused_entries_of_any_kind_are_accepted(deck, tmp_path):
    data = {**ts.FULL, "unused_int": 5, "unused_list": [1, 2], "unused_obj": object()}
    report, _ = run(deck, tmp_path, data)
    assert report.replacements == 19


@pytest.mark.parametrize(
    "bad",
    [
        {"categories": [], "series": []},
        {"categories": ["a"], "series": []},
        {"categories": ["a", "b"], "series": [{"name": "s", "values": [1]}]},
        {"categories": ["a"], "series": [{"name": "s", "values": [float("nan")]}]},
        {"categories": ["a"], "series": [{"name": "s", "values": [float("inf")]}]},
        {"categories": ["a"], "series": [{"name": "s", "values": [2**53 + 1]}]},
        {"categories": ["a"], "series": [{"name": "s", "values": [-(2**53) - 1]}]},
        {"categories": ["a"], "series": [{"name": "s", "values": [2**64 + 1]}]},
        {"categories": ["a"], "series": [{"name": "s", "values": [10**23]}]},
        {"categories": ["a"], "series": [{"name": "s", "values": [10**400]}]},
        {"categories": ["a\x01"], "series": [{"name": "s", "values": [1]}]},
    ],
)
def test_chart_data_that_cannot_be_written_is_a_value_error(bad, deck, tmp_path):
    with pytest.raises(ValueError):
        fast.fill_template(deck, tmp_path / "o.pptx", {**ts.FULL, "sales": bad})


EXACT_INTEGERS = [
    2**53 + 2,
    -(2**53) - 2,
    2**63,
    -(2**63),
    2**64,
    10**22,
    2**100,
    -(2**1000),
]


def test_every_integer_a_float_holds_exactly_is_a_chart_value(deck, tmp_path):
    categories = [f"c{n}" for n in range(len(EXACT_INTEGERS))]
    data = {
        **ts.FULL,
        "sales": {
            "categories": categories,
            "series": [{"name": "s", "values": EXACT_INTEGERS}],
        },
    }
    report, dst = run(deck, tmp_path, data)
    ts.agree(deck, dst, report, data)
    chart = ts.facts(dst)["slides"][2]["shapes"][0]["chart"]
    assert chart["series"][0]["values"] == [float(n) for n in EXACT_INTEGERS]
    xml = members(dst.read_bytes())[CHART].decode()
    assert [v for v in EXACT_INTEGERS if f"<c:v>{v}</c:v>" not in xml] == []


def test_bool_and_other_numbers_are_not_chart_values(deck, tmp_path):
    from decimal import Decimal

    for value in (True, Decimal("1.5"), "1"):
        bad = {"categories": ["a"], "series": [{"name": "s", "values": [value]}]}
        with pytest.raises(TypeError):
            fast.fill_template(deck, tmp_path / "o.pptx", {**ts.FULL, "sales": bad})


def test_an_invalid_mode_or_data_argument(deck, tmp_path):
    with pytest.raises(ValueError):
        fast.fill_template(deck, tmp_path / "o.pptx", ts.FULL, missing="drop")
    with pytest.raises(TypeError):
        fast.fill_template(deck, tmp_path / "o.pptx", [("name", "x")])
    with pytest.raises(TypeError):
        fast.fill_template(deck, tmp_path / "o.pptx", {1: "x"})
    with pytest.raises(TypeError):
        fast.fill_template(deck, tmp_path / "o.pptx", ts.FULL, "error")


def test_positive_denominators_of_the_full_fill(deck, tmp_path):
    report, dst = run(deck, tmp_path, ts.FULL)
    agreement = ts.agree(deck, dst, report, ts.FULL)
    facts = ts.facts(dst)
    text = repr(facts)
    chart = facts["slides"][2]["shapes"][0]["chart"]
    sparse = sum(v is None for s in chart["series"] for v in s["values"])
    counts = {
        "slide text": len(slot_text(facts, 0, 0)),
        "notes": len(facts["slides"][0]["notes"].splitlines()),
        "cross-run": len(slot_text(facts, 0, 0)[0]),
        "escapes": text.count(r"literal {{name}}"),
        "emitted rows": report.rows_inserted,
        "zero-row expansions": report.row_templates_expanded - 1,
        "chart caches": report.charts_updated,
        "sparse points": sparse,
        "compared changed members": len(
            set(agreement.compared) & set(agreement.changed)
        ),
        "compared copied members": len(
            set(agreement.compared) - set(agreement.changed)
        ),
    }
    assert all(n > 0 for n in counts.values()), counts
    assert report.replacements == 19
    assert len(report.changed_parts) == 5
    assert counts["compared changed members"] == 5
    assert sparse == sum(v is None for s in ts.SALES["series"] for v in s["values"])


def test_the_readback_keeps_a_stored_slide_name_and_fails_on_a_read_that_renames(
    deck, tmp_path
):
    src = noncanonical.deck_with_a_custom_slide_name(deck, tmp_path / "custom.pptx")
    report, dst = run(src, tmp_path, ts.FULL)
    ts.agree(src, dst, report, ts.FULL)
    assert ts.facts(dst)["slide_parts"][0] == "/ppt/slides/custom-name.xml"
    renaming = noncanonical.reading_slides(
        ts.FACTS_SCRIPT, tmp_path / "renaming.py", "    before = snapshot(prs)\n"
    )
    with pytest.raises(AssertionError, match="reading renamed"):
        ts.facts(dst, renaming)


# ------------------------------------------------------------------------------ the package


def test_a_deck_without_a_placeholder_is_copied_unchanged(tmp_path):
    src = tmp_path / "plain.pptx"
    template_fixtures.build(src)
    stripped = edit_fixtures.rewrite(
        src.read_bytes(),
        {
            SLIDES[0]: lambda b: (
                b.replace(b"{{", b"(").replace(b"}}", b")").replace(b"\\", b"/")
            ),
            SLIDES[1]: lambda b: b.replace(b"{{", b"(").replace(b"}}", b")"),
            NOTES: lambda b: b.replace(b"{{", b"(").replace(b"}}", b")"),
            SLIDES[2]: lambda b: b.replace(b"{{@", b"(@").replace(b"}}", b")"),
        },
    )
    src.write_bytes(stripped)
    report, dst = run(src, tmp_path, ts.FULL)
    assert report.replacements == 0
    assert report.changed_parts == ()
    assert report.charts_updated == 0
    assert members(dst.read_bytes()) == members(stripped)
    assert names(dst.read_bytes()) == names(stripped)


def test_the_members_a_fill_did_not_touch_keep_their_exact_bytes(deck, tmp_path):
    _, dst = run(deck, tmp_path, ts.FULL)
    source, out = members(deck.read_bytes()), members(dst.read_bytes())
    assert list(source) == list(out)
    unchanged = [n for n in source if n not in EVERY_MEMBER_THE_FULL_FILL_CHANGES]
    assert len(unchanged) > 20
    assert all(source[n] == out[n] for n in unchanged)
    assert sorted(changed_between(deck.read_bytes(), dst.read_bytes())) == sorted(
        EVERY_MEMBER_THE_FULL_FILL_CHANGES
    )


@pytest.fixture
def references(deck, tmp_path):
    _, dst = run(deck, tmp_path, ts.FULL)
    return deck.read_bytes(), dst.read_bytes(), ts.reference(deck, ts.FULL)


def formatting(body: bytes) -> bytes:
    assert b'b="1"' in body
    return body.replace(b'b="1"', b'b="0"', 1)


def cache(body: bytes) -> bytes:
    assert b"<c:v>Q2</c:v>" in body
    return body.replace(b"<c:v>Q2</c:v>", b"<c:v>QQ</c:v>", 1)


def workbook_cell(blob: bytes) -> bytes:
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(blob)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            data = src.read(info)
            if info.filename == "xl/worksheets/sheet1.xml":
                assert b"<v>1.5</v>" in data
                data = data.replace(b"<v>1.5</v>", b"<v>1.75</v>", 1)
            dst.writestr(info, data)
    return out.getvalue()


@pytest.mark.parametrize(
    ("member", "edit"),
    [(SLIDES[0], formatting), (CHART, cache), (WORKBOOK, workbook_cell)],
    ids=["formatting", "chart cache", "workbook cell"],
)
def test_the_strict_comparison_fails_on_each_planted_difference(
    member, edit, references
):
    source, fast_bytes, want = references
    assert ts.plant(source, fast_bytes, want, member, lambda b: b) == []
    assert ts.plant(source, fast_bytes, want, member, edit) != []


# ------------------------------------------------------------------------------ inputs


def as_input(kind, path: pathlib.Path):
    data = path.read_bytes()
    return {
        "str": lambda: str(path),
        "path": lambda: path,
        "bytes": lambda: data,
        "bytearray": lambda: bytearray(data),
        "memoryview": lambda: memoryview(data),
        "stream": lambda: io.BytesIO(data),
        "file": lambda: open(path, "rb"),
    }[kind]()


@pytest.mark.parametrize(
    "kind", ["str", "path", "bytes", "bytearray", "memoryview", "stream", "file"]
)
def test_every_input_kind_gives_the_same_output(kind, deck, tmp_path):
    (tmp_path / "base").mkdir()
    expected, base = run(deck, tmp_path / "base", ts.FULL)
    source = as_input(kind, deck)
    try:
        report, dst = run(source, tmp_path, ts.FULL)
    finally:
        if hasattr(source, "close"):
            source.close()
    assert ts.as_dict(report) == ts.as_dict(expected)
    assert report.changed_parts == expected.changed_parts
    assert dst.read_bytes() == base.read_bytes()


def test_a_missing_directory_or_bad_path(deck, tmp_path):
    with pytest.raises(FileNotFoundError):
        fast.fill_template(tmp_path / "nowhere.pptx", tmp_path / "o.pptx", ts.FULL)
    with pytest.raises(IsADirectoryError):
        fast.fill_template(tmp_path, tmp_path / "o.pptx", ts.FULL)
    with pytest.raises(FileNotFoundError):
        fast.fill_template(deck, tmp_path / "no" / "o.pptx", ts.FULL)
    assert not (tmp_path / "no").exists()


def nth_cell_spanned(body: bytes, n: int) -> bytes:
    """Cell `n` (from 0) of the table, the first cell of its prototype row, spans two columns."""
    parts = body.split(b"<a:tc>")
    assert len(parts) > n + 1
    return (
        b"".join(
            part + (b'<a:tc gridSpan="2">' if i == n else b"<a:tc>")
            for i, part in enumerate(parts[:-1])
        )
        + parts[-1]
    )


def test_a_malformed_archive_and_unsupported_structures_are_parse_errors(
    deck, tmp_path
):
    with pytest.raises(fast.ParseError):
        fast.fill_template(b"not a zip", tmp_path / "o.pptx", ts.FULL)
    assert not (tmp_path / "o.pptx").exists()

    def broken(edits, name):
        path = tmp_path / f"{name}.pptx"
        path.write_bytes(edit_fixtures.rewrite(deck.read_bytes(), edits))
        return path

    merged = broken(
        {SLIDES[1]: lambda b: nth_cell_spanned(b, 2)},
        "merged",
    )
    with pytest.raises(fast.ParseError):
        fast.fill_template(merged, tmp_path / "m.pptx", ts.FULL)
    detached = broken(
        {
            "ppt/charts/_rels/chart1.xml.rels": lambda b: b.replace(
                b"embeddings", b"gone"
            )
        },
        "dangling",
    )
    with pytest.raises(fast.ParseError):
        fast.fill_template(detached, tmp_path / "d.pptx", ts.FULL)
    twice = broken(
        {
            SLIDES[2]: lambda b: re.sub(
                rb"(<p:graphicFrame>.*?</p:graphicFrame>)",
                rb"\1\1",
                b,
                count=1,
                flags=re.DOTALL,
            )
        },
        "twice",
    )
    with pytest.raises(fast.ParseError):
        fast.fill_template(twice, tmp_path / "t.pptx", ts.FULL)
    for target in (merged, detached, twice):
        assert not (tmp_path / f"{target.stem[0]}.pptx").exists()


def test_a_repeat_that_would_leave_no_row_is_a_parse_error(deck, tmp_path):
    def lone_prototype(body: bytes) -> bytes:
        rows = re.findall(rb"<a:tr .*?</a:tr>", body, flags=re.DOTALL)
        assert len(rows) == 4
        return body.replace(b"".join(rows), rows[1], 1)

    lone = tmp_path / "lone.pptx"
    lone.write_bytes(
        edit_fixtures.rewrite(deck.read_bytes(), {SLIDES[1]: lone_prototype})
    )
    with pytest.raises(fast.ParseError):
        fast.fill_template(lone, tmp_path / "o.pptx", {**ts.FULL, "items": []})
    assert not (tmp_path / "o.pptx").exists()
    kept = fast.fill_template(lone, tmp_path / "k.pptx", {**ts.FULL, "items": ts.ITEMS})
    assert kept.rows_inserted == 3


def test_the_growth_of_a_fill_is_bounded(deck, tmp_path):
    many = [{"title": "x", "amount": "1"}] * 100_001
    with pytest.raises(fast.ParseError):
        fast.fill_template(deck, tmp_path / "o.pptx", {**ts.FULL, "items": many})
    assert not (tmp_path / "o.pptx").exists()


# ------------------------------------------------------------------------------ destinations


def test_an_existing_destination_is_never_overwritten(deck, tmp_path):
    dst = tmp_path / "taken.pptx"
    dst.write_bytes(b"mine")
    with pytest.raises(FileExistsError):
        fast.fill_template(deck, dst, ts.FULL)
    assert dst.read_bytes() == b"mine"


def test_the_template_itself_is_not_a_destination(deck, tmp_path):
    copy = tmp_path / "copy.pptx"
    copy.write_bytes(deck.read_bytes())
    before = copy.read_bytes()
    with pytest.raises(FileExistsError):
        fast.fill_template(copy, copy, ts.FULL)
    link = tmp_path / "link.pptx"
    os.symlink(copy, link)
    with pytest.raises(FileExistsError):
        fast.fill_template(copy, link, ts.FULL)
    assert copy.read_bytes() == before


def test_two_fills_racing_for_one_destination_leave_one_intact_output(deck, tmp_path):
    dst = tmp_path / "race.pptx"

    def attempt(n):
        try:
            return fast.fill_template(deck, dst, {**ts.FULL, "name": f"N{n}"})
        except FileExistsError:
            return None

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(attempt, range(8)))
    assert sum(r is not None for r in results) == 1
    winner = results.index(next(r for r in results if r is not None))
    facts = ts.facts(dst)
    assert slot_text(facts, 0, 0)[0][0] == f"Hello N{winner}"


def test_a_write_that_fails_leaves_no_output(deck, tmp_path):
    code = (
        "import resource, signal, sys\n"
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
        "resource.setrlimit(resource.RLIMIT_FSIZE, (2000, 2000))\n"
        "from rusty_pptx import fast\n"
        "try:\n"
        "    fast.fill_template(sys.argv[1], sys.argv[2], {'name': 'X'}, missing='keep')\n"
        "except OSError as e:\n"
        "    print('OSError', e.errno)\n"
        "else:\n"
        "    print('no error')\n"
    )
    dst = tmp_path / "limited.pptx"
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(deck), str(dst)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.stdout.startswith("OSError"), done.stdout + done.stderr
    assert not dst.exists()


# ------------------------------------------------------------------------------ parallel


def test_parallel_fills_match_serial_fills(deck, tmp_path):
    jobs = [
        {**ts.FULL, "name": f"Name {n}", "items": ts.ITEMS[: 1 + n % 3]}
        for n in range(12)
    ]
    serial, parallel = [], []
    for n, data in enumerate(jobs):
        out = tmp_path / f"s{n}.pptx"
        serial.append((fast.fill_template(deck, out, data), out))
    with ThreadPoolExecutor(4) as pool:
        futures = [
            pool.submit(fast.fill_template, deck, tmp_path / f"p{n}.pptx", data)
            for n, data in enumerate(jobs)
        ]
        parallel = [
            (f.result(), tmp_path / f"p{n}.pptx") for n, f in enumerate(futures)
        ]
    for (a, a_path), (b, b_path) in zip(serial, parallel):
        assert ts.as_dict(a) == ts.as_dict(b)
        assert a.changed_parts == b.changed_parts
        assert a_path.read_bytes() == b_path.read_bytes()
    assert len({p.read_bytes() for _, p in parallel}) == 12
    assert slot_text(ts.facts(parallel[5][1]), 0, 0)[0][0] == "Hello Name 5"


def test_one_failed_fill_leaves_the_others_alone(deck, tmp_path):
    outputs = [tmp_path / f"o{n}.pptx" for n in range(6)]

    def work(n):
        data = ts.FULL if n != 3 else without(ts.FULL, "name")
        try:
            return fast.fill_template(deck, outputs[n], data)
        except KeyError:
            return None

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(work, range(6)))
    assert [r is None for r in results] == [n == 3 for n in range(6)]
    assert [p.exists() for p in outputs] == [n != 3 for n in range(6)]


# ------------------------------------------------------------------------------ shared charts

CHART_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart"

SHARES_ONE_CHART_PART = """
import sys
from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
prs = Presentation(sys.argv[1])
slides = [prs.part.related_part(e.rId) for e in prs.part._element.sldIdLst]
print(slides[2].part_related_by(RT.CHART) is slides[3].part_related_by(RT.CHART))
"""


def chart_relationship(r_id: str, target: str) -> str:
    return f'<Relationship Id="{r_id}" Type="{CHART_REL}" Target="{target}"/>'


@pytest.mark.parametrize(
    "target",
    [
        "../charts/chart1.xml",
        "../charts/chart&#49;.xml",
        "../charts/&#x63;hart1.xml",
        "../charts/../charts/chart1.xml",
    ],
)
def test_a_chart_another_slide_relates_to_is_refused_however_the_target_is_spelled(
    target, deck, tmp_path
):
    row = chart_relationship("rId9", target).encode() + b"</Relationships>"
    src = tmp_path / "shared.pptx"
    src.write_bytes(
        edit_fixtures.rewrite(
            deck.read_bytes(),
            {
                "ppt/slides/_rels/slide4.xml.rels": lambda b: b.replace(
                    b"</Relationships>", row
                )
            },
        )
    )
    upstream = subprocess.run(
        [support.oracle_python(), "-I", "-c", SHARES_ONE_CHART_PART, str(src)],
        capture_output=True,
        text=True,
        check=True,
        timeout=support.ORACLE_TIMEOUT,
    )
    assert upstream.stdout.strip() == "True"
    dst = tmp_path / "out.pptx"
    with pytest.raises(fast.ParseError, match="shared"):
        fast.fill_template(src, dst, ts.FULL)
    assert not dst.exists()


def test_a_relationships_member_no_part_owns_does_not_share_a_chart(deck, tmp_path):
    src = tmp_path / "orphan.pptx"
    src.write_bytes(deck.read_bytes())
    with zipfile.ZipFile(src, "a") as z:
        z.writestr(
            "ppt/orphan/_rels/gone.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + chart_relationship("rId1", "../charts/chart1.xml")
            + "</Relationships>",
        )
    report, dst = run(src, tmp_path, ts.FULL)
    assert report.charts_updated == 1
    ts.agree(src, dst, report, ts.FULL)


# ------------------------------------------------------------------------------ encounter order


def mixed_deck(path: pathlib.Path, order: tuple[str, ...]) -> pathlib.Path:
    """One slide holding, in `order`, a text box with `{{first}}`, a table repeating `{{#rows}}`
    and a chart bound to `{{@later}}`."""
    import rusty_pptx
    from rusty_pptx.chart.data import CategoryChartData
    from rusty_pptx.enum.chart import XL_CHART_TYPE
    from rusty_pptx.util import Inches

    prs = rusty_pptx.Presentation()
    shapes = prs.slides.add_slide(prs.slide_layouts[6]).shapes
    box = (Inches(1), Inches(1), Inches(6), Inches(1))
    for kind in order:
        if kind == "text":
            shapes.add_textbox(*box).text_frame.text = "{{first}}"
        elif kind == "table":
            table = shapes.add_table(2, 1, *box).table
            table.cell(0, 0).text = "head"
            table.cell(1, 0).text = "{{#rows}}"
        else:
            data = CategoryChartData()
            data.categories = ["a"]
            data.add_series("s", (1,))
            frame = shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *box, data)
            frame.name = "{{@later}}"
    prs.save(str(path))
    return path


ORDERS = {
    ("text", "chart"): ("first", "later"),
    ("chart", "text"): ("later", "first"),
    ("table", "chart", "text"): ("rows", "later", "first"),
    ("text", "chart", "table"): ("first", "later", "rows"),
}


@pytest.mark.parametrize("order", ORDERS, ids="-".join)
def test_absent_keys_are_met_in_document_order(order, tmp_path):
    src = mixed_deck(tmp_path / "mixed.pptx", order)
    dst = tmp_path / "out.pptx"
    assert ts.reference(src, {}).error == ("KeyError", ORDERS[order][0])
    with pytest.raises(KeyError) as caught:
        fast.fill_template(src, dst, {})
    assert caught.value.args[0] == ORDERS[order][0]
    assert not dst.exists()
    report = fast.fill_template(src, dst, {}, missing="keep")
    assert report.missing_keys == ORDERS[order]
    ts.agree(src, dst, report, {}, missing="keep")


@pytest.mark.parametrize(
    ("order", "data", "kind"),
    [
        (("text", "chart"), {"first": 5}, "TypeError"),
        (("chart", "text"), {"first": 5}, "KeyError"),
        (("text", "chart"), {"later": "no chart data"}, "KeyError"),
        (("chart", "text"), {"later": "no chart data"}, "TypeError"),
    ],
)
def test_the_first_fault_in_document_order_is_raised(order, data, kind, tmp_path):
    src = mixed_deck(tmp_path / "mixed.pptx", order)
    assert ts.reference(src, data).error[0] == kind
    with pytest.raises({"KeyError": KeyError, "TypeError": TypeError}[kind]):
        fast.fill_template(src, tmp_path / "out.pptx", data)


# ------------------------------------------------------------------------------ row identities

POWERPOINT_TABLE = support.CORPUS / "upstream" / "txt-text.pptx"


@pytest.mark.parametrize(
    ("records", "row_ids"),
    [(0, ["10001"]), (1, ["10000", "10001"]), (2, None)],
)
def test_a_powerpoint_row_with_a_row_id_is_cloned_at_most_once(
    records, row_ids, tmp_path
):
    slide = "ppt/slides/slide2.xml"
    source = POWERPOINT_TABLE.read_bytes()
    before = members(source)[slide]
    assert before.count(b"a16:rowId") == 2
    assert before.count(b"Text run in table cell") == 1
    src = tmp_path / "powerpoint.pptx"
    src.write_bytes(
        edit_fixtures.rewrite(
            source,
            {slide: lambda b: b.replace(b"Text run in table cell", b"{{#items}}")},
        )
    )
    dst = tmp_path / "out.pptx"
    data = {"items": [{}] * records}
    if row_ids is None:
        with pytest.raises(fast.ParseError, match="extension identities"):
            fast.fill_template(src, dst, data)
        assert not dst.exists()
        return
    report = fast.fill_template(src, dst, data)
    assert report.rows_inserted == records
    after = members(dst.read_bytes())[slide].decode()
    assert re.findall(r'a16:rowId [^>]*?val="(\d+)"', after) == row_ids
    ts.agree(src, dst, report, data)
