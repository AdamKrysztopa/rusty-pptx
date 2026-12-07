"""`fast.diff` against edit scripts run through the compatible API.

Every case saves a deck, reopens it, runs a script of edits, saves again and compares the result of
`fast.diff` with the changes derived from the script's own specs. Property cases draw small scripts;
the witnesses are hand-written and carry hand-written spans.
"""

from __future__ import annotations

import collections
import copy
import dataclasses

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from rusty_pptx import fast

from tests.fast import support
from tests.fast.diff_cases import (
    LONG,
    LONG_OTHER,
    Expected,
    Script,
    build,
    fixture,
    longest_increasing,
    observable,
    ref,
    snapshot,
    spans_apply,
    textbox,
)
from tests.fast.tree import to_tree


def span(bs, be, a_s, ae, bt, at):
    return {
        "_": "TextSpan",
        "before_start": bs,
        "before_end": be,
        "after_start": a_s,
        "after_end": ae,
        "before_text": bt,
        "after_text": at,
    }


def move(deck_a, deck_b, slide_id):
    a = next(i for i, s in enumerate(deck_a) if s.slide_id == slide_id)
    b = next(i for i, s in enumerate(deck_b) if s.slide_id == slide_id)
    return {
        "_": "SlideMove",
        "before": ref(a, slide_id),
        "after": ref(b, slide_id),
    }


def check(diff, expected: Expected, moves=None) -> None:
    """The one assertion every script goes through: the whole result equals the expected tree. A
    plant is applied to `expected` first, so a failing case runs the same code as a passing one."""
    check_tree(to_tree(diff), expected, moves)


def check_tree(observed: dict, expected: Expected, moves=None) -> None:
    """`check` on a tree, so a test can plant a wrong record in what the diff returned."""
    want = copy.deepcopy(expected.tree(moves))
    for index, texts in expected.texts:
        if index >= len(observed["shape_changes"]):
            continue
        changes = observed["shape_changes"][index][1]["text_changes"]
        for j, (before, after, explicit) in enumerate(texts):
            if j >= len(changes):
                continue
            spans = changes[j].pop("spans")
            if explicit is None:
                assert not changes[j]["coarse"], (index, j)
                assert spans_apply(before, after, spans), (before, after, spans)
            else:
                assert spans == explicit, (before, after)
    for _, change in want["shape_changes"]:
        for text in change["text_changes"]:
            text.pop("spans")
    if moves is None:
        kept = longest_increasing([a for a, _ in expected.survivors])
        derived = expected.derived_moves()
        assert len(derived) == len(expected.survivors) - kept, derived
        want["moved_slides"] = derived
    found = support.first_difference(observed, want, "diff")
    assert found is None, found


@dataclasses.dataclass
class Case:
    name: str
    ops: list
    spans: dict = dataclasses.field(default_factory=dict)
    moves: list | None = dataclasses.field(default=None)
    move_handles: list = dataclasses.field(default_factory=list)


NEW = textbox("K", [["added box"]], top=3000)

