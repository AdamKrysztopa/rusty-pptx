"""What a rule module is made of: operations, argument domains and the replay context.

Standard library only: the oracle and candidate interpreters import this. A rule module
(`rules_<area>.py`) exports `RULES = Rules("<area>")`; a new module needs no edit elsewhere.
"""

from __future__ import annotations

from dataclasses import dataclass

# A domain is a tagged tuple; `machine.strategy` turns it into a Hypothesis strategy and
# `machine.fixed` into the values the deterministic sweep uses (the first is the ordinary one).
INDEX = ("int", 0, 7)
FLAG = ("choice", [True, False])
TRIBOOL = ("choice", [True, False, None, 0, "x"])
TEXT = ("text",)
# Text assigned through a text setter or into chart data, where a lone surrogate takes a
# registered path of its own: DIV-097 (state after the raise) and DIV-086 (error position).
BODY = ("body",)
EMU = ("emu",)
VALUE = ("value",)
FLOAT = ("float",)


def choice(*values):
    return ("choice", list(values))


def counts(low: int, high: int):
    """A number the library materialises (rows, vertices, depth): never hostile."""
    return ("int", low, high)


@dataclass(frozen=True)
class Op:
    area: str
    name: str
    fn: object
    domains: dict
    reads: str | None


class Rules:
    def __init__(self, area: str):
        self.area = area
        self.ops: dict[str, Op] = {}

    def op(self, reads: str | None = None, **domains):
        """Register `fn(ctx, **args)`. `reads` marks an operation that only calls getters:
        "pure" when python-pptx leaves the rich deck as it was, "mutates" when it does not
        (measured by `test_rules.py`; a deck fresh from a file also changes on first access).
        """

        def register(fn):
            if fn.__name__ in self.ops:
                raise ValueError(f"{self.area}.{fn.__name__} is registered twice")
            if reads not in (None, "pure", "mutates"):
                raise ValueError(f"reads is None, 'pure' or 'mutates': {reads!r}")
            self.ops[fn.__name__] = Op(self.area, fn.__name__, fn, domains, reads)
            return fn

        return register


class Skip(Exception):
    """The operation has no target in this deck, or a library call it depends on raised."""


def recorded(value):
    """What of a returned value is compared. python-pptx hands out lxml's element classes and
    `str` subclasses, generators and bound methods where the candidate has its own types (one
    element class, DIV-073; plain strings, DIV-070), so those are recorded by kind, tag and
    text."""
    cls = type(value)
    if hasattr(cls, "xpath") and hasattr(cls, "getparent"):
        tag = value.tag
        return f"<element {tag}>" if isinstance(tag, str) else "<node>"
    if issubclass(cls, str) and cls.__module__.startswith(
        ("pptx.oxml", "rusty_pptx.oxml", "lxml")
    ):
        return str.__str__(value)
    if hasattr(cls, "__next__"):
        return "<iterator>"
    if cls.__name__ in ("method", "builtin_function_or_method"):
        return "<method>"
    if cls in (list, tuple):
        return cls(recorded(item) for item in value)
    return value


class Ctx:
    """What an operation sees. Every library call goes through `call` or `get`, which record
    its outcome; an exception raised anywhere else is a harness defect."""

    def __init__(self, m, out: str):
        self.m = m
        self.out = out
        self.step = "setup"
        self.prs = None
        self.stash: list = []
        self.state: dict = {}
        self.completed: bool = True

    def call(self, label: str, fn):
        """(returned normally, value)."""
        box = []

        def run():
            box.append(fn())
            return recorded(box[0])

        self.m.attempt(f"{self.step}:{label}", run)
        if "raised" in self.m.results[-1]:
            self.completed = False
            return False, None
        return True, box[0]

    def get(self, label: str, fn):
        ok, value = self.call(label, fn)
        if not ok:
            raise Skip
        return value

    def pick(self, label: str, items, index: int):
        found = self.get(label, items)
        if not found:
            raise Skip
        return found[index % len(found)]

    def imp(self, sub: str):
        return self.m.imp(sub)
