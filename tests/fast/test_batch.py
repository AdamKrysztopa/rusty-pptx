"""The batch calls: every slot equals the single-source call, inputs fail one at a time, the lowest
ordinal's error is the one raised, and the worker count changes nothing."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import threading

import pytest
from rusty_pptx import fast

from tests import child_watch
from tests.fast import export_support as ex
from tests.fast import search_reference as ref
from tests.fast import support
from tests.fast.tree import to_tree

INPUTS = support.inputs()
SAMPLE = support.CHARTS
WORKERS = [1, 4]
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024


def tree(deck):
    """The whole ordered tree: both sides are FAST, so nothing is dropped or sorted."""
    return to_tree(deck)


def slot_difference(slot_tree, single_tree):
    return support.first_difference(slot_tree, single_tree)


def ids(paths):
    return [str(p.relative_to(support.REPO)) for p in paths]


@pytest.fixture(scope="module")
def singles():
    return {p: tree(fast.parse(p)) for p in INPUTS}


def add_diagnostic(tree):
    tree["diagnostics"].append({"_": "Diagnostic", "code": "planted"})


def reverse_parts(tree):
    tree["parts"].reverse()


def reverse_relationships(tree):
    tree["relationships"].reverse()


def reverse_part_relationships(tree):
    next(p for p in tree["parts"] if len(p["relationships"]) > 1)[
        "relationships"
    ].reverse()


def reverse_slide_relationships(tree):
    next(s for s in tree["slides"] if len(s["relationships"]) > 1)[
        "relationships"
    ].reverse()


@pytest.mark.parametrize(
    "plant",
    [
        add_diagnostic,
        reverse_parts,
        reverse_relationships,
        reverse_part_relationships,
        reverse_slide_relationships,
    ],
)
def test_the_slot_comparison_sees_diagnostics_and_ordering(plant):
    slot = fast.parse_many([support.DECK300])[0]
    planted = to_tree(slot)
    plant(planted)
    assert slot_difference(planted, tree(slot)) is not None
    assert slot_difference(to_tree(slot), tree(slot)) is None


def test_a_slot_keeps_the_diagnostics_of_its_deck(singles):
    with_diagnostics = [p for p in INPUTS if singles[p]["diagnostics"]]
    assert with_diagnostics, "no input has a diagnostic to compare"
    for path, deck in zip(with_diagnostics, fast.parse_many(with_diagnostics)):
        assert tree(deck)["diagnostics"] == singles[path]["diagnostics"], path.name


@pytest.mark.parametrize("workers", WORKERS)
def test_parse_many_slots_equal_parse(singles, workers):
    decks = fast.parse_many(INPUTS, workers=workers)
    assert len(decks) == len(INPUTS)
    for path, deck in zip(INPUTS, decks):
        assert type(deck) is fast.Deck
        found = slot_difference(to_tree(deck), singles[path])
        assert found is None, f"{path.name}: {found}"


@pytest.mark.parametrize("indent", [None, 0, 2, 8])
@pytest.mark.parametrize("workers", WORKERS)
def test_to_json_many_slots_equal_to_json_byte_for_byte(indent, workers):
    got = fast.to_json_many(INPUTS, indent=indent, workers=workers)
    assert len(got) == len(INPUTS)
    for path, blob in zip(INPUTS, got):
        assert type(blob) is bytes
        assert blob == fast.to_json(path, indent=indent), path.name


@pytest.mark.parametrize("workers", WORKERS)
def test_extract_text_many_slots_equal_extract_text_for_every_flag(workers):
    for notes, tables in ex.FLAGS:
        got = fast.extract_text_many(
            INPUTS, notes=notes, tables=tables, workers=workers
        )
        assert len(got) == len(INPUTS)
        for path, records in zip(INPUTS, got):
            assert type(records) is tuple
            assert [ex.as_dict(r) for r in records] == ex.candidate_records(
                path, notes, tables
            ), path.name


def test_the_default_worker_count_gives_the_same_results():
    paths = INPUTS[:12]
    assert fast.to_json_many(paths) == fast.to_json_many(paths, workers=1)
    assert fast.to_json_many(paths, workers=64) == fast.to_json_many(paths, workers=1)


def test_a_comparison_of_the_slots_sees_a_swapped_pair_and_a_changed_deck(singles):
    paths = INPUTS[:6]
    decks = [tree(d) for d in fast.parse_many(paths)]
    wanted = [singles[p] for p in paths]
    assert decks == wanted
    swapped = [decks[1], decks[0], *decks[2:]]
    assert swapped != wanted
    altered = [dict(decks[0], slide_width=-1), *decks[1:]]
    assert support.first_difference(altered[0], wanted[0]) is not None


CALLS = {
    "search": lambda sources, **options: [
        ref.as_tuple(hit) for hit in fast.search(sources, "e", **options)
    ],
    "parse_many": lambda sources, **options: [
        to_tree(deck) for deck in fast.parse_many(sources, **options)
    ],
    "to_json_many": fast.to_json_many,
    "extract_text_many": lambda sources, **options: [
        [ex.as_dict(record) for record in records]
        for records in fast.extract_text_many(sources, **options)
    ],
}


# ---- every input form, in one batch


class Chunked:
    def __init__(self, data, step):
        self.data, self.step, self.at = data, step, 0

    def read(self, n=-1):
        chunk = self.data[self.at : self.at + self.step]
        self.at += len(chunk)
        return chunk


def forms(path):
    data = path.read_bytes()
    return [
        str(path),
        path,
        data,
        bytearray(data),
        memoryview(data),
        memoryview(bytearray(data)),
        io.BytesIO(data),
        Chunked(data, 1000),
    ]


def test_every_input_form_fills_its_own_slot_alongside_the_others():
    other = support.DECK300
    sources = [*forms(SAMPLE), other, *forms(SAMPLE)[:3], str(other)]
    got = fast.parse_many(iter(sources))
    assert len(got) == len(sources)
    expected = tree(fast.parse(SAMPLE))
    for source, deck in zip(sources, got):
        wanted = tree(fast.parse(other)) if source in (other, str(other)) else expected
        assert tree(deck) == wanted


def test_a_generator_and_duplicate_inputs_get_one_slot_per_occurrence():
    def sources():
        for _ in range(3):
            yield SAMPLE
            yield str(SAMPLE)

    got = fast.to_json_many(sources())
    assert len(got) == 6
    assert len(set(got)) == 1 and got[0] == fast.to_json(SAMPLE)


def test_a_stream_listed_twice_is_consumed_by_the_first_slot():
    stream = io.BytesIO(SAMPLE.read_bytes())
    got = fast.parse_many([stream, stream], on_error="return")
    assert type(got[0]) is fast.Deck
    assert isinstance(got[1], fast.ParseError)


def test_a_buffer_changed_after_the_call_does_not_change_the_result():
    buffer = bytearray(SAMPLE.read_bytes())
    deck = fast.parse_many([buffer])[0]
    before = tree(deck)
    buffer[:] = b"\0" * len(buffer)
    assert tree(deck) == before


class Overwrites(io.BytesIO):
    """A later source that zeroes `victim` while the call is still taking its sources."""

    def __init__(self, data, victim):
        super().__init__(data)
        self.victim = victim

    def read(self, n=-1):
        self.victim[:] = bytes(len(self.victim))
        return super().read(n)


@pytest.mark.parametrize("name", sorted(CALLS))
@pytest.mark.parametrize(
    "form",
    [bytearray, lambda data: memoryview(bytearray(data))],
    ids=["bytearray", "memoryview"],
)
def test_a_buffer_a_later_source_changes_is_read_as_it_was(form, name):
    data = SAMPLE.read_bytes()
    buffer = form(data)
    got = CALLS[name]([buffer, Overwrites(data, buffer)])
    assert bytes(buffer) == bytes(len(data)), "the later source did not run"
    assert got == CALLS[name]([data, data])


# ---- inputs that fail


class FailingRead:
    def __init__(self, error):
        self.error = error

    def read(self, n=-1):
        raise self.error


@pytest.fixture
def bad(tmp_path):
    over = tmp_path / "over.pptx"
    with open(over, "wb") as f:
        f.truncate(MAX_ARCHIVE_BYTES + 1)
    malformed = support.rewrite(
        SAMPLE, {"ppt/slides/slide1.xml": lambda data: data[: len(data) // 2]}
    )
    return {
        "corrupt zip": (b"not a zip at all", fast.ParseError, None),
        "malformed xml": (malformed, fast.ParseError, None),
        "missing file": (
            tmp_path / "missing.pptx",
            FileNotFoundError,
            FileNotFoundError,
        ),
        "directory": (tmp_path, IsADirectoryError, IsADirectoryError),
        "over the budget": (over, fast.ParseError, None),
        "failing read": (FailingRead(OSError("boom")), OSError, OSError),
        "truncated stream": (
            io.BytesIO(SAMPLE.read_bytes()[:-100]),
            fast.ParseError,
            None,
        ),
        "text stream": (io.StringIO("text"), fast.ParseError, None),
        "a number": (3, TypeError, TypeError),
    }


KINDS = [
    "corrupt zip",
    "malformed xml",
    "missing file",
    "directory",
    "over the budget",
    "failing read",
    "truncated stream",
    "text stream",
    "a number",
]


def describe(slot):
    cause = slot.__cause__
    return (type(slot).__name__, str(slot), None if cause is None else type(cause))


@pytest.mark.parametrize("kind", KINDS)
def test_a_bad_input_raises_its_own_error_and_returns_a_parse_error_in_its_slot(
    bad, kind
):
    source, raised, cause = bad[kind]
    sources = [SAMPLE, source, SAMPLE]
    with pytest.raises(raised) as info:
        fast.parse_many(sources)
    if raised is OSError and kind == "failing read":
        assert str(info.value) == "boom"
    again = bad_again(kind, source)
    got = fast.parse_many([SAMPLE, again, SAMPLE], on_error="return")
    assert len(got) == 3
    assert type(got[0]) is fast.Deck and type(got[2]) is fast.Deck
    assert isinstance(got[1], fast.ParseError)
    assert type(got[1].__cause__) is cause if cause else got[1].__cause__ is None


def bad_again(kind, source):
    """A fresh copy of a source a call may have consumed."""
    if kind == "truncated stream":
        return io.BytesIO(SAMPLE.read_bytes()[:-100])
    if kind == "text stream":
        return io.StringIO("text")
    return source


@pytest.mark.parametrize("call", ["parse_many", "to_json_many", "extract_text_many"])
def test_every_batch_call_returns_one_parse_error_per_failed_input(bad, call):
    function = getattr(fast, call)
    sources = [SAMPLE]
    for kind in KINDS:
        sources.append(bad_again(kind, bad[kind][0]))
        sources.append(SAMPLE)
    got = function(sources, on_error="return")
    assert len(got) == len(sources)
    for at, slot in enumerate(got):
        if at % 2 == 0:
            assert not isinstance(slot, fast.ParseError)
        else:
            assert isinstance(slot, fast.ParseError)


def test_the_results_of_a_failing_batch_do_not_depend_on_the_worker_count(bad):
    def run(workers):
        sources = [SAMPLE]
        for kind in KINDS:
            sources.append(bad_again(kind, bad[kind][0]))
            sources.append(SAMPLE if kind != "directory" else support.DECK300)
        got = fast.to_json_many(sources, on_error="return", workers=workers)
        return [x if isinstance(x, bytes) else describe(x) for x in got]

    assert run(1) == run(4)
    assert run(1) == run(2)


def test_search_raises_the_error_of_the_lowest_ordinal(bad):
    for kind in KINDS:
        source, raised, _ = bad[kind]
        with pytest.raises(raised):
            fast.search([SAMPLE, source, SAMPLE], "a")


def test_a_detached_error_of_a_lower_ordinal_wins_over_an_attached_one(bad):
    detached = bad["corrupt zip"][0]
    attached = FailingRead(OSError("attached"))
    for call in (
        lambda s: fast.parse_many(s),
        lambda s: fast.to_json_many(s),
        lambda s: fast.extract_text_many(s),
        lambda s: fast.search(s, "a"),
    ):
        with pytest.raises(fast.ParseError):
            call([SAMPLE, detached, attached])
        with pytest.raises(OSError, match="attached"):
            call([SAMPLE, FailingRead(OSError("attached")), detached])
        with pytest.raises(FileNotFoundError):
            call([SAMPLE, bad["missing file"][0], FailingRead(OSError("attached"))])


def test_the_lowest_ordinal_wins_whichever_worker_finishes_first(bad):
    big, small = support.DECK300, SAMPLE
    corrupt_late = [big, b"junk", small, bad["missing file"][0]]
    for workers in WORKERS:
        with pytest.raises(fast.ParseError):
            fast.parse_many(corrupt_late, workers=workers)
    missing_first = [bad["missing file"][0], big, b"junk"]
    for workers in WORKERS:
        with pytest.raises(FileNotFoundError):
            fast.parse_many(missing_first, workers=workers)


def test_a_failure_of_one_input_does_not_cancel_the_others(bad):
    sources = [b"junk", SAMPLE, bad["missing file"][0], support.DECK300, b"junk"]
    got = fast.to_json_many(sources, on_error="return", workers=4)
    assert isinstance(got[0], fast.ParseError) and isinstance(got[4], fast.ParseError)
    assert got[1] == fast.to_json(SAMPLE) and got[3] == fast.to_json(support.DECK300)


def test_an_error_that_is_not_an_exception_ends_the_call(bad):
    for error in (KeyboardInterrupt(), SystemExit(3), MemoryError()):
        for mode in ("raise", "return"):
            with pytest.raises(type(error)):
                fast.parse_many([SAMPLE, FailingRead(error), SAMPLE], on_error=mode)


def test_a_failure_of_the_outer_iterator_ends_the_call():
    def sources():
        yield SAMPLE
        raise RuntimeError("the generator broke")

    for call in (fast.parse_many, fast.to_json_many, fast.extract_text_many):
        with pytest.raises(RuntimeError, match="broke"):
            call(sources(), on_error="return")
    with pytest.raises(RuntimeError, match="broke"):
        fast.search(sources(), "a")


def test_an_original_error_with_a_parse_error_already_is_not_wrapped(bad):
    got = fast.parse_many([b"junk"], on_error="return")[0]
    assert type(got) is fast.ParseError and got.__cause__ is None
    wrapped = fast.parse_many([FailingRead(ValueError("odd"))], on_error="return")[0]
    assert type(wrapped) is fast.ParseError
    assert type(wrapped.__cause__) is ValueError and "odd" in str(wrapped)


# ---- workers, threads, fork


def probe(call, parties):
    """`(threads that projected, most threads one deck's reader used, projections at once)` of
    the batch `call` makes; its first projections wait until `parties` are running."""
    return fast._native._fast_batch_probe(call, parties)


@pytest.mark.parametrize("name", sorted(CALLS))
@pytest.mark.parametrize("workers", [1, 2, 4])
def test_a_batch_projects_on_every_requested_worker_at_once(name, workers):
    sources = [SAMPLE] * 12
    got = probe(lambda: CALLS[name](sources, workers=workers), workers)
    assert got == (workers, 1, workers)


def test_a_batch_uses_no_more_workers_than_it_has_decks():
    def run(sources, parties):
        return probe(lambda: fast.to_json_many(sources, workers=4), parties)

    assert run([SAMPLE], 1) == (1, 1, 1)
    assert run([SAMPLE] * 2, 2) == (2, 1, 2)
    assert run([], 0) == (0, 0, 0)


def test_concurrent_batches_agree():
    paths = INPUTS[:10]
    expected = fast.to_json_many(paths, workers=1)
    results = [None] * 8
    errors = []

    def work(i):
        try:
            results[i] = fast.to_json_many(paths, workers=3)
        except Exception as error:  # noqa: BLE001 - a thread's failure is the result
            errors.append(error)

    pool = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in pool:
        t.start()
    for t in pool:
        t.join()
    assert not errors
    assert all(r == expected for r in results)


FORK = """
import os, sys
from rusty_pptx import fast
paths = sys.argv[1:]
before = fast.to_json_many(paths, workers=4)
pid = os.fork()
if pid == 0:
    try:
        again = fast.to_json_many(paths, workers=4)
        keys = lambda hits: [(h.source, h.path, h.start) for h in hits]
        same = keys(fast.search(paths, "e", workers=4)) == keys(fast.search(paths, "e", workers=1))
        os._exit(0 if again == before and same else 1)
    except BaseException:
        os._exit(2)
