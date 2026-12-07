# ruff: noqa: B023 - ctx.call runs each lambda before the loop advances
"""The worker side: run one program against one library and record every outcome.

A program is `{"deck": <name>, "steps": [[area, operation, {argument: value}], ...]}`. Both
interpreters get the same program, so their call traces are equal by construction.
Standard library only.
"""

from __future__ import annotations

import importlib
import traceback

from tests.oracle.outcome import HarnessFault
from tests.stateful.ops import Ctx, Skip

REF = "tests.stateful.replay:replay"
PPTX = "tests.stateful.pptx_suite"


def replay(m, out: str, program: dict, suite: str = PPTX):
    library = importlib.import_module(suite)
    ops = library.ops()
    ctx = Ctx(m, out)
    _guard(m, "setup", lambda: library.setup(ctx, program["deck"]))
    if ctx.prs is None:
        return "setup failed"
    library.checkpoint(ctx, 0)
    for index, (area, name, args) in enumerate(program["steps"], 1):
        op = ops[(area, name)]
        ctx.step = f"{index}:{area}.{name}"
        ctx.completed = True
        done = _guard(m, ctx.step, lambda: op.fn(ctx, **args))
        m.record(
            f"{ctx.step}:end",
            "skipped" if not done else "ok" if ctx.completed else "raised",
        )
        library.checkpoint(ctx, index)
    return len(program["steps"])


def _guard(m, label: str, body) -> bool:
    """False when the operation skipped. Anything else it raises is the harness's own bug."""
    try:
        body()
    except Skip:
        return False
    except Exception as exc:
        raise HarnessFault(
            f"{m.name}: {label} raised outside a recorded call:\n{traceback.format_exc()}"
        ) from exc
    return True
