"""A `_Relationships` iterator is one cursor over a live collection: readers that wait for the
package lock together still take one key each."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from tests.binding_support import native

DECK = Path(__file__).resolve().parents[1] / "corpus" / "upstream" / "minimal.pptx"


def test_shared_iterator_under_contention():
    nat = native()
    from rusty_pptx.opc.package import OpcPackage

    package = OpcPackage.open(str(DECK))
    expected = list(package._rels)
    assert len(expected) >= 3
    it = iter(package._rels)
    nat._handle_stats_reset()
    holder = threading.Thread(target=nat._hold_opc_package, args=(package, 0.5))
    holder.start()
    while not nat._holding():
        time.sleep(0.001)
    barrier = threading.Barrier(2)
    seen = []

    def read():
        barrier.wait()
        seen.append(next(it))

    readers = [threading.Thread(target=read) for _ in range(2)]
    for t in readers:
        t.start()
    for t in [*readers, holder]:
        t.join(10)
    assert nat._handle_stats()["contended"] >= 2, "both readers must wait for the lock"
    assert sorted(seen) == sorted(expected[:2])
    assert list(it) == expected[2:]
