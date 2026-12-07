"""A suite over the harness's synthetic libraries, which differ in `Counter.bump` of a negative
step: the planted difference the state machine has to find and shrink."""

from __future__ import annotations

from tests.stateful.ops import Rules, counts

RULES = Rules("fake")


@RULES.op(by=counts(-3, 3))
def bump(ctx, by):
    ctx.call("bump", lambda: ctx.prs.bump(by))
    ctx.call("value", lambda: ctx.prs.value)


@RULES.op()
def read(ctx):
    ctx.call("read", lambda: 1)


@RULES.op(by=counts(0, 3))
def bump_forward(ctx, by):
    ctx.call("bump", lambda: ctx.prs.bump(by))


def ops() -> dict:
    return {(RULES.area, name): op for name, op in RULES.ops.items()}


def setup(ctx, deck: str) -> None:
    ctx.prs = ctx.get("open", ctx.m.root.Counter)


def checkpoint(ctx, step: int) -> None:
    pass