CASES = [
    Case(
        "combined",
        [
            ("add_slide", "N1", "fresh"),
            ("add_box", "S0", NEW),
            ("move", "A", 111, 222),
            ("resize", "E", 1234, 567),
            ("rename", "C", "inner"),
            ("set_run", "D", 0, 0, "deep texts"),
            ("set_run", "F", 0, 0, "twX"),
            ("set_run", "F", 0, 1, "ns"),
            ("set_cell", "T", 0, 1, "B2"),
            ("delete_box", "B"),
            ("delete_slide", "S3"),
            ("move_slide", "S0", 2),
        ],
        spans={
            ("D", None): ([span(9, 9, 9, 10, "", "s")], False),
            ("F", None): ([span(2, 6, 2, 3, "o ru", "X")], False),
            ("T", (0, 1)): ([span(0, 1, 0, 2, "b", "B2")], False),
        },
        move_handles=["S0"],
    ),
    Case(
        "insertion_and_deletion",
        [("set_para", "B", 0, "Second"), ("set_run", "F", 0, 1, "runs!")],
        spans={
            ("B", None): ([span(6, 11, 6, 6, " para", "")], False),
            ("F", None): ([span(8, 8, 8, 9, "", "!")], False),
        },
    ),
    Case(
        "two_disjoint_edits",
        [("set_para", "A", 0, "AlphX beta gammY")],
        spans={
            ("A", None): (
                [span(4, 5, 4, 5, "a", "X"), span(15, 16, 15, 16, "a", "Y")],
                False,
            )
        },
    ),
    Case(
        "replacement_across_three_runs",
        [
            ("set_run", "A", 0, 0, "Alph_"),
            ("set_run", "A", 0, 1, ""),
            ("set_run", "A", 0, 2, "amma"),
        ],
        spans={("A", None): ([span(4, 12, 4, 5, "a beta g", "_")], False)},
    ),
    Case(
        "an_ambiguous_alignment_consumes_the_before_side_on_ties",
        [("set_para", "E", 0, "eno")],
        spans={
            ("E", None): (
                [span(0, 2, 0, 0, "on", ""), span(3, 3, 1, 3, "", "no")],
                False,
            )
        },
    ),
    Case(
        "unicode",
        [("set_para", "U", 0, "żółw 🐢 y")],
        spans={("U", None): ([span(7, 8, 7, 8, "x", "y")], False)},
    ),
    Case(
        "soft_break_replaced_by_a_space",
        [("set_para", "BR", 0, "line one line two")],
        spans={("BR", None): ([span(8, 9, 8, 9, "\x0b", " ")], False)},
    ),
    Case(
        "empty_frame_against_absent_frame",
        [("drop_frame", "EM"), ("add_frame", "NF")],
        spans={("EM", None): ([], False), ("NF", None): ([], False)},
    ),
    Case(
        "frames_over_the_matrix_cap_are_coarse",
        [("set_para", "LONG", 0, LONG_OTHER)],
        spans={("LONG", None): ([span(0, 300, 0, 300, LONG, LONG_OTHER)], True)},
    ),
    Case(
        "slide_insertion_and_removal_move_nothing",
        [("add_slide", "N1", "x"), ("delete_slide", "S2")],
        moves=[],
    ),
    Case(
        "a_slide_moved_to_the_front",
        [("move_slide", "S4", 0)],
        move_handles=["S4"],
    ),
    Case(
        "edits_inside_a_group_leave_the_group_alone",
        [("rename", "C", "inner"), ("move", "D", 5, 6)],
        moves=[],
    ),
    Case(
        "an_edit_reverted_is_no_change",
        [
            ("move", "A", 1, 2),
            ("move", "A", 100, 200),
            ("rename", "E", "x"),
            ("rename", "E", "E"),
            ("set_para", "H", 0, "other"),
            ("set_para", "H", 0, "h"),
        ],
        moves=[],
    ),
    Case(
        "a_deleted_sibling_shifts_the_paths_after_it",
        [("delete_box", "A"), ("set_run", "B", 0, 0, "Second paragraph")],
        spans={("B", None): ([span(11, 11, 11, 16, "", "graph")], False)},
        moves=[],
    ),
]


@pytest.fixture(scope="module")
def base():
    deck = fixture()
    return deck, build(deck)


def run_case(base, case: Case):
    deck, data = base
    script = Script(data, deck)
    after = script.run(case.ops)
    assert script.applied >= 1
    assert snapshot(after) == observable(script.deck), case.name
    expected = Expected(deck, script.deck, case.spans)
    moves = case.moves
    if case.move_handles:
        moves = [
            move(deck, script.deck, next(s.slide_id for s in deck if s.handle == h))
            for h in case.move_handles
        ]
    return data, after, expected, moves, script


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_the_diff_equals_the_changes_the_script_made(base, case):
    data, after, expected, moves, _ = run_case(base, case)
    check(fast.diff(data, after), expected, moves)


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_a_witness_diff_is_repeatable_and_a_self_diff_is_empty(base, case):
    data, after, *_ = run_case(base, case)
    first, again = to_tree(fast.diff(data, after)), to_tree(fast.diff(data, after))
    assert first == again
    for deck in (data, after):
        assert to_tree(fast.diff(deck, deck)) == {
            "_": "DeckDiff",
            "added_slides": [],
            "removed_slides": [],
            "moved_slides": [],
            "shape_changes": [],
        }


