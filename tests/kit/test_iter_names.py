"""kit::iter: a generator class can carry `__name__` and `__qualname__`, readable and assignable as a
generator's are. The oracle is a real generator."""

from __future__ import annotations

import gc
import weakref

import pytest

from tests.binding_support import native

SENTINEL = object()


def step_of(items):
    it = iter(items)
    return lambda: next(it, SENTINEL)


def reference():
    def __iter__():
        yield 1

    return __iter__()


def named():
    return native()._kit_named_iter(step_of([1]), SENTINEL, "__iter__", "__iter__")


def outcome(call):
    try:
        return ("value", call())
    except BaseException as error:  # noqa: BLE001 - the transcript records every kind
        return (type(error).__name__, str(error))


class Text(str):
    pass


def test_a_named_generator_reports_and_takes_names():
    got = native()._kit_named_iter(
        step_of([1]), SENTINEL, "__iter__", "Slides.__iter__"
    )
    assert (got.__name__, got.__qualname__) == ("__iter__", "Slides.__iter__")
    ref = reference()
    for attribute, value in (
        ("__name__", "zz"),
        ("__qualname__", "a.b"),
        ("__name__", Text("sub")),
    ):
        setattr(got, attribute, value)
        setattr(ref, attribute, value)
        assert getattr(got, attribute) == getattr(ref, attribute) == value
        assert type(getattr(got, attribute)) is type(getattr(ref, attribute))


@pytest.mark.parametrize("attribute", ["__name__", "__qualname__"])
@pytest.mark.parametrize("bad", [3, None, b"x", ("a",)])
def test_a_name_that_is_not_a_string_is_the_generators_type_error(attribute, bad):
    got, ref = named(), reference()
    assert outcome(lambda: setattr(got, attribute, bad)) == outcome(
        lambda: setattr(ref, attribute, bad)
    )
    assert outcome(lambda: getattr(got, attribute)) == ("value", "__iter__")


@pytest.mark.parametrize("attribute", ["__name__", "__qualname__"])
def test_a_generators_name_cannot_be_deleted(attribute):
    got, ref = named(), reference()
    assert outcome(lambda: delattr(got, attribute)) == outcome(
        lambda: delattr(ref, attribute)
    )
    assert getattr(got, attribute) == "__iter__"


def test_an_unnamed_generator_has_no_name():
    got = native()._kit_iter(step_of([1]), SENTINEL)
    for attribute in ("__name__", "__qualname__"):
        kind, message = outcome(lambda a=attribute: getattr(got, a))
        assert kind == "AttributeError"
        assert attribute in message and "_KitGenerator" in message
        assert not hasattr(got, attribute)
    got.__name__ = "late"
    assert got.__name__ == "late"


def test_a_name_that_holds_its_generator_is_collected():
    gc.collect()
    got = named()

    class Holder(str):
        pass

    holder = Holder("loop")
    holder.back = got
    got.__name__ = holder
    ref = weakref.ref(got)
    del got, holder
    gc.collect()
    assert ref() is None
