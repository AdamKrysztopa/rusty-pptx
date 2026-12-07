"""`fast.search`: every `Hit` field against a pure-Python search over the FP1 tree, the paragraph
walk against python-pptx, and the explicit cases the plan names."""

from __future__ import annotations

import functools
import json
import os
import tempfile

import pytest
from rusty_pptx import fast

from tests import child_watch
from tests.fast import search_reference as ref
from tests.fast import support
from tests.fast.tree import to_tree

ORACLE_SEARCH = support.REPO / "tests" / "fast" / "oracle_search.py"
INPUTS = support.inputs()


def ids(paths):
    return [str(p.relative_to(support.REPO)) for p in paths]


EXPECT_REGEX = "RUSTY_PPTX_EXPECT_FAST_REGEX"


def regex_built() -> bool:
    try:
        fast.search([], "a", regex=True)
    except NotImplementedError:
        return False
    return True


@pytest.fixture(scope="module")
def regex_lane() -> bool:
    """Whether the build lane says this wheel has `fast-regex`; the wheel has to agree."""
    expected = os.environ.get(EXPECT_REGEX) == "1"
    assert regex_built() is expected, (
        f"set {EXPECT_REGEX}=1 for a fast-regex wheel and leave it unset otherwise"
    )
    return expected


def run_oracle_search(path, *extra):
    with tempfile.TemporaryDirectory() as scratch:
        out = f"{scratch}/search.json"
        verdict = child_watch.run(
            [support.oracle_python(), "-I", str(ORACLE_SEARCH), str(path), out, *extra],
            support.ORACLE_TIMEOUT,
        )
        assert verdict.kind == "ok", (
            f"{path.name}: {verdict.kind} {verdict.stderr[-2000:]}"
        )
        with open(out, encoding="utf-8") as source:
            return json.load(source)


@functools.cache
def oracle_paragraphs(path):
    return run_oracle_search(path, "--notes")


@functools.cache
def tree_of(path):
    return to_tree(fast.parse(path))


def candidate(sources, pattern, **options):
    return [ref.as_tuple(h) for h in fast.search(sources, pattern, **options)]


def expected(paths, pattern, **options):
    trees = [tree_of(p) for p in paths]
    return ref.hits(
        trees,
        pattern,
        use_regex=options.get("regex", False),
        ignore_case=options.get("ignore_case", False),
        notes=options.get("notes", True),
    )


def difference(got, wanted):
    if got == wanted:
        return None
    for at, (a, b) in enumerate(zip(got, wanted)):
        if a != b:
            return f"hit {at}: {a} != {b}"
    return f"{len(got)} hits != {len(wanted)} hits"


# ---- the walk against python-pptx


def non_empty(rows):
    return [row for row in rows if row[3] != ""]


@pytest.mark.parametrize("path", INPUTS, ids=ids(INPUTS))
def test_the_paragraph_walk_equals_python_pptx(path):
    result = oracle_paragraphs(path)
    got = non_empty(
        (i, s, list(p), t) for _, i, s, p, t in ref.paragraphs(tree_of(path), True)
    )
    wanted = non_empty(
        (p["slide_index"], p["slide_id"], p["path"], p["text"])
        for p in result["paragraphs"]
    )
    assert difference(got, wanted) is None
    assert (result["changed_parts"], result["renamed_parts"]) == ([], [])


def test_the_walk_equals_python_pptx_on_the_search_decks(
    search_deck, reordered_search_deck
):
    for path in (search_deck, reordered_search_deck):
        result = run_oracle_search(path, "--notes")
        got = [
            (i, s, list(p), t)
            for _, i, s, p, t in ref.paragraphs(to_tree(fast.parse(path)))
        ]
        wanted = [
            (p["slide_index"], p["slide_id"], p["path"], p["text"])
            for p in result["paragraphs"]
        ]
        assert got == wanted
        assert (result["changed_parts"], result["renamed_parts"]) == ([], [])


def test_an_unguarded_text_frame_read_is_reported_by_the_snapshot(exports_deck):
    planted = run_oracle_search(exports_deck, "--notes", "--plant-unguarded")
    assert any(c.startswith("bytes /ppt/slides/") for c in planted["changed_parts"])
    assert run_oracle_search(exports_deck, "--notes")["changed_parts"] == []


# ---- hits against the reference


PATTERNS = ["e", "ee", "the", " the ", "A", "é", " ", "\x0b"]