def test_the_cross_run_witness_spans_a_run_boundary(base):
    case = next(c for c in CASES if c.name == "replacement_across_three_runs")
    data, after, *_ = run_case(base, case)
    ((_, change),) = fast.diff(data, after).shape_changes
    (only,) = change.text_changes[0].spans
    boundaries = [len("Alpha "), len("Alpha beta ")]
    assert any(only.before_start < b < only.before_end for b in boundaries)


def test_a_slide_move_is_the_survivor_that_left_the_longest_run(base):
    deck, data = base
    after = Script(data, deck).run([("move_slide", "S0", 3)])
    diff = fast.diff(data, after)
    (moved,) = diff.moved_slides
    assert (moved.before.index, moved.after.index) == (0, 3)
    assert moved.before.slide_id == moved.after.slide_id == deck[0].slide_id


def tally(tree: dict) -> dict[str, int]:
    counts: dict[str, int] = {}

    def bump(key, n=1):
        counts[key] = counts.get(key, 0) + n

    bump("slides added", len(tree["added_slides"]))
    bump("slides removed", len(tree["removed_slides"]))
    bump("slides moved", len(tree["moved_slides"]))
    for key, change in tree["shape_changes"]:
        bump(f"shapes {change['kind']}")
        if change["kind"] == "modified" and len(key[1][2]) > 1:
            bump("nested shape edit")
        for name, *_ in change["fields"]:
            bump(f"field {name}")
        for text in change["text_changes"]:
            bump("cell text change" if text["cell"] else "frame text change")
            bump("coarse span" if text["coarse"] else "aligned frame")
            for s in text["spans"]:
                if s["before_start"] == s["before_end"]:
                    bump("pure insertion")
                elif s["after_start"] == s["after_end"]:
                    bump("pure deletion")
                else:
                    bump("replacement")
            if len(text["spans"]) > 1:
                bump("two or more spans")
    return counts


REQUIRED = [
    "slides added",
    "slides removed",
    "slides moved",
    "shapes added",
    "shapes removed",
    "shapes modified",
    "field name",
    "field left",
    "field top",
    "field width",
    "field height",
    "nested shape edit",
    "frame text change",
    "cell text change",
    "coarse span",
    "pure insertion",
    "pure deletion",
    "replacement",
    "two or more spans",
]


def test_the_witnesses_exercise_every_operation_and_the_counts_agree(base):
    expected_total: dict[str, int] = {}
    observed_total: dict[str, int] = {}
    for case in CASES:
        data, after, expected, moves, _ = run_case(base, case)
        observed = to_tree(fast.diff(data, after))
        want = copy.deepcopy(
            expected.tree(moves if moves is not None else observed["moved_slides"])
        )
        for index, texts in expected.texts:
            changes = want["shape_changes"][index][1]["text_changes"]
            for change, (_, _, explicit) in zip(changes, texts):
                assert explicit is not None
                change["spans"] = explicit
        for text, total in ((want, expected_total), (observed, observed_total)):
            for key, n in tally(text).items():
                total[key] = total.get(key, 0) + n
    assert observed_total == expected_total
    absent = [k for k in REQUIRED if not observed_total.get(k)]
    assert absent == []


def test_a_planted_missing_entry_fails_the_same_assertion(base):
    case = CASES[0]
    data, after, expected, moves, _ = run_case(base, case)
    check(fast.diff(data, after), expected, moves)
    missing = copy.deepcopy(expected)
    missing.entries.pop(0)
    with pytest.raises(AssertionError):
        check(fast.diff(data, after), missing, moves)


def test_a_planted_spurious_entry_fails_the_same_assertion(base):
    case = CASES[0]
    data, after, expected, moves, _ = run_case(base, case)
    spurious = copy.deepcopy(expected)
    spurious.entries.append(copy.deepcopy(spurious.entries[0]))
    with pytest.raises(AssertionError):
        check(fast.diff(data, after), spurious, moves)


