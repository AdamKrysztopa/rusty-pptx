"""kit::iter: a chain of generators held by a native walk behaves as the chain of real generators:
the levels outside the one whose code runs are executing (a reentrant step is a ValueError), the levels
inside it are suspended and can be stepped, an error finishes the level and the ones outside it, and
no native stack is spent per level.

The oracle is the script of three nested generator functions, run as written and through
`_KitMap`, whose body is the same function over a chain of `_KitMap`s."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from tests.binding_support import native

HOOKS = {}


def py_level(n, inner):
    for x in inner:
        h = HOOKS.get(n)
        if h:
            h()
        yield (n, x)


def hook_of(n):
    return lambda: (HOOKS.get(n) or (lambda: None))()


def native_level(n, inner):
    return native()._kit_map(inner, n, hook_of(n))


def chain(make, src=(1, 2, 3)):
    a = make(1, iter(src))
    b = make(2, a)
    c = make(3, b)
    return a, b, c


def run(label, call):
    try:
        return (label, "value", call())
    except BaseException as error:  # noqa: BLE001 - the transcript records every kind
        return (label, type(error).__name__, str(error))


def transcript(make, script):
    HOOKS.clear()
    a, b, c = chain(make)
    levels = {"a": a, "b": b, "c": c}
    log = []
    for step in script(levels):
        log.append(run(*step))
    HOOKS.clear()
    return log


def reenter(level_of_hook, target):
    def script(levels):
        HOOKS[level_of_hook] = lambda: next(levels[target])
        yield "reenter", lambda: next(levels["c"])
        HOOKS.clear()
        yield "then c", lambda: next(levels["c"])
        yield "then a", lambda: next(levels["a"])

    return script


def error_at(level):
    def script(levels):
        def boom():
            raise KeyError(f"boom{level}")

        HOOKS[level] = boom
        yield "error", lambda: next(levels["c"])
        HOOKS.clear()
        for name in "cba":
            yield "then " + name, lambda n=name: next(levels[n])

    return script


def control(kind, target):
    def script(levels):
        yield "first", lambda: next(levels["c"])
        if kind == "close":
            yield "close", levels[target].close
        else:
            yield "throw", lambda: levels[target].throw(ValueError("t"))
        for name in "cba":
            yield "then " + name, lambda n=name: next(levels[n])

    return script


def while_running(kind):
    def script(levels):
        if kind == "close":
            HOOKS[1] = lambda: levels["b"].close()
        else:
            HOOKS[1] = lambda: levels["c"].throw(ValueError("t"))
        yield kind, lambda: next(levels["c"])
        HOOKS.clear()
        yield "then c", lambda: next(levels["c"])

    return script


def sends(levels):
    yield "send non-None on a level never started", lambda: levels["b"].send(1)
    yield "first", lambda: next(levels["c"])
    yield "send on a level that was only held", lambda: levels["a"].send(1)
    yield "send on the outer", lambda: levels["c"].send(1)


CASES = {}
for L in (1, 2, 3):
    for T, name in ((1, "a"), (2, "b"), (3, "c")):
        CASES[f"reenter level {name} from the hook at level {L}"] = reenter(L, name)
for L in (1, 2, 3):
    CASES[f"error at level {L}"] = error_at(L)
for name in "abc":
    CASES[f"close level {name}"] = control("close", name)
    CASES[f"throw into level {name}"] = control("throw", name)
CASES["close the middle while the inner hook runs"] = while_running("close")
CASES["throw into the outer while the inner hook runs"] = while_running("throw")
CASES["send on levels that were never started or only held"] = sends


@pytest.mark.parametrize("case", sorted(CASES))
def test_transcripts_equal_nested_generators(case):
    want = transcript(py_level, CASES[case])
    got = transcript(native_level, CASES[case])
    assert got == want


def level_of(n):
    return native_level(n, iter(()))


DEEP = r"""
import sys, threading
from rusty_pptx import _native
sys.setrecursionlimit(200000)
n = int(sys.argv[1])
node = iter([1])
for level in range(n):
    node = _native._kit_map(node, level, None)
out = []

def work():
    try:
        item = next(node)
        depth = 0
        while isinstance(item, tuple):
            depth += 1
            item = item[1]
        out.append(depth)
    except BaseException as error:
        out.append(type(error).__name__)

threading.stack_size(1 << 20)
thread = threading.Thread(target=work)
thread.start()
thread.join()
print(out[0])
"""


def test_a_chain_of_50000_levels_steps_once_on_a_1_mib_thread():
    done = subprocess.run(
        [sys.executable, "-I", "-c", DEEP, "50000"],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert (done.returncode, done.stdout.strip()) == (0, "50000"), done.stderr[-300:]


def frames():
    count, frame = 0, sys._getframe()
    while frame is not None:
        count, frame = count + 1, frame.f_back
    return count


def first_failure(make, room):
    for n in range(max(room - 30, 1), room + 30):
        node = iter([1])
        for level in range(n):
            node = make(level, node)
        try:
            next(node)
        except RecursionError:
            return n
    return None


@pytest.mark.parametrize("room", [200, 1000])
def test_a_chain_charges_one_frame_per_level(room):
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(frames() + room)
    try:
        want = first_failure(lambda n, inner: py_level(n, inner), room)
        got = first_failure(lambda n, inner: native()._kit_map(inner, n, None), room)
    finally:
        sys.setrecursionlimit(old)
    assert got is not None
    if want is None:
        # 3.13 and 3.14 resume a generator inside the loop that steps it and never count it
        # against the limit: a nested chain of real generators does not raise at all there.
        assert sys.version_info >= (3, 13)
        assert got == room + 1
    else:
        assert abs(got - want) <= 5


def test_a_panicking_body_finishes_the_generator():
    it = native()._kit_panic_iter()
    with pytest.raises(BaseException, match="planted"):
        next(it)
    with pytest.raises(StopIteration):
        next(it)


def test_an_iterator_handed_out_by_a_mixin_function():
    built = native()._KitFreeform.new("s", 1, 2, 3.0, 4.0)
    built._items.extend([10, 20, 30])

    class Reference:
        def __init__(self, items):
            self._items = items

        def __iter__(self):
            for item in self._items:  # noqa: UP028 - a generator body, as the mixin's iterator replaces
                yield item

    ref = Reference([10, 20, 30])
    steps = [
        ("send", 1),
        ("next",),
        ("send", None),
        ("close",),
        ("next",),
    ]

    def play(obj):
        it = iter(obj)
        log = []
        for step in steps:
            try:
                if step[0] == "next":
                    log.append(("value", next(it)))
                elif step[0] == "send":
                    log.append(("value", it.send(step[1])))
                else:
                    log.append(("value", it.close()))
            except BaseException as error:  # noqa: BLE001 - the transcript records every kind
                log.append((type(error).__name__, str(error)))
        throw = iter(obj)
        next(throw)
        try:
            throw.throw(ValueError("t"))
        except ValueError as error:
            log.append(("throw", str(error)))
        log.append(("after throw", list(throw)))
        return log

    assert play(built) == play(ref)
    again = iter(built)
    assert again is iter(again)
    assert list(again) == [10, 20, 30]
    assert list(again) == []