def comparable(paths, pattern, ignore_case):
    """Whether the reference can judge this case: ignoring case, only when the pattern and every
    paragraph hold nothing the interpreter's and the core's tables lowercase differently."""
    return not ignore_case or ref.case_stable(
        pattern,
        *(row[-1] for path in paths for row in ref.paragraphs(tree_of(path), True)),
    )


@pytest.mark.parametrize("path", INPUTS, ids=ids(INPUTS))
def test_hits_equal_the_reference_for_every_flag_combination(path):
    for pattern in PATTERNS:
        for notes in (True, False):
            for ignore_case in (False, True):
                options = {"notes": notes, "ignore_case": ignore_case}
                if not comparable([path], pattern, ignore_case):
                    continue
                found = difference(
                    candidate([path], pattern, **options),
                    expected([path], pattern, **options),
                )
                assert found is None, f"{pattern!r} {options}: {found}"


def test_hits_equal_the_reference_on_the_search_decks(
    search_deck, reordered_search_deck
):
    paths = [search_deck, reordered_search_deck, support.CHARTS]
    for pattern in ["café budget", "budget", "i", "ß", "SS", "É", "İ", "a", "b"]:
        for ignore_case in (False, True):
            options = {"ignore_case": ignore_case}
            assert comparable(paths, pattern, ignore_case), pattern
            assert (
                difference(
                    candidate(paths, pattern, **options),
                    expected(paths, pattern, **options),
                )
                is None
            ), (pattern, options)


def test_the_comparison_sees_every_kind_of_paragraph(search_deck, generated):
    kinds: dict[str, int] = {}
    for path in [*INPUTS, search_deck, generated]:
        wanted = expected([path], "e")
        trees = {
            (index, path_): kind
            for kind, index, _, path_, _ in ref.paragraphs(tree_of(path), True)
        }
        for _, index, _, address, *_ in wanted:
            kind = trees[(index, address)]
            kinds[kind] = kinds.get(kind, 0) + 1
    assert all(kinds.get(k) for k in ("shape", "group", "table", "notes")), kinds


# ---- ignore_case and the case tables


CAPITAL_RAMS_HORN, SMALL_RAMS_HORN = "\ua7cb", "\u0264"  # a pair since Unicode 16


@pytest.fixture(scope="module")
def rams_horn_deck(search_deck):
    capital = CAPITAL_RAMS_HORN.encode("utf-8")
    edit = support.replace_once(b"a.b a+b axb", capital)
    return support.rewrite(search_deck, {"ppt/slides/slide1.xml": edit})


def test_ignore_case_lowercases_by_the_rust_tables_on_every_interpreter(rams_horn_deck):
    hits = fast.search([rams_horn_deck], SMALL_RAMS_HORN, ignore_case=True)
    assert at(hits, 0, (0, 9)) == [(0, 1, CAPITAL_RAMS_HORN)]
    assert len(hits) == 1
    assert fast.search([rams_horn_deck], SMALL_RAMS_HORN) == []


def test_a_case_the_interpreter_may_lowercase_differently_is_left_out(rams_horn_deck):
    options = {"ignore_case": True}
    disagrees = difference(
        candidate([rams_horn_deck], SMALL_RAMS_HORN, **options),
        expected([rams_horn_deck], SMALL_RAMS_HORN, **options),
    )
    assert (disagrees is None) is (CAPITAL_RAMS_HORN.lower() == SMALL_RAMS_HORN)
    assert not comparable([rams_horn_deck], SMALL_RAMS_HORN, True)
    assert not comparable([support.CHARTS], CAPITAL_RAMS_HORN, True)
    assert comparable([rams_horn_deck], SMALL_RAMS_HORN, False)


def test_the_case_filter_drops_no_case_of_the_corpus():
    cases = [(path, pattern) for path in INPUTS for pattern in PATTERNS]
    dropped = [(p.name, x) for p, x in cases if not comparable([p], x, True)]
    assert len(cases) == len(INPUTS) * len(PATTERNS) > 0
    assert dropped == []


# ---- the cases the plan names, with the expected values read from python-pptx


def at(hits, slide, path):
    return [
        (h.start, h.end, h.text)
        for h in hits
        if h.slide_index == slide and h.path == path
    ]


