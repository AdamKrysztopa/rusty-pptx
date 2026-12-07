"""A rule with a typo outside `ctx.call`: it must abort the run, not become an equal outcome."""

from __future__ import annotations

from tests.stateful.ops import Rules

RULES = Rules("broken")


@RULES.op()
def typo(ctx):
    ctx.no_such_member  # noqa: B018


def ops() -> dict:
    return {(RULES.area, name): op for name, op in RULES.ops.items()}


def setup(ctx, deck: str) -> None:
    ctx.prs = ctx.get("open", ctx.m.root.Counter)


def checkpoint(ctx, step: int) -> None:
    pass