_, status = os.waitpid(pid, 0)
sys.exit(os.waitstatus_to_exitcode(status))
"""


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no fork")
def test_a_child_forked_after_a_batch_can_run_a_batch():
    done = subprocess.run(
        [sys.executable, "-c", FORK, str(support.DECK300), str(SAMPLE)],
        cwd=support.REPO,
        env={**os.environ, "PYTHONPATH": str(support.REPO)},
        timeout=120,
        check=False,
        capture_output=True,
    )
    assert done.returncode == 0, done.stderr.decode()[-2000:]


def test_unread_sources_stay_unread_when_a_later_option_is_wrong():
    for call in (fast.parse_many, fast.to_json_many, fast.extract_text_many):
        with pytest.raises(ValueError):
            call(support.Unread(), on_error="neither")


REENTER = """
import sys, threading
from rusty_pptx import fast

SENTINEL = 20_000
CALLS = {
    "search": lambda src: fast.search([src], "x"),
    "parse_many": lambda src: fast.parse_many([src]),
    "to_json_many": lambda src: fast.to_json_many([src]),
    "extract_text_many": lambda src: fast.extract_text_many([src]),
}
call = CALLS[sys.argv[1]]
deepest = 0


class Bottom(BaseException):
    pass


class Again:
    def read(self, n=-1):
        global deepest
        deepest += 1
        if deepest == SENTINEL:
            raise Bottom
        return call(Again())