def test_the_search_deck_matches_the_python_pptx_literal_search(search_deck):
    oracle = run_oracle_search(search_deck, "--notes", "--match", "café budget")
    wanted = [(0, i, s, tuple(p), a, b, t) for i, s, p, a, b, t in oracle["hits"]]
    assert wanted != []
    assert candidate([search_deck], "café budget") == wanted
    assert oracle["changed_parts"] == []


def test_a_paragraph_of_the_notes_and_one_of_the_slide_can_share_a_path(search_deck):
    hits = fast.search([search_deck], "café budget")
    on_slide = [h for h in hits if h.slide_index == 1 and h.path == (1, 0)]
    in_notes = [h for h in hits if h.slide_index == 1 and h.path == (-1, 1, 0)]
    assert len(on_slide) == len(in_notes) == 1
    assert (on_slide[0].start, on_slide[0].end) == (0, 11)
    assert (in_notes[0].start, in_notes[0].end) == (6, 17)
    assert all(h.path[0] >= 0 for h in fast.search([search_deck], "café", notes=False))


def test_text_cases_of_the_search_deck(search_deck):
    def hits(pattern, **options):
        return fast.search([search_deck], pattern, **options)

    assert at(hits("café budget"), 0, (0, 1)) == [(0, 11, "café budget")]
    assert at(hits("e 7 h"), 0, (0, 2)) == [(4, 9, "e 7 h")]
    assert at(hits("é\x0bb"), 0, (0, 3)) == [(3, 6, "é\x0bb")]
    assert at(hits("budget"), 0, (0, 4)) == [
        (0, 6, "budget"),
        (6, 12, "budget"),
        (13, 19, "budget"),
    ]
    assert at(hits("budgetbudget"), 0, (0, 4)) == [(0, 12, "budgetbudget")]
    assert at(hits("budget"), 0, (0, 5)) == []
    assert at(hits("café budget"), 0, (0, 6)) == [
        (9, 20, "café budget"),
        (23, 34, "café budget"),
    ]
    assert hits("no such text anywhere") == []
    assert at(hits("café budget"), 0, (3, 1, 0, 0)) == [(0, 11, "café budget")]
    assert at(hits("café budget"), 0, (3, 1, 1, 0)) == []
    assert at(hits("café budget"), 0, (1, 1, 0, 0)) == [(7, 18, "café budget")]
    assert at(hits("café budget"), 0, (3, 0, 0, 0)) == []


def test_the_case_folding_cases_of_the_search_deck(search_deck):
    def hits(pattern):
        return fast.search([search_deck], pattern, ignore_case=True)

    assert at(hits("café budget"), 0, (0, 7)) == [(0, 11, "CAFÉ Budget")]
    assert at(hits("ß"), 0, (0, 7)) == [(12, 13, "ß")]
    assert at(hits("ss"), 0, (0, 7)) == [(14, 16, "SS")]
    assert at(hits("i"), 0, (0, 8)) == [(2, 3, "i"), (5, 6, "i")]
    assert at(hits("i\u0307"), 0, (0, 8)) == [(0, 1, "\u0130"), (4, 5, "\u0130")]
    assert at(hits("İi"), 0, (0, 8)) == [(4, 6, "İi")]


def test_a_duplicate_shape_id_does_not_merge_two_shapes(search_deck):
    deck = fast.parse(search_deck)
    ids_on_slide = [s.shape_id for s in deck.slides[0].shapes]
    assert len(ids_on_slide) != len(set(ids_on_slide))
    paths = {
        h.path for h in fast.search([search_deck], "café budget") if h.slide_index == 0
    }
    assert (0, 0) in paths and (2, 0) in paths


def test_a_spanned_cell_is_skipped_and_its_merge_origin_found_once(search_deck):
    in_table = [
        h for h in fast.search([search_deck], "café budget") if h.path[:1] == (3,)
    ]
    assert [h.path for h in in_table] == [(3, 1, 0, 0), (3, 1, 2, 1), (3, 2, 2, 0)]
    assert not any("shadow" in h.text for h in in_table)
    assert fast.search([search_deck], "shadow") == []


def test_the_slide_index_and_id_follow_the_slide_list(reordered_search_deck):
    hits = fast.search([reordered_search_deck], "café budget")
    assert sorted({(h.slide_index, h.slide_id) for h in hits}) == [(0, 257), (1, 256)]
    assert [h.slide_index for h in hits] == sorted(h.slide_index for h in hits)


