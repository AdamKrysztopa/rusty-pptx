"""kit::iter: a collection iterator is a Python generator for the rules that matter: nothing runs
before the first `next()`, a reentrant call raises `ValueError("generator already executing")`
and leaves the position alone, an exception finishes the generator, `StopIteration` is forever.

The oracle is the generator function the kit's `_kit_iter` stands in for. Both run the same
script of calls and the transcripts are compared, exception type and message included."""

from __future__ import annotations

import gc
import warnings
import weakref

import pytest

from tests.binding_support import native

SENTINEL = object()


def reference(step, sentinel):
    while True:
        value = step()
        if value is sentinel:
            return
        yield value


def candidate(step, sentinel):
    return native()._kit_iter(step, sentinel)


class Script:
    """The state a body would keep: the items still to give, and what runs in the middle."""

    def __init__(self, items, hooks=None):
        self.items = list(items)
        self.hooks = hooks or {}
        self.calls = 0
        self.it = None

    def __call__(self):
        self.calls += 1
        hook = self.hooks.get(self.calls)
        if hook is not None:
            hook(self)
        if not self.items:
            return SENTINEL
        item = self.items.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def outcome(call):
    try:
        return ("value", call())
    except StopIteration:
        return ("stop",)
    except BaseException as error:  # noqa: BLE001 - the transcript records every kind
        cause = error.__cause__
        return (
            "raised",
            type(error).__name__,
            str(error),
            repr(error.args),
            None if cause is None else (type(cause).__name__, repr(cause.args)),
        )


def transcript(make, script, steps):
    script.it = make(script, SENTINEL)
    log = [("calls after creation", script.calls)]
    for action in steps:
        log.append(
            (action[0], outcome(lambda a=action: act(script.it, a)), script.calls)
        )
    return log


def act(it, action):
    kind = action[0]
    if kind == "next":
        return next(it)
    if kind == "send":
        return it.send(action[1])
    if kind == "close":
        return it.close()
    if kind == "throw":
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            return it.throw(*action[1:])
    raise AssertionError(kind)


CASES = {
    "exhaustion is forever": (
        lambda: Script([1, 2]),
        [("next",)] * 5,
    ),
    "an exception finishes the generator": (
        lambda: Script([1, ValueError("boom"), 3]),
        [("next",)] * 4,
    ),
    "an exception on the first resume": (
        lambda: Script([KeyError("k"), 2]),
        [("next",)] * 3,
    ),
    "a reentrant next raises and leaves the position alone": (
        lambda: Script([1, 2, 3], {2: lambda s: nested(s, lambda it: next(it))}),
        [("next",)] * 5,
    ),
    "a reentrant close raises": (
        lambda: Script([1, 2, 3], {2: lambda s: nested(s, lambda it: it.close())}),
        [("next",)] * 4,
    ),
    "a reentrant send raises": (
        lambda: Script([1, 2], {1: lambda s: nested(s, lambda it: it.send(None))}),
        [("next",)] * 3,
    ),
    "a reentrant throw raises": (
        lambda: Script([1, 2], {1: lambda s: nested(s, lambda it: it.throw(KeyError))}),
        [("next",)] * 3,
    ),
    "close finishes": (
        lambda: Script([1, 2, 3]),
        [("next",), ("close",), ("next",), ("close",), ("next",)],
    ),
    "close before the first next": (
        lambda: Script([1, 2]),
        [("close",), ("next",)],
    ),
    "send None is next": (
        lambda: Script([1, 2]),
        [("send", None), ("send", None), ("send", None)],
    ),
    "send a value to a just-started generator": (
        lambda: Script([1, 2]),
        [("send", 5), ("next",), ("send", 5), ("next",)],
    ),
    "throw before the first next": (
        lambda: Script([1, 2]),
        [("throw", ValueError("x")), ("next",)],
    ),
    "throw an instance mid-way": (
        lambda: Script([1, 2, 3]),
        [("next",), ("throw", KeyError("k")), ("next",)],
    ),
    "throw something that is not an exception": (
        lambda: Script([1, 2]),
        [("next",), ("throw", 3), ("next",)],
    ),
    "throw after exhaustion": (
        lambda: Script([1]),
        [("next",), ("next",), ("throw", RuntimeError("late")), ("next",)],
    ),
    "close then send a value": (
        lambda: Script([1, 2]),
        [("close",), ("send", 1), ("send", None), ("next",)],
    ),
    "throw then send a value": (
        lambda: Script([1, 2]),
        [("throw", KeyError("k")), ("send", 1), ("next",)],
    ),
    "throw an instance with a value": (
        lambda: Script([1, 2]),
        [("throw", ValueError("a"), "b"), ("next",), ("next",)],
    ),
    "throw an instance with a value after the first next": (
        lambda: Script([1, 2]),
        [("next",), ("throw", ValueError("a"), "b"), ("next",)],
    ),
    "throw a class with a tuple value": (
        lambda: Script([1, 2]),
        [("next",), ("throw", ValueError, ("a", "b")), ("next",)],
    ),
    "throw a class with an instance of it": (
        lambda: Script([1, 2]),
        [("next",), ("throw", Exception, KeyError("sub")), ("next",)],
    ),
    "throw a class with an unrelated instance": (
        lambda: Script([1, 2]),
        [("next",), ("throw", KeyError, ValueError("v")), ("next",)],
    ),
    "throw a class with a plain value": (
        lambda: Script([1, 2]),
        [("next",), ("throw", OSError, 5), ("next",)],
    ),
    "throw with a bad traceback leaves the generator usable": (
        lambda: Script([1, 2, 3]),
        [("next",), ("throw", ValueError, None, 123), ("next",), ("next",)],
    ),
    "throw with a bad traceback before the first next": (
        lambda: Script([1, 2]),
        [("throw", ValueError("x"), None, "tb"), ("next",)],
    ),
    "throw with None as the traceback": (
        lambda: Script([1, 2]),
        [("next",), ("throw", ValueError("x"), None, None), ("next",)],
    ),
    "throw a class that is not an exception class": (
        lambda: Script([1, 2]),
        [("next",), ("throw", int), ("next",)],
    ),
    "throw StopIteration mid-way": (
        lambda: Script([1, 2]),
        [("next",), ("throw", StopIteration("x")), ("next",)],
    ),
    "throw StopIteration before the first next": (
        lambda: Script([1, 2]),
        [("throw", StopIteration), ("next",)],
    ),
    "throw StopIteration after exhaustion": (
        lambda: Script([1]),
        [("next",), ("next",), ("throw", StopIteration("late")), ("next",)],
    ),
    "a body that raises StopIteration": (
        lambda: Script([1, StopIteration("inner"), 3]),
        [("next",)] * 4,
    ),
    "a body that raises StopIteration on the first resume": (
        lambda: Script([StopIteration(), 2]),
        [("next",)] * 3,
    ),
    "a body that raises StopIteration under send": (
        lambda: Script([1, StopIteration("inner")]),
        [("send", None), ("send", None), ("send", None)],
    ),
    "a body that raises GeneratorExit": (
        lambda: Script([1, GeneratorExit("g")]),
        [("next",)] * 3,
    ),
}