def test_a_planted_wrong_span_fails_the_same_assertion(base):
    case = Case(
        "plant",
        [("set_para", "U", 0, "żółw 🐢 y")],
        spans={("U", None): ([span(7, 8, 7, 9, "x", "y")], False)},
    )
    data, after, expected, moves, _ = run_case(base, case)
    with pytest.raises(AssertionError):
        check(fast.diff(data, after), expected, moves)


@pytest.mark.parametrize(
    "spans",
    [
        [span(1, 4, 1, 4, "bc", "xc")],
        [span(1, 2, 1, 4, "b", "xc")],
        [span(-1, 2, -1, 2, "ab", "ax")],
        [span(2, 1, 2, 1, "", "")],
        [span(1, 1, 1, 1, "", "")],
        [span(1, 2, 1, 2, "b", "b")],
    ],
    ids=["both overrun", "after overrun", "negative", "inverted", "empty", "unchanged"],
)
def test_spans_apply_refuses_ranges_that_slicing_would_clamp(spans):
    assert not spans_apply("abc", "axc", spans)


def test_spans_apply_accepts_the_one_span_that_rebuilds_the_text():
    assert spans_apply("abc", "axc", [span(1, 2, 1, 2, "b", "x")])


def test_a_planted_overrunning_span_fails_the_generated_comparison(base):
    deck, data = base
    script = Script(data, deck)
    after = script.run([("set_para", "U", 0, "abc y")])
    expected = Expected(deck, script.deck)
    observed = to_tree(fast.diff(data, after))
    text = observed["shape_changes"][0][1]["text_changes"][0]
    check_tree(copy.deepcopy(observed), expected)
    text["spans"][-1]["before_end"] += 50
    text["spans"][-1]["after_end"] += 50
    with pytest.raises(AssertionError):
        check_tree(observed, expected)


def moved_case(base):
    deck, data = base
    script = Script(data, deck)
    after = script.run([("move_slide", "S0", 3)])
    return fast.diff(data, after), Expected(deck, script.deck)


def test_derived_moves_are_full_records_the_unplanted_diff_equals(base):
    diff, expected = moved_case(base)
    assert expected.derived_moves() != []
    check(diff, expected)


@pytest.mark.parametrize(
    "plant",
    [
        lambda m: m["after"].update(slide_id=-42),
        lambda m: m["before"].update(slide_id=-42),
        lambda m: m["after"].update(index=m["after"]["index"] + 1),
        lambda m: m["before"].update(index=m["before"]["index"] + 1),
    ],
    ids=["after id", "before id", "after index", "before index"],
)
def test_a_planted_wrong_move_record_fails_the_generated_check(base, plant):
    diff, expected = moved_case(base)
    observed = to_tree(diff)
    plant(observed["moved_slides"][0])
    with pytest.raises(AssertionError):
        check_tree(observed, expected)


def test_a_planted_missing_move_fails_the_generated_check(base):
    diff, expected = moved_case(base)
    observed = to_tree(diff)
    observed["moved_slides"] = []
    with pytest.raises(AssertionError):
        check_tree(observed, expected)


def test_the_derived_moves_keep_the_run_the_tie_rule_picks(base):
    deck, _ = base
    expected = Expected(deck, deck)
    expected.b = [deck[i] for i in (1, 0, 3, 2)]
    expected.survivors = [(1, 0), (0, 1), (3, 2), (2, 3)]
    moved = [m["before"]["index"] for m in expected.derived_moves()]
    assert moved == [1, 3]


def test_index_mode_agrees_with_slide_id_mode_when_no_slide_moved(base):
    deck, data = base
    edits = [("move", "A", 7, 8), ("set_para", "E", 0, "uno"), ("delete_box", "J")]
    for tail in ([("add_slide", "N1", "tail")], [("delete_slide", "S4")]):
        after = Script(data, deck).run([*edits, *tail])
        by_id = to_tree(fast.diff(data, after))
        by_index = to_tree(fast.diff(data, after, by="index"))
        assert by_index["moved_slides"] == by_id["moved_slides"] == []
        assert by_index["added_slides"] == by_id["added_slides"]
        assert by_index["removed_slides"] == by_id["removed_slides"]
        assert by_index["shape_changes"] == by_id["shape_changes"] != []