def test_hits_of_several_sources_are_in_input_order_with_their_ordinal(search_deck):
    other = support.DECK300
    hits = fast.search([other, search_deck, search_deck, other], "e")
    assert [h.source for h in hits] == sorted(h.source for h in hits)
    assert {h.source for h in hits} == {0, 1, 2, 3}
    first = [h for h in hits if h.source == 1]
    second = [h for h in hits if h.source == 2]
    assert [(h.slide_id, h.path, h.start, h.end) for h in first] == [
        (h.slide_id, h.path, h.start, h.end) for h in second
    ]


def test_hits_are_frozen_and_constructorless():
    assert fast.Hit.__module__ == "rusty_pptx.fast"
    with pytest.raises(TypeError):
        fast.Hit()
    with pytest.raises(TypeError):
        type("Sub", (fast.Hit,), {})


def test_hit_fields_cannot_be_assigned_and_have_the_types_of_the_stub(search_deck):
    hit = fast.search([search_deck], "café budget")[0]
    for field in ("source", "slide_index", "slide_id", "path", "start", "end", "text"):
        with pytest.raises(AttributeError):
            setattr(hit, field, 1)
    assert [type(getattr(hit, f)) for f in ("source", "slide_index", "slide_id")] == [
        int,
        int,
        int,
    ]
    assert type(hit.path) is tuple and all(type(s) is int for s in hit.path)
    assert type(hit.text) is str
    assert "\n" not in repr(hit)


# ---- options and the outer argument are checked before any source is read


def raising(call, error):
    with pytest.raises(error):
        call()


def test_a_bad_option_is_refused_before_the_sources_are_read():
    unread = support.Unread()
    cases = [
        (ValueError, lambda: fast.search(unread, "")),
        (ValueError, lambda: fast.search(unread, "", regex=True)),
        (TypeError, lambda: fast.search(unread, 5)),
        (TypeError, lambda: fast.search(unread, "a", regex=1)),
        (TypeError, lambda: fast.search(unread, "a", ignore_case="no")),
        (TypeError, lambda: fast.search(unread, "a", notes=None)),
        (TypeError, lambda: fast.search(unread, "a", workers=True)),
        (TypeError, lambda: fast.search(unread, "a", workers=1.5)),
        (TypeError, lambda: fast.search(unread, "a", workers="2")),
        (ValueError, lambda: fast.search(unread, "a", workers=0)),
        (ValueError, lambda: fast.search(unread, "a", workers=-3)),
        (OverflowError, lambda: fast.search(unread, "a", workers=2**64)),
        (ValueError, lambda: fast.parse_many(unread, on_error="skip")),
        (TypeError, lambda: fast.parse_many(unread, on_error=None)),
        (ValueError, lambda: fast.parse_many(unread, workers=0)),
        (TypeError, lambda: fast.to_json_many(unread, indent="2")),
        (TypeError, lambda: fast.to_json_many(unread, indent=True)),
        (ValueError, lambda: fast.to_json_many(unread, indent=-1)),
        (ValueError, lambda: fast.to_json_many(unread, indent=10**6)),
        (TypeError, lambda: fast.to_json_many(unread, workers=1.0)),
        (TypeError, lambda: fast.extract_text_many(unread, notes=1)),
        (ValueError, lambda: fast.extract_text_many(unread, workers=0)),
        (ValueError, lambda: fast.extract_text_many(unread, on_error="")),
    ]
    for error, call in cases:
        with pytest.raises(error):
            call()


class Positive(int):
    """An int that claims it is never below anything."""

    def __lt__(self, other):
        return False


@pytest.mark.parametrize("value", [-1, -(2**70), 0])
def test_a_worker_count_s_sign_is_its_value_not_what_it_says(value):
    with pytest.raises(ValueError):
        fast.search(support.Unread(), "a", workers=Positive(value))


def test_a_bare_source_is_not_a_collection_of_sources(search_deck):
    import io

    for bare in (
        "deck.pptx",
        b"PK",
        bytearray(b"PK"),
        memoryview(b"PK"),
        search_deck,
        io.BytesIO(b"PK"),
        7,
        None,
    ):
        for call in (
            lambda b=bare: fast.search(b, "a"),
            lambda b=bare: fast.parse_many(b),
            lambda b=bare: fast.to_json_many(b),
            lambda b=bare: fast.extract_text_many(b),
        ):
            with pytest.raises(TypeError):
                call()


