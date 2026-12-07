"""The frozen FAST objects compare, hash, pickle and copy by value.

Every class is reached through real parses. The laws are checked on typed state built through the
private restorer, so their coverage does not depend on what either parser returns for a
non-finite chart cache or an oversized revision.
"""

from __future__ import annotations

import ast
import copy
import datetime
import math
import operator
import pickle
import subprocess
import sys

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from rusty_pptx import _native, fast

from tests.fast.native_walk import (
    ALIASES,
    SCHEMA,
    TYPES,
    children,
    same_fields,
    state_of,
)
from tests.fast.test_budgets import MAX_GROUP_DEPTH, with_groups

restore = _native._fast_restore
VERSION = fast.SCHEMA_VERSION


@pytest.fixture(scope="module")
def corpus_objects(corpus_roots):
    """Every object of every input, by class name."""
    seen: dict[str, list] = {}
    for root in corpus_roots:
        for obj in children((root,)):
            seen.setdefault(type(obj).__name__, []).append(obj)
    return seen


def test_the_corpus_reaches_every_class(corpus_objects):
    assert set(corpus_objects) == set(SCHEMA)
    assert len(SCHEMA) == 37


def test_every_object_pickles_copies_and_compares(corpus_objects):
    checked = {}
    for name, objects in corpus_objects.items():
        for obj in objects:
            again = pickle.loads(pickle.dumps(obj))
            assert type(again) is type(obj)
            assert same_fields(obj, again), name
            assert again == obj
            assert operator.ne(again, obj) is False
            assert hash(again) == hash(obj)
            assert copy.copy(obj) is obj
            assert copy.deepcopy(obj) is obj
            checked[name] = checked.get(name, 0) + 1
    assert set(checked) == set(SCHEMA)


@pytest.mark.parametrize("protocol", [0, 1, 2, pickle.HIGHEST_PROTOCOL])
def test_a_representative_of_every_class_round_trips_on_each_protocol(
    corpus_objects, protocol
):
    for name in SCHEMA:
        obj = max(corpus_objects[name], key=lambda o: len(repr(state_of(o))))
        again = pickle.loads(pickle.dumps(obj, protocol))
        assert type(again) is type(obj)
        assert same_fields(obj, again)
        assert again == obj


