"""The package lock: no Python runs under it, waiting for it releases the GIL, two-package
operations lock in key order. Deadlock-prone cases run in a subprocess under a watchdog."""

from __future__ import annotations

import ast
import io
import os
import pathlib
import subprocess
import sys
import textwrap
import threading
import time

import pytest

from tests.binding_support import native

REPO = pathlib.Path(__file__).resolve().parents[2]
WATCHDOG_S = 30


def run_watched(body: str, timeout: float = WATCHDOG_S) -> list[str]:
    """Run `body` in a fresh interpreter; a hang past `timeout` fails as a deadlock."""
    script = "import faulthandler, io, sys, threading, time\n"
    script += f"faulthandler.dump_traceback_later({timeout - 2}, exit=True)\n"
    script += "from rusty_pptx import _native\n" + textwrap.dedent(body)
    try:
        done = subprocess.run(
            [sys.executable, "-c", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=REPO,
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(f"deadlock: no exit within {timeout} s\n{exc.stderr}")
    if done.stderr.startswith("Timeout ("):
        pytest.fail(f"deadlock: watchdog fired\n{done.stderr}")
    assert done.returncode == 0, done.stderr
    return done.stdout.splitlines()


def test_thread_save_vs_property_access_no_deadlock():
    lines = run_watched(
        """
        pkg = _native._TestPackage.default()
        _native._handle_stats_reset()
        stop = time.monotonic() + 3.0
        counts, errors = {}, []

        def loop(name, fn):
            n = 0
            try:
                while time.monotonic() < stop:
                    fn(n)
                    n += 1
            except BaseException as exc:
                errors.append(repr(exc))
            counts[name] = n

        def save(n):
            out = io.BytesIO()
            pkg.save(out)
            assert out.getvalue()[:2] == b"PK"

        def read(n):
            assert pkg.slide_width >= 9144000

        def write(n):
            pkg.slide_width = 9144000 + n

        threads = [threading.Thread(target=loop, args=("save", save))]
        threads += [threading.Thread(target=loop, args=(f"read{i}", read)) for i in range(2)]
        threads += [threading.Thread(target=loop, args=("write", write))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == [], errors
        out = io.BytesIO()
        pkg.save(out)
        assert _native._TestPackage.open(out).slide_width == pkg.slide_width
        stats = _native._handle_stats()
        print(sorted(counts.items()))
        print(stats["contended"])
        """
    )
    counts = dict(ast.literal_eval(lines[0]))
    assert set(counts) == {"save", "read0", "read1", "write"}
    assert all(n > 0 for n in counts.values()), counts
    assert int(lines[1]) > 0, "the run never contended for the lock"


def test_reentrant_callback_no_deadlock():
    lines = run_watched(
        """
        pkg = _native._TestPackage.default()
        before = pkg.slide_width

        class Sneaky(io.BytesIO):
            def read(self, n=-1):
                pkg.slide_width = pkg.slide_width + 1
                return super().read(n)

        class SneakyWriter:
            chunks = []
            def write(self, b):
                pkg.slide_width = pkg.slide_width + 1
                self.chunks.append(bytes(b))
                return len(b)
            def flush(self):
                pkg.slide_width = pkg.slide_width + 1

        pkg.set_blob_from("/docProps/thumbnail.jpeg", Sneaky(b"thumb"))
        assert pkg.blob("/docProps/thumbnail.jpeg") == b"thumb"
        after_read = pkg.slide_width
        writer = SneakyWriter()
        pkg.save(writer)
        reopened = _native._TestPackage.open(io.BytesIO(b"".join(writer.chunks)))
        print(before, after_read, reopened.slide_width, pkg.slide_width, len(writer.chunks))

        other = _native._TestPackage.default()
        class TouchOther(io.BytesIO):
            def read(self, n=-1):
                other.slide_width = 1
                out = io.BytesIO()
                other.save(out)
                return super().read(n)
        deck = io.BytesIO()
        pkg.save(deck)
        third = _native._TestPackage.open(TouchOther(deck.getvalue()))
        print(other.slide_width, third.slide_width == pkg.slide_width)
        """
    )
    before, after_read, saved_width, now, writes = map(int, lines[0].split())
    assert after_read > before
    assert after_read < saved_width < now, "parts serialize when their turn comes"
    assert now == after_read + writes + 1
    assert lines[1] == "1 True"


def test_two_package_operations_lock_in_key_order():
    lines = run_watched(
        """
        a = _native._TestPackage.default()
        b = _native._TestPackage.default()
        a.slide_width, b.slide_width = 111, 222
        _native._pair_test_seam(200, False)
        stop = time.monotonic() + 2.0
        counts = {}
        def loop(name, dst, src):
            n = 0
            while time.monotonic() < stop:
                dst.copy_slide_width_from(src)
                n += 1
            counts[name] = n
        ts = [threading.Thread(target=loop, args=("ab", a, b)),
              threading.Thread(target=loop, args=("ba", b, a))]
        for t in ts: t.start()
        for t in ts: t.join()
        a.copy_slide_width_from(a)
        print(counts["ab"], counts["ba"], a.slide_width == b.slide_width)
        """
    )
    ab, ba, same = lines[0].split()
    assert int(ab) > 0 and int(ba) > 0 and same == "True"


def test_unordered_pair_locking_deadlocks():
    """Negative control: the seam that ignores key order hangs the same workload, so the
    ordering test above can fail."""
    script = """
        a = _native._TestPackage.default()
        b = _native._TestPackage.default()
        _native._pair_test_seam(20000, True)
        ts = [threading.Thread(target=a.copy_slide_width_from, args=(b,)),
              threading.Thread(target=b.copy_slide_width_from, args=(a,))]
        for t in ts: t.start()
        for t in ts: t.join()
        print("finished")
        """
    with pytest.raises(pytest.fail.Exception, match="deadlock"):
        run_watched(script, timeout=6)


def test_waiting_for_the_lock_releases_the_gil():
    nat = native()
    pkg = nat._TestPackage.default()
    nat._handle_stats_reset()
    holder = threading.Thread(target=pkg.hold, args=(1.0,))
    holder.start()
    while not nat._holding():
        time.sleep(0.001)
    box = {}
    waiter = threading.Thread(target=lambda: box.update(width=pkg.slide_width))
    waiter.start()
    spins = 0
    while waiter.is_alive():
        spins += 1
    holder.join()
    waiter.join()
    assert box["width"] == pkg.slide_width
    assert nat._handle_stats()["contended"] == 1
    assert spins > 10_000, "the waiting thread kept the GIL"


def test_python_under_the_lock_is_refused():
    with pytest.raises(RuntimeError, match="package lock"):
        native()._lock_rule_violation()


def test_panic_in_a_write_poisons_the_package():
    nat = native()
    pkg, other = nat._TestPackage.default(), nat._TestPackage.default()
    with pytest.raises(BaseException, match="deliberate") as info:
        pkg.panic_under_lock()
    assert type(info.value).__name__ == "PanicException"
    for access in (
        lambda: pkg.slide_width,
        lambda: setattr(pkg, "slide_width", 1),
        lambda: pkg.save(io.BytesIO()),
        lambda: other.copy_slide_width_from(pkg),
    ):
        with pytest.raises(RuntimeError, match=r"panic.*\(deliberate\)"):
            access()
    assert other.slide_width > 0, "another package is unaffected"
    assert other.element([]).tag.endswith("}presentation"), (
        "thread still marked as holding"
    )


ACCESSES = {
    "read": lambda pkg, other: pkg.slide_width,
    "write": lambda pkg, other: setattr(pkg, "slide_width", 1),
    "save": lambda pkg, other: pkg.save(io.BytesIO()),
    "pair, poisoned package first": lambda pkg, other: pkg.copy_slide_width_from(other),
    "pair, poisoned package second": lambda pkg, other: other.copy_slide_width_from(
        pkg
    ),
}


@pytest.mark.parametrize("poisoned_has_lower_key", [True, False])
@pytest.mark.parametrize("access", ACCESSES)
def test_poison_is_seen_by_a_thread_that_was_already_waiting(
    access, poisoned_has_lower_key
):
    """The usable() check precedes the wait, so a thread blocked on the lock while another
    thread panics under it must look again once it has the lock."""
    nat = native()
    if poisoned_has_lower_key:
        pkg = nat._TestPackage.default()
        other = nat._TestPackage.default()
    else:
        other = nat._TestPackage.default()
        pkg = nat._TestPackage.default()
    other.slide_width = 111

    def panics():
        with pytest.raises(BaseException, match="deliberate"):
            pkg.hold_then_panic(0.5)

    holder = threading.Thread(target=panics)
    holder.start()
    while not nat._holding():
        time.sleep(0.001)
    box = {}

    def blocked():
        try:
            ACCESSES[access](pkg, other)
            box["result"] = "returned"
        except RuntimeError as exc:
            box["result"] = str(exc)

    waiter = threading.Thread(target=blocked)
    waiter.start()
    waiter.join()
    holder.join()
    assert "package is unusable" in box["result"], box
    assert "(deliberate)" in box["result"], box
    assert other.slide_width == 111, "the other package is unchanged"


def test_reentering_the_same_package_from_a_closure_raises():
    pkg = native()._TestPackage.default()
    with pytest.raises(RuntimeError, match="package lock is held"):
        pkg.call_under_lock(lambda: pkg.slide_width)
    with pytest.raises(RuntimeError, match="package lock is held"):
        pkg.call_under_lock(lambda: setattr(pkg, "slide_width", 1))
    assert pkg.slide_width > 1


def test_locking_a_second_package_from_a_closure_raises():
    nat = native()
    a, b = nat._TestPackage.default(), nat._TestPackage.default()
    for nested in (
        lambda: b.slide_width,
        lambda: b.save(io.BytesIO()),
        lambda: b.copy_slide_width_from(a),
        lambda: nat._TestPackage.open(io.BytesIO(b"")),
    ):
        with pytest.raises(RuntimeError, match="package lock is held"):
            a.call_under_lock(nested)
    assert b.slide_width == a.slide_width


@pytest.mark.parametrize("held", ["lower key", "higher key"])
def test_pair_waits_when_only_the_second_lock_is_busy(held):
    """No pause seam: the first try_lock succeeds, the second fails, so the pair drops the
    first lock, releases the GIL and takes both in key order."""
    nat = native()
    a, b = nat._TestPackage.default(), nat._TestPackage.default()
    a.slide_width, b.slide_width = 111, 222
    busy = b if held == "higher key" else a
    dst, src = (a, b) if held == "higher key" else (b, a)
    holder = threading.Thread(target=busy.hold, args=(0.5,))
    holder.start()
    while not nat._holding():
        time.sleep(0.001)
    nat._handle_stats_reset()
    spins = 0
    copier = threading.Thread(target=dst.copy_slide_width_from, args=(src,))
    copier.start()
    while copier.is_alive():
        spins += 1
    holder.join()
    stats = nat._handle_stats()
    assert (stats["fast"], stats["contended"]) == (0, 1)
    assert dst.slide_width == src.slide_width
    assert spins > 10_000, "the waiting thread kept the GIL"


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires fork")
def test_fork_while_another_thread_holds_the_lock():
    lines = run_watched(
        """
        import os, warnings
        warnings.simplefilter("ignore", DeprecationWarning)
        pkg = _native._TestPackage.default()
        free = _native._TestPackage.default()
        holder = threading.Thread(target=pkg.hold, args=(3.0,))
        holder.start()
        while not _native._holding():
            time.sleep(0.001)
        pid = os.fork()
        if pid == 0:
            try:
                pkg.slide_width
                out = "no error"
            except RuntimeError as exc:
                out = str(exc)
            out += " | " + str(free.slide_width > 0)
            print(out, flush=True)
            os._exit(0)
        os.waitpid(pid, 0)
        holder.join()
        print("parent", pkg.slide_width > 0)
        """
    )
    assert lines[0] == "no error | True"
    assert lines[1] == "parent True"


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires fork")
def test_children_of_a_fork_that_found_the_lock_held_and_awaited_share_the_package():
    lines = run_watched(
        """
        import os, warnings
        warnings.simplefilter("ignore", DeprecationWarning)
        pkg = _native._TestPackage.default()
        holder = threading.Thread(target=pkg.hold, args=(3.0,))
        holder.start()
        while not _native._holding():
            time.sleep(0.001)
        waiters = [threading.Thread(target=lambda: pkg.slide_width) for _ in range(3)]
        for waiter in waiters:
            waiter.start()
        time.sleep(0.2)
        pid = os.fork()
        if pid == 0:
            seen, errors = [], []

            def reader():
                try:
                    for _ in range(200):
                        seen.append(pkg.slide_width)
                except BaseException as exc:
                    errors.append(repr(exc))

            readers = [threading.Thread(target=reader) for _ in range(6)]
            for t in readers:
                t.start()
            for t in readers:
                t.join()
            grandchild = os.fork()
            if grandchild == 0:
                os._exit(0 if pkg.slide_width > 0 else 1)
            _, status = os.waitpid(grandchild, 0)
            print(len(seen), errors, os.waitstatus_to_exitcode(status), flush=True)
            os._exit(0)
        os.waitpid(pid, 0)
        holder.join()
        for waiter in waiters:
            waiter.join()
        print("parent", pkg.slide_width > 0)
        """
    )
    assert lines[0] == "1200 [] 0"
    assert lines[1] == "parent True"
