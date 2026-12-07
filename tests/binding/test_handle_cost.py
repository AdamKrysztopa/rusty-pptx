"""R24: what one property read through the handle costs, counted rather than timed."""

from __future__ import annotations

from tests.binding_support import native

READS = 100_000


def test_uncontended_read_loop_counts():
    nat = native()
    pkg = nat._TestPackage.default()
    want = pkg.slide_width
    nat._handle_stats_reset()
    for _ in range(READS):
        pkg.slide_width  # noqa: B018 - the read is the measurement
    stats = nat._handle_stats()
    print(stats)
    assert stats["fast"] == READS, "one lock entry per read"
    assert stats["contended"] == 0
    assert stats["detached"] == 0, "an uncontended read keeps the GIL"
    assert stats["rust_allocs"] == 0, "a read allocates nothing on the Rust heap"
    assert pkg.slide_width == want


def test_element_lookup_counts():
    nat = native()
    pkg = nat._TestPackage.default()
    root = pkg.element([])
    nat._handle_stats_reset()
    for _ in range(READS):
        assert pkg.element([]) is root
    stats = nat._handle_stats()
    print(stats)
    assert stats["fast"] == READS
    assert stats["rust_allocs"] == 0, (
        "an interned hit allocates nothing on the Rust heap"
    )