def nested(script, call):
    script.hooks[script.calls] = None
    try:
        script.inner = outcome(lambda: call(script.it))
    finally:
        script.hooks.pop(script.calls, None)


@pytest.mark.parametrize("case", sorted(CASES))
def test_transcripts_equal_a_python_generator(case):
    make_script, steps = CASES[case]
    ref_script, cand_script = make_script(), make_script()
    ref = transcript(reference, ref_script, steps)
    got = transcript(candidate, cand_script, steps)
    assert got == ref
    assert getattr(cand_script, "inner", None) == getattr(ref_script, "inner", None)


def run(case):
    make_script, steps = CASES[case]
    return transcript(candidate, make_script(), steps), transcript(
        reference, make_script(), steps
    )


def test_stop_iteration_escaping_a_suspended_generator():
    for case in (
        "a body that raises StopIteration",
        "a body that raises StopIteration on the first resume",
        "a body that raises StopIteration under send",
        "throw StopIteration mid-way",
        "throw StopIteration before the first next",
    ):
        got, ref = run(case)
        assert got == ref, case
    got, _ = run("a body that raises StopIteration")
    raised = next(e[1] for e in got[1:] if e[1][0] == "raised")
    assert raised[1:3] == ("RuntimeError", "generator raised StopIteration")
    assert raised[4] == ("StopIteration", "('inner',)")


def test_generator_control_arguments_and_closed_state():
    for case in (
        "close then send a value",
        "throw then send a value",
        "throw an instance with a value",
        "throw an instance with a value after the first next",
        "throw a class with a tuple value",
        "throw a class with an instance of it",
        "throw a class with an unrelated instance",
        "throw a class with a plain value",
        "throw with a bad traceback leaves the generator usable",
        "throw with a bad traceback before the first next",
        "throw with None as the traceback",
        "throw a class that is not an exception class",
    ):
        got, ref = run(case)
        assert got == ref, case


def test_a_thrown_traceback_is_the_one_the_exception_carries():
    try:
        raise KeyError("origin")
    except KeyError as caught:
        tb = caught.__traceback__
    seen = []
    for make in (reference, candidate):
        script = Script([1, 2])
        it = make(script, SENTINEL)
        next(it)
        with pytest.raises(ValueError) as info, warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            it.throw(ValueError, None, tb)
        seen.append(info.value.__traceback__ is not None)
        seen.append(tb in _chain(info.value.__traceback__))
    assert seen[:2] == seen[2:]


def _chain(tb):
    while tb is not None:
        yield tb
        tb = tb.tb_next


def test_the_reentry_cases_really_reenter():
    for kind in ("next", "close", "send", "throw"):
        script = Script([1, 2], {1: lambda s, k=kind: nested(s, REENTER[k])})
        script.it = candidate(script, SENTINEL)
        assert next(script.it) == 1
        assert script.inner[:3] == (
            "raised",
            "ValueError",
            "generator already executing",
        )


REENTER = {
    "next": lambda it: next(it),
    "close": lambda it: it.close(),
    "send": lambda it: it.send(None),
    "throw": lambda it: it.throw(KeyError),
}


def test_nothing_runs_before_the_first_next_and_iter_is_identity():
    script = Script([1])
    it = candidate(script, SENTINEL)
    assert script.calls == 0 and iter(it) is it


def test_the_iterator_is_collected_with_the_cycle_it_holds():
    class Probe:
        pass

    probe = Probe()
    it = candidate(lambda held=probe: held, SENTINEL)
    probe.it = it
    ref = weakref.ref(probe)
    next(it)
    del it, probe
    gc.collect()
    assert ref() is None