def test_index_mode_pairs_slides_by_position_after_a_move(base):
    deck, data = base
    after = Script(data, deck).run([("move_slide", "S4", 0)])
    by_id = fast.diff(data, after)
    by_index = fast.diff(data, after, by="index")
    assert len(by_id.moved_slides) == 1 and by_id.shape_changes == ()
    assert by_index.moved_slides == ()
    assert len(by_index.shape_changes) > 0


# ---------------------------------------------------------------------------------------------
# Generated scripts.

GEOMETRY = [
    "A",
    "B",
    "C",
    "D",
    "E",
    "F",
    "H",
    "LONG",
    "U",
    "BR",
    "J",
    "EM",
    "NF",
    "G",
    "T",
]
RUNS = [
    ("A", 0, 0),
    ("A", 0, 1),
    ("A", 0, 2),
    ("B", 0, 0),
    ("B", 1, 0),
    ("C", 0, 0),
    ("D", 0, 0),
    ("E", 0, 0),
    ("F", 0, 0),
    ("F", 0, 1),
    ("H", 0, 0),
    ("U", 0, 0),
    ("J", 0, 0),
]
PARAS = [("A", 0), ("B", 0), ("B", 1), ("E", 0), ("U", 0), ("BR", 0), ("EM", 0)]
SLIDES = ["S0", "S1", "S2", "S3", "S4", "N1", "N2"]
WORDS = st.text(alphabet="abc xyżó日🐢", min_size=0, max_size=12)
NAMES = st.sampled_from(["n1", "n2", "Δ", "box"])
COORD = st.integers(0, 5000)

OPS = st.one_of(
    st.tuples(st.just("move"), st.sampled_from(GEOMETRY), COORD, COORD),
    st.tuples(st.just("resize"), st.sampled_from(GEOMETRY), COORD, COORD),
    st.tuples(st.just("rename"), st.sampled_from(GEOMETRY), NAMES),
    st.tuples(
        st.just("rotate"), st.sampled_from(GEOMETRY), st.sampled_from([0, 15, 90, 45.5])
    ),
    st.builds(lambda r, t: ("set_run", *r, t), st.sampled_from(RUNS), WORDS),
    st.builds(lambda r, t: ("set_para", *r, t), st.sampled_from(PARAS), WORDS),
    st.tuples(
        st.just("set_cell"),
        st.just("T"),
        st.integers(0, 1),
        st.integers(0, 2),
        WORDS,
    ),
    st.tuples(st.just("drop_frame"), st.sampled_from(GEOMETRY)),
    st.tuples(st.just("add_frame"), st.sampled_from(GEOMETRY)),
    st.tuples(st.just("delete_box"), st.sampled_from(GEOMETRY)),
    st.builds(
        lambda s, n, t: (
            "add_box",
            s,
            textbox(f"K{n}", [[t]], left=n * 10, top=3000 + n),
        ),
        st.sampled_from(SLIDES[:5]),
        st.integers(1, 3),
        WORDS,
    ),
    st.builds(lambda n, t: ("add_slide", f"N{n}", t), st.integers(1, 2), WORDS),
    st.tuples(st.just("delete_slide"), st.sampled_from(SLIDES)),
    st.tuples(st.just("move_slide"), st.sampled_from(SLIDES), st.integers(0, 6)),
)

