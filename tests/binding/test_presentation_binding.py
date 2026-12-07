"""R24 for the walking skeleton: what opening a deck and reading its slide size and core
properties costs, counted (lock entries and Rust allocations) rather than timed."""

from __future__ import annotations

import pathlib

from rusty_pptx import Presentation

from tests.binding_support import native

REPO = pathlib.Path(__file__).resolve().parents[2]
DECK = str(REPO / "bench" / "fixtures" / "deck300.pptx")
READS = 5_000
TEXT = (
    "author",
    "category",
    "comments",
    "content_status",
    "identifier",
    "keywords",
    "language",
    "last_modified_by",
    "subject",
    "title",
    "version",
)
STAMPS = ("created", "last_printed", "modified")
ALL = (*TEXT, *STAMPS, "revision")


def counted(fn, reads=READS):
    nat = native()
    fn()
    nat._handle_stats_reset()
    for _ in range(reads):
        fn()
    return nat._handle_stats()


def test_a_slide_size_read_takes_one_lock_entry_and_no_gil_release():
    prs = Presentation(DECK)
    for name in ("slide_width", "slide_height"):
        stats = counted(lambda name=name: getattr(prs, name))
        print(name, stats)
        assert stats["fast"] == READS
        assert stats["contended"] == stats["detached"] == 0
        assert stats["rust_allocs"] <= 8 * READS


def test_a_core_property_read_takes_one_lock_entry_and_no_gil_release():
    cp = Presentation(DECK).core_properties
    allocs = {n: 3 for n in TEXT} | {n: 10 for n in STAMPS} | {"revision": 5}
    allocs["last_printed"] = 3
    for name in ALL:
        stats = counted(lambda name=name: getattr(cp, name))
        print(name, stats)
        assert stats["fast"] == READS, name
        assert stats["contended"] == stats["detached"] == 0, name
        assert stats["rust_allocs"] <= allocs[name] * READS, name


def test_reaching_the_core_properties_again_takes_no_lock_entry():
    prs = Presentation(DECK)
    first = prs.core_properties
    stats = counted(lambda: prs.core_properties)
    print(stats)
    assert stats["fast"] == stats["contended"] == stats["detached"] == 0
    assert stats["rust_allocs"] == 0
    assert prs.core_properties is first
    stats = counted(lambda: prs.part)
    assert stats["fast"] == 0 and stats["rust_allocs"] == 0


def test_the_open_path_counts():
    nat = native()
    nat._handle_stats_reset()
    prs = Presentation(DECK)
    opened = nat._handle_stats()
    nat._handle_stats_reset()
    prs.slide_width, prs.slide_height  # noqa: B018 - the reads are the measurement
    cp = prs.core_properties
    values = [getattr(cp, name) for name in ALL]
    reads = nat._handle_stats()
    print("open", opened)
    print("reads", reads)
    assert len(values) == len(ALL)
    assert opened["contended"] == opened["detached"] == 0
    assert opened["fast"] + opened["contended"] <= 8, (
        "opening locks the package a few times"
    )
    assert reads["contended"] == reads["detached"] == 0
    assert reads["fast"] <= 2 + len(ALL) + 4, (
        "one entry per property read, a few more for the first reach"
    )