def test_a_deck_survives_a_fresh_interpreter(tmp_path, generated):
    blob = tmp_path / "deck.pickle"
    deck = fast.parse(generated)
    blob.write_bytes(pickle.dumps(deck, pickle.HIGHEST_PROTOCOL))
    code = (
        "import pickle, sys\n"
        "d = pickle.load(open(sys.argv[1], 'rb'))\n"
        "from rusty_pptx import fast\n"
        f"assert type(d) is fast.Deck and d.schema_version == 1 and len(d.slides) == {len(deck.slides)}\n"
        "assert pickle.loads(pickle.dumps(d)) == d\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(blob)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr


def test_a_deck_pickle_keeps_the_shared_relationship_tuples(generated):
    deck = fast.parse(generated)
    pairs = [
        (i, j)
        for i, slide in enumerate(deck.slides)
        for j, part in enumerate(deck.parts)
        if slide.relationships is part.relationships and len(slide.relationships)
    ]
    assert pairs, "the deck has no slide sharing its part's relationships"
    again = pickle.loads(pickle.dumps(deck))
    for i, j in pairs:
        assert again.slides[i].relationships is again.parts[j].relationships


def test_the_restored_objects_are_frozen_and_constructorless(corpus_objects):
    for name in SCHEMA:
        obj = pickle.loads(pickle.dumps(corpus_objects[name][0]))
        field = SCHEMA[name][0]
        with pytest.raises(AttributeError):
            setattr(obj, field, getattr(obj, field))
        with pytest.raises(TypeError):
            type(obj)()


def test_parse_error_keeps_its_class_and_args_through_pickle_and_copy():
    error = fast.ParseError("bad", 3)
    again = pickle.loads(pickle.dumps(error))
    assert type(again) is fast.ParseError
    assert again.args == ("bad", 3)
    assert copy.copy(error).args == ("bad", 3)
    assert copy.deepcopy(error).args == ("bad", 3)


def test_the_pickle_is_the_restorer_the_version_the_class_and_named_state(
    corpus_objects,
):
    for name, fields in SCHEMA.items():
        function, args = corpus_objects[name][0].__reduce__()
        assert function is restore
        version, class_name, state = args
        assert (version, class_name) == (VERSION, name)
        assert list(state) == list(fields)


def sample(text: str):
    """A valid value of the ledger type `text`: the smallest one."""
    return sample_node(ast.parse(text, mode="eval").body)


def sample_node(node):
    if isinstance(node, ast.Constant) and node.value is None:
        return None
    if isinstance(node, ast.Name):
        if node.id in ALIASES:
            return sample(ALIASES[node.id])
        simple = {
            "int": 1,
            "bool": False,
            "float": 1.5,
            "str": "s",
            "datetime": datetime.datetime(2020, 1, 2),
        }
        if node.id in simple:
            return simple[node.id]
        return restore(VERSION, node.id, state_template(node.id))
    if isinstance(node, ast.BinOp):
        members = flat_union(node)
        first = next(m for m in members if not is_none(m))
        return sample_node(first)
    head = node.value.id
    items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    if head == "Literal":
        return items[0].value
    if len(items) == 2 and is_ellipsis(items[1]):
        return ()
    return tuple(sample_node(i) for i in items)


def is_none(node) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def is_ellipsis(node) -> bool:
    return isinstance(node, ast.Constant) and node.value is Ellipsis


def flat_union(node) -> list:
    if isinstance(node, ast.BinOp):
        return flat_union(node.left) + flat_union(node.right)
    return [node]


def state_template(name: str) -> dict:
    return {f: sample(TYPES[name][f]) for f in SCHEMA[name]}


def good() -> dict:
    return {"r_id": "rId1", "reltype": "t", "target": "x", "is_external": False}


def test_the_restorer_accepts_good_state():
    rel = restore(VERSION, "Relationship", good())
    assert type(rel) is fast.Relationship
    assert rel.r_id == "rId1"


def case(name, **changes):
    return (VERSION, name, {**state_template(name), **changes})


class Str(str):
    pass


MALFORMED = [
    ((0, "Relationship", good()), ValueError, "version"),
    ((VERSION + 1, "Relationship", good()), ValueError, "version"),
    (("1", "Relationship", good()), TypeError, "version"),
    ((True, "Relationship", good()), TypeError, "version"),
    ((VERSION, "Nope", good()), ValueError, "Nope"),
    ((VERSION, 5, good()), TypeError, "class"),
    ((VERSION, "Relationship", [("r_id", "x")]), TypeError, "state"),
    (
        (VERSION, "Relationship", {k: v for k, v in good().items() if k != "target"}),
        ValueError,
        "target",
    ),
    ((VERSION, "Relationship", {**good(), "extra": 1}), ValueError, "extra"),
    ((VERSION, "Relationship", {**good(), 5: 1}), ValueError, "unknown"),
    ((VERSION, "Relationship", {**good(), "is_external": 1}), TypeError, "is_external"),
    ((VERSION, "Relationship", {**good(), "r_id": 5}), TypeError, "r_id"),
    ((VERSION, "Relationship", {**good(), "r_id": Str("x")}), TypeError, "r_id"),
    (case("Run", size=True), TypeError, "size"),
    (case("Run", size=2**70), OverflowError, "too large"),
    (case("Run", underline=3), TypeError, "underline"),
    (case("Run", path=[1]), TypeError, "path"),
    (case("Run", path=(-1,)), OverflowError, "out of range"),
    (case("Run", path=("a",)), TypeError, "path"),
    (case("Series", values=[1.0]), TypeError, "values"),
    (case("Series", values=(1,)), TypeError, "values"),
    (case("Series", x_values=(1.0, "x")), TypeError, "x_values"),
    (case("Series", bubble_sizes=()), None, ""),
    (case("TextFrame", paragraphs=(1,)), TypeError, "paragraphs"),
    (case("TextFrame", paragraphs=(fast.TextFrame,)), TypeError, "paragraphs"),
    (case("Notes", text_frame=3), TypeError, "text_frame"),
    (case("Categories", labels=(1,)), TypeError, "labels"),
    (case("Categories", flattened_labels=(("a", 2),)), TypeError, "flattened_labels"),
    (case("ShapeChange", kind="moved"), TypeError, "kind"),
    (case("ShapeChange", fields=(("a", 1),)), TypeError, "fields"),
    (case("ShapeChange", fields=(("a", [], 1),)), TypeError, "fields"),
    (case("Deck", schema_version=2), ValueError, "schema_version"),
    (case("Deck", schema_version=True), TypeError, "schema_version"),
    (case("CoreProperties", created="2020"), TypeError, "created"),
    (case("DeckDiff", shape_changes=(((None, None), 3),)), TypeError, "shape_changes"),
]


@pytest.mark.parametrize(("args", "error", "text"), MALFORMED)
def test_malformed_state_is_refused(args, error, text):
    if error is None:
        assert restore(*args) is not None
        return
    with pytest.raises(error, match=text):
        restore(*args)


class ShiftingZone(datetime.tzinfo):
    hours = 0

    def utcoffset(self, when):
        return datetime.timedelta(hours=self.hours)


class Pickled:
    """Pickles as the call a hand-written FAST pickle makes."""

    def __init__(self, *args):
        self.args = args

    def __reduce__(self):
        return restore, self.args


@pytest.mark.parametrize("zone", [ShiftingZone(), datetime.timezone.utc])
@pytest.mark.parametrize("field", ["created", "modified", "last_printed"])
def test_an_aware_datetime_is_refused_from_a_pickle(field, zone):
    # An aware datetime holds its zone by reference: the hash could change under a dict.
    when = datetime.datetime(2020, 1, 2, 3, tzinfo=zone)
    blob = pickle.dumps(Pickled(*case("CoreProperties", **{field: when})))
    with pytest.raises(TypeError, match=f"CoreProperties.{field}: expected naive"):
        pickle.loads(blob)


def test_a_naive_datetime_survives_a_hand_written_pickle():
    when = datetime.datetime(2020, 1, 2, 3, 4, 5)
    blob = pickle.dumps(Pickled(*case("CoreProperties", created=when)))
    assert pickle.loads(blob).created == when


def test_a_refused_restore_leaves_no_partial_object():
    import gc

    before = len(gc.get_objects())
    for _ in range(50):
        with pytest.raises(TypeError):
            restore(*case("Run", size="x"))
    gc.collect()
    assert len(gc.get_objects()) - before < 200


def test_the_samples_restore_every_class_and_equal_themselves():
    for name in SCHEMA:
        a = restore(VERSION, name, state_template(name))
        b = restore(VERSION, name, state_template(name))
        assert a == b
        assert hash(a) == hash(b)
        assert a is not b, name


def test_a_foreign_object_is_neither_equal_nor_ordered(corpus_objects):
    for name in SCHEMA:
        obj = corpus_objects[name][0]
        assert obj.__eq__(1) is NotImplemented
        assert obj.__ne__("x") is NotImplemented
        assert obj != 1
        assert obj != "x"
        assert operator.eq(obj, None) is False
        with pytest.raises(TypeError):
            operator.lt(obj, obj)
        with pytest.raises(TypeError):
            operator.ge(obj, obj)


def test_two_classes_with_the_same_field_values_are_not_equal():
    a = restore(VERSION, "SlideRef", {"index": 1, "slide_id": 2})
    b = restore(
        VERSION,
        "SlideText",
        {"index": 1, "slide_id": 2, "title": None, "text": "", "notes": None},
    )
    assert a != b
    assert a.__eq__(b) is NotImplemented


def series(values, x=None):
    return restore(
        VERSION,
        "Series",
        {
            "slide_index": 0,
            "slide_id": 1,
            "path": (0,),
            "name": "n",
            "index": 0,
            "values": values,
            "x_values": x,
            "bubble_sizes": None,
        },
    )


def test_signed_zero_compares_and_hashes_alike_and_keeps_its_sign():
    a, b = series((0.0,)), series((-0.0,))
    assert a == b
    assert hash(a) == hash(b)
    assert math.copysign(1, b.values[0]) == -1.0
    assert math.copysign(1, pickle.loads(pickle.dumps(b)).values[0]) == -1.0


def test_every_nan_equals_every_nan_at_the_same_position():
    nan1, nan2 = float("nan"), -float("nan")
    a, b = series((nan1, 1.0)), series((nan2, 1.0))
    assert a == b
    assert hash(a) == hash(b)
    assert series((nan1,)) != series((0.0,))
    assert series((nan1, 1.0)) != series((1.0, nan1))
    assert math.isnan(pickle.loads(pickle.dumps(a)).values[0])
    assert math.isnan(a.values[0])


def test_infinities_compare_by_value():
    inf = float("inf")
    assert series((inf,)) == series((inf,))
    assert hash(series((inf,))) == hash(series((inf,)))
    assert series((inf,)) != series((-inf,))
    assert series((inf,)) != series((1e308,))


def test_none_and_the_empty_tuple_differ():
    assert series((1.0,), x=None) != series((1.0,), x=())
    assert series((1.0,), x=()) == series((1.0,), x=())


def test_a_reordered_tuple_differs():
    assert series((1.0, 2.0)) != series((2.0, 1.0))


def test_an_integral_float_is_not_an_int_in_a_union_slot():
    def change(value):
        return restore(
            *case("ShapeChange", fields=(("rotation", value, 0),)),
        )

    assert change(90) != change(90.0)
    assert change(90.0) == change(90.0)


def test_an_address_and_a_diagnostic_are_part_of_the_value(corpus_objects):
    run = corpus_objects["Run"][0]
    moved = restore(VERSION, "Run", {**state_of(run), "path": (*run.path, 9)})
    assert moved != run
    deck = corpus_objects["Deck"][0]
    diagnostic = restore(
        VERSION,
        "Diagnostic",
        {
            "code": "bad-int",
            "message": "m",
            "partname": None,
            "slide_index": None,
            "path": None,
        },
    )
    other = restore(VERSION, "Deck", {**state_of(deck), "diagnostics": (diagnostic,)})
    assert other != deck
    again = restore(VERSION, "Deck", {**state_of(deck), "diagnostics": (diagnostic,)})
    assert again == other
    assert hash(again) == hash(other)
    assert restore(VERSION, "Deck", state_of(deck)) == deck


def test_objects_work_as_dict_keys_and_set_members(corpus_objects):
    run = corpus_objects["Run"][0]
    twin = restore(VERSION, "Run", state_of(run))
    assert {run: 1}[twin] == 1
    assert len({run, twin}) == 1


# ------------------------------------------------------------- the laws, over generated values

SCALARS = {
    "int": st.integers(0, 5),
    "bool": st.booleans(),
    "float": st.sampled_from(
        [0.0, -0.0, 1.5, -2.5, float("inf"), -float("inf"), float("nan")]
    ),
    "str": st.sampled_from(["", "a", "b", "\x0b", "é"]),
}


def node_strategy(node):
    """A recipe, `build` turns it into one fresh value."""
    if is_none(node):
        return st.just(("lit", None))
    if isinstance(node, ast.Name):
        if node.id in ALIASES:
            return node_strategy(ast.parse(ALIASES[node.id], mode="eval").body)
        if node.id in SCALARS:
            return SCALARS[node.id].map(lambda v, k=node.id: ("scalar", k, v))
        if node.id == "datetime":
            return st.integers(1, 28).map(lambda d: ("datetime", d))
        return st.just(("class", node.id))
    if isinstance(node, ast.BinOp):
        return st.one_of(*[node_strategy(m) for m in flat_union(node)])
    head = node.value.id
    items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    if head == "Literal":
        return st.sampled_from([e.value for e in items]).map(lambda v: ("lit", v))
    if len(items) == 2 and is_ellipsis(items[1]):
        return st.lists(node_strategy(items[0]), max_size=3).map(
            lambda xs: ("tuple", tuple(xs))
        )
    return st.tuples(*[node_strategy(i) for i in items]).map(lambda xs: ("tuple", xs))


def build(spec):
    kind = spec[0]
    if kind == "lit":
        return spec[1]
    if kind == "scalar":
        _, name, value = spec
        return -float("nan") if name == "float" and math.isnan(value) else value
    if kind == "datetime":
        return datetime.datetime(2020, 1, spec[1])
    if kind == "tuple":
        return tuple(build(s) for s in spec[1])
    return restore(VERSION, spec[1], state_template(spec[1]))


def recipes(name):
    fields = {
        f: node_strategy(ast.parse(TYPES[name][f], mode="eval").body)
        for f in SCHEMA[name]
    }
    if name == "Deck":
        fields["schema_version"] = st.just(("scalar", "int", VERSION))
    return st.fixed_dictionaries(fields)


def instantiate(name, recipe):
    return restore(VERSION, name, {f: build(recipe[f]) for f in SCHEMA[name]})


def class_and_recipe():
    return st.sampled_from(sorted(SCHEMA)).flatmap(
        lambda n: recipes(n).map(lambda r: (n, r))
    )


def laws(a, b, c, equal=operator.eq):
    assert equal(a, a)
    assert equal(a, b)
    assert equal(b, a)
    assert equal(b, c)
    assert equal(a, c)
    assert hash(a) == hash(b) == hash(c) == hash(a)
    assert {a: 1}[c] == 1


# `test_malformed_state_is_refused` shows that no other value restores.
FIXED = {("Deck", "schema_version")}


def type_of(name, field):
    return ast.parse(TYPES[name][field], mode="eval").body


def expanded(node):
    while isinstance(node, ast.Name) and node.id in ALIASES:
        node = ast.parse(ALIASES[node.id], mode="eval").body
    return node


def is_variadic(items) -> bool:
    return len(items) == 2 and is_ellipsis(items[1])


def full(node):
    """A value of `node` with neither None nor an empty tuple where it has the choice, so that
    every part of it can change."""
    node = expanded(node)
    if isinstance(node, ast.BinOp):
        return full(next(m for m in flat_union(node) if not is_none(m)))
    if isinstance(node, ast.Subscript) and node.value.id == "tuple":
        items = node.slice.elts
        if is_variadic(items):
            return (full(items[0]),)
        return tuple(full(i) for i in items)
    return sample_node(node)


def holds(node, value) -> bool:
    node = expanded(node)
    if isinstance(node, ast.BinOp):
        return any(holds(m, value) for m in flat_union(node))
    if is_none(node):
        return value is None
    if isinstance(node, ast.Subscript):
        return type(value) is (str if node.value.id == "Literal" else tuple)
    return type(value).__name__ == node.id


def others(node, value) -> list:
    """Values of the ledger type `node`, each of which must compare unequal to `value`."""
    node = expanded(node)
    if isinstance(node, ast.BinOp):
        members = flat_union(node)
        if value is None:
            return [full(m) for m in members if not is_none(m)]
        found = others(next(m for m in members if holds(m, value)), value)
        return [*found, None] if any(map(is_none, members)) else found
    if isinstance(node, ast.Name):
        if node.id == "bool":
            return [not value]
        if node.id == "int":
            return [value + 7]
        if node.id == "float":
            return [3.25]
        if node.id == "str":
            return [value + "x"]
        if node.id == "datetime":
            return [value + datetime.timedelta(days=1)]
        field = next(f for f in SCHEMA[node.id] if (node.id, f) not in FIXED)
        state = state_of(value)
        changed = others(type_of(node.id, field), state[field])[0]
        return [restore(VERSION, node.id, {**state, field: changed})]
    items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    if node.value.id == "Literal":
        return [e.value for e in items if e.value != value]
    if is_variadic(items):
        found = [(*value, full(items[0]))]
        if value:
            found.append(value[:-1])
            found += [(v, *value[1:]) for v in others(items[0], value[0])]
        return found
    return [
        (*value[:at], v, *value[at + 1 :])
        for at, item in enumerate(items)
        for v in others(item, value[at])
    ]


def full_state(name) -> dict:
    return {f: full(type_of(name, f)) for f in SCHEMA[name]}


def assert_variants_differ(name, state, equal=operator.eq):
    base = restore(VERSION, name, state)
    for field in SCHEMA[name]:
        if (name, field) in FIXED:
            continue
        variants = others(type_of(name, field), state[field])
        assert variants, (name, field)
        for value in variants:
            other = restore(VERSION, name, {**state, field: value})
            assert not equal(other, base), (name, field)
            assert not equal(base, other), (name, field)


LAW = settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))