SLIDE_OPS = st.one_of(
    st.builds(lambda n, t: ("add_slide", f"N{n}", t), st.integers(1, 2), WORDS),
    st.tuples(st.just("delete_slide"), st.sampled_from(SLIDES[:5])),
    st.tuples(st.just("move_slide"), st.sampled_from(SLIDES[:5]), st.integers(0, 4)),
)
DELETE_OPS = st.tuples(st.just("delete_box"), st.sampled_from(GEOMETRY))
CROSS_RUN_OPS = st.builds(
    lambda pair, first, second: [
        ("set_run", *pair[0], first),
        ("set_run", *pair[1], second),
    ],
    st.sampled_from(
        [
            (("A", 0, 0), ("A", 0, 1)),
            (("A", 0, 1), ("A", 0, 2)),
            (("F", 0, 0), ("F", 0, 1)),
        ]
    ),
    WORDS,
    WORDS,
)
CELL_OPS = st.tuples(
    st.just("set_cell"), st.just("T"), st.integers(0, 1), st.integers(0, 2), WORDS
)

PHASE = {
    "add_slide": 0,
    "add_box": 1,
    "delete_box": 3,
    "delete_slide": 4,
    "move_slide": 5,
}


def ordered(ops):
    return sorted(ops, key=lambda op: PHASE.get(op[0], 2))


def run_generated(
    counts: dict[str, int],
    effective: collections.Counter,
    suppressed: frozenset = frozenset(),
    examples: int = 80,
) -> None:
    @settings(max_examples=examples, deadline=None, derandomize=True, database=None)
    @given(
        st.lists(OPS, max_size=8),
        st.lists(SLIDE_OPS, max_size=3),
        st.lists(CELL_OPS, max_size=2),
        st.lists(DELETE_OPS, max_size=2),
        st.lists(CROSS_RUN_OPS, max_size=1),
    )
    def body(shape_ops, slide_ops, cell_ops, delete_ops, cross_ops):
        ops = [*shape_ops, *slide_ops, *cell_ops, *delete_ops]
        ops += [op for pair in cross_ops for op in pair]
        deck = fixture()
        data = build(deck)
        script = Script(data, deck, suppressed)
        after = script.run(ordered(ops))
        effective.update(script.effective)
        assert snapshot(after) == observable(script.deck)
        expected = Expected(deck, script.deck)
        diff = fast.diff(data, after)
        check(diff, expected)
        tree = to_tree(diff)
        assert tree == to_tree(fast.diff(data, after))
        if script.applied == 0:
            assert tree["shape_changes"] == []
        for key, n in tally(tree).items():
            counts[key] = counts.get(key, 0) + n

    body()


GENERATED_REQUIRED = [
    "slides added",
    "slides removed",
    "slides moved",
    "shapes added",
    "shapes removed",
    "shapes modified",
    "field name",
    "field left",
    "field width",
    "nested shape edit",
    "frame text change",
    "cell text change",
    "pure insertion",
    "pure deletion",
    "replacement",
    "two or more spans",
]


OPS_REQUIRED = {
    "set_run": ["single-run edit", "cross-run edit"],
    "set_para": ["paragraph edit"],
    "set_cell": ["cell edit"],
    "move": ["shape move"],
    "resize": ["shape resize"],
    "rename": ["shape rename"],
    "add_box": ["shape add"],
    "delete_box": ["shape delete"],
    "add_slide": ["slide add"],
    "delete_slide": ["slide delete"],
    "move_slide": ["slide move"],
}


def missing_witnesses(counts, effective) -> list[str]:
    """Classes the generated scripts never exercised: the diff classes in the result and, per
    recipe, the operations that took effect in the script itself."""
    needed = [name for names in OPS_REQUIRED.values() for name in names]
    return [k for k in GENERATED_REQUIRED if not counts.get(k)] + [
        k for k in needed if not effective.get(k)
    ]


def test_generated_scripts_give_exactly_the_expected_changes():
    counts: dict[str, int] = {}
    effective: collections.Counter = collections.Counter()
    run_generated(counts, effective)
    assert missing_witnesses(counts, effective) == [], (counts, effective)


@pytest.mark.parametrize("handler", sorted(OPS_REQUIRED))
def test_suppressing_a_recipe_leaves_its_witness_missing(handler):
    counts: dict[str, int] = {}
    effective: collections.Counter = collections.Counter()
    run_generated(counts, effective, frozenset({handler}), examples=40)
    assert set(OPS_REQUIRED[handler]) <= set(missing_witnesses(counts, effective))