def test_an_empty_collection_gives_an_empty_list():
    assert fast.search([], "a") == []
    assert fast.search(iter(()), "a", ignore_case=True) == []
    assert fast.parse_many([]) == []
    assert fast.to_json_many(()) == []
    assert fast.extract_text_many(x for x in ()) == []
    with pytest.raises(ValueError):
        fast.search([], "")
    with pytest.raises(ValueError):
        fast.parse_many([], workers=0)


# ---- the two regex configurations


def test_the_regex_switch_has_the_documented_effect(search_deck, regex_lane):
    if regex_lane:
        assert fast.search([search_deck], "caf.", regex=True) != []
        return
    unread = support.Unread()
    with pytest.raises(NotImplementedError):
        fast.search(unread, "caf.", regex=True)
    with pytest.raises(NotImplementedError):
        fast.search(unread, "(", regex=True)
    assert fast.search([search_deck], "caf.") == []


SHARED_SUBSET = [
    "caf.",
    "caf[eé]",
    "b[a-z]+t",
    "(budget|café)",
    "bud?get",
    "[0-9]",
    "e 7",
    "a.b",
    "x+",
    "\\.",
    "^c",
    "t$",
]


@pytest.mark.parametrize("pattern", SHARED_SUBSET)
@pytest.mark.parametrize("ignore_case", [False, True])
def test_a_regex_in_the_shared_syntax_agrees_with_python_re(
    search_deck, pattern, ignore_case, regex_lane
):
    if not regex_lane:
        with pytest.raises(NotImplementedError):
            fast.search([search_deck], pattern, regex=True, ignore_case=ignore_case)
        return
    options = {"regex": True, "ignore_case": ignore_case}
    paths = [search_deck, support.CHARTS]
    assert comparable(paths, pattern, ignore_case)
    assert (
        difference(
            candidate(paths, pattern, **options), expected(paths, pattern, **options)
        )
        is None
    )
    assert candidate(paths, pattern, **options) != []


def test_rust_regex_syntax_and_zero_width_matches(search_deck, regex_lane):
    if not regex_lane:
        with pytest.raises(NotImplementedError):
            fast.search([search_deck], "\\p{Lu}+", regex=True)
        return
    upper = at(fast.search([search_deck], "\\p{Lu}+", regex=True), 0, (0, 7))
    assert upper == [(0, 4, "CAF\u00c9"), (5, 6, "B"), (14, 16, "SS")]
    assert at(fast.search([search_deck], "(?i)caf\\w", regex=True), 0, (0, 7)) == [
        (0, 4, "CAFÉ")
    ]
    zero = at(fast.search([search_deck], "x*", regex=True), 0, (0, 9))
    assert zero == [(i, i, "") for i in range(9)] + [(9, 10, "x"), (11, 11, "")]


@pytest.mark.parametrize(
    "pattern", ["(?=a)a", "(?<=a)b", "(a)\\1", "(", "[a-", "*", "a{2,1}", "\\p{Nope}"]
)
def test_a_pattern_the_regex_engine_refuses_is_a_value_error_before_reading(
    pattern, regex_lane
):
    if not regex_lane:
        with pytest.raises(NotImplementedError):
            fast.search(support.Unread(), pattern, regex=True)
        return
    with pytest.raises(ValueError):
        fast.search(support.Unread(), pattern, regex=True)


def test_a_regex_over_the_size_limit_is_a_value_error(regex_lane):
    with pytest.raises(ValueError if regex_lane else NotImplementedError):
        fast.search(support.Unread(), "((a{100}){100}){100}", regex=True)


# ---- planted differences: the comparison must see each field of a hit


@pytest.mark.parametrize("field", range(7))
def test_the_comparison_sees_a_change_to_each_field_of_a_hit(search_deck, field):
    got = candidate([search_deck], "café budget")
    wanted = expected([search_deck], "café budget")
    assert difference(got, wanted) is None
    planted = list(got)
    row = list(planted[3])
    row[field] = (
        row[field] + (1,)
        if isinstance(row[field], tuple)
        else row[field] + 1
        if isinstance(row[field], int)
        else row[field] + "!"
    )
    planted[3] = tuple(row)
    assert difference(planted, wanted) is not None
    assert difference(got[:-1], wanted) is not None
    assert difference(list(reversed(got)), wanted) is not None