@LAW
@given(class_and_recipe())
def test_equal_triples_obey_the_laws(drawn):
    name, recipe = drawn
    a, b, c = (instantiate(name, recipe) for _ in range(3))
    laws(a, b, c)
    assert a is not b
    assert operator.ne(a, b) is False
    assert operator.ne(a, c) is False


@LAW
@given(class_and_recipe())
def test_a_one_field_variant_differs(drawn):
    name, recipe = drawn
    assert_variants_differ(name, {f: build(recipe[f]) for f in SCHEMA[name]})


@pytest.mark.parametrize("name", sorted(SCHEMA))
def test_every_comparable_field_is_part_of_the_value(name):
    assert_variants_differ(name, full_state(name))
    assert_variants_differ(name, state_template(name))


def test_the_variant_check_fails_for_a_comparison_that_drops_any_one_field():
    caught = 0
    for name, fields in SCHEMA.items():
        for dropped in fields:
            if (name, dropped) in FIXED:
                continue
            rest = [f for f in fields if f != dropped]

            def drops(a, b, rest=rest):
                return all(getattr(a, f) == getattr(b, f) for f in rest)

            with pytest.raises(AssertionError, match=f"'{dropped}'"):
                assert_variants_differ(name, full_state(name), equal=drops)
            caught += 1
    assert caught == sum(map(len, SCHEMA.values())) - len(FIXED)