def work():
    sys.setrecursionlimit(10 * SENTINEL)
    try:
        call(Again())
    except BaseException as error:
        print(type(error).__name__, deepest)


threading.stack_size(512 * 1024)
worker = threading.Thread(target=work)
worker.start()
worker.join()
"""


@pytest.mark.parametrize("name", sorted(CALLS))
def test_a_read_that_re_enters_the_batch_without_end_is_stopped_by_the_stack_guard(
    name,
):
    """The recursion limit is far above what the small stack holds, so only the native guard can
    raise before the thread overflows."""
    verdict = child_watch.run([sys.executable, "-I", "-c", REENTER, name], 120)
    assert verdict.kind == "ok", (
        f"{verdict.kind} {verdict.code} {verdict.stderr[-500:]}"
    )
    error, deepest = verdict.stdout.split()
    assert error == "RecursionError"
    assert 2 <= int(deepest) < 20_000


class Nests(io.BytesIO):
    """A source whose first read runs the same batch again, `depth` times deep."""

    def __init__(self, call, depth, seen):
        super().__init__(SAMPLE.read_bytes())
        self.call, self.depth, self.seen = call, depth, seen

    def read(self, n=-1):
        if self.depth:
            inner = Nests(self.call, self.depth - 1, self.seen)
            self.depth = 0
            self.seen.append(self.call([support.DECK300, inner, SAMPLE]))
        return super().read(n)


@pytest.mark.parametrize("name", sorted(CALLS))
def test_a_finite_re_entry_leaves_the_neighbouring_slots_as_they_were(name):
    call, seen = CALLS[name], []
    expected = call([support.DECK300, SAMPLE, SAMPLE])
    got = call([support.DECK300, Nests(call, 4, seen), SAMPLE])
    assert got == expected
    assert len(seen) == 4 and all(inner == expected for inner in seen)