def test_the_laws_fail_for_a_one_sided_float_normalisation():
    def zero_nan_on_the_left(a, b):
        left = tuple(0.0 if math.isnan(v) else v for v in a.values)
        return left == b.values

    nans = [series((float("nan"),)) for _ in range(3)]
    laws(*nans)
    with pytest.raises(AssertionError):
        laws(*nans, equal=zero_nan_on_the_left)


def test_the_laws_fail_for_a_hash_that_misses_the_normalisation():
    class RawHash:
        def __init__(self, obj):
            self.obj = obj

        def __eq__(self, other):
            return self.obj == other.obj

        def __hash__(self):
            return hash(self.obj.values)

    a, b = RawHash(series((float("nan"),))), RawHash(series((-float("nan"),)))
    assert a == b
    # Before 3.10 every NaN hashes to 0, so a raw hash cannot miss the normalisation there.
    assert (hash(a) != hash(b)) == (sys.version_info >= (3, 10))


# ----------------------------------------------------------- recursion and deep structures


def test_a_group_at_the_depth_limit_pickles_compares_and_hashes(generated, tmp_path):
    path = tmp_path / "deep.pptx"
    path.write_bytes(with_groups(generated, MAX_GROUP_DEPTH))
    deck, again = fast.parse(path), fast.parse(path)
    assert deck == again
    assert hash(deck) == hash(again)
    assert pickle.loads(pickle.dumps(deck)) == deck
    assert copy.deepcopy(deck) is deck


@pytest.mark.parametrize("limit", ["40", "100", "300", "5000"])
def test_a_deep_group_ends_cleanly_under_any_recursion_limit(
    generated, tmp_path, limit
):
    path = tmp_path / "deep.pptx"
    path.write_bytes(with_groups(generated, MAX_GROUP_DEPTH))
    code = (
        "import pickle, sys\n"
        "from rusty_pptx import fast\n"
        "a = fast.parse(sys.argv[1]); b = fast.parse(sys.argv[1])\n"
        "sys.setrecursionlimit(int(sys.argv[2]))\n"
        "for op in (lambda: a == b, lambda: hash(a), lambda: pickle.dumps(a), lambda: repr(a)):\n"
        "    try:\n        op()\n    except RecursionError:\n        pass\n"
        "print('ok')\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(path), limit],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-400:]
    assert done.stdout.strip() == "ok"
