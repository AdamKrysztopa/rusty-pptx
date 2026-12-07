"""Applying the FAST docstrings again, as a reload does, holds no more memory than once."""

from __future__ import annotations

import os
import subprocess
import sys

from tests.fast import support

RELOADS = 2000
# Without reuse each round keeps about 15 KB, 30 MB over `RELOADS`.
GROWTH_LIMIT = 8 * 2**20

CHILD = """
import gc, importlib, inspect, os, sys
from rusty_pptx import _native, fast
import rusty_pptx.fast.msgspec, rusty_pptx.fast.pydantic
from tests.oracle import memory_cap


def held():
    if sys.platform in ("darwin", "linux"):
        return memory_cap.footprint(os.getpid())
    from tests.test_font_rss import windows_peak_working_set

    return windows_peak_working_set(-1)


def named():
    rows = (fast.parse, fast.Deck.slides, fast.Deck.to_json,
            rusty_pptx.fast.pydantic.from_native, rusty_pptx.fast.msgspec.from_native)
    return [row.__doc__ for row in rows] + [str(inspect.signature(fast.parse))]


def rounds(count):
    for at in range(count):
        importlib.reload(fast)
        for kind in ("pydantic", "msgspec"):
            _native._apply_docstrings("rusty_pptx.fast." + kind)
        if at % 100 == 0 and held() > memory_cap.CEILING:
            sys.exit("over the 2 GB ceiling")
    gc.collect()


first = named()
assert all(first), first
rounds(300)
before = held()
assert before > 0
rounds(int(sys.argv[1]))
grown = held() - before
assert named() == first
assert fast.parse(sys.argv[2]).slides
print(grown)
"""


def test_reloading_fast_does_not_grow_the_process():
    done = subprocess.run(
        [sys.executable, "-c", CHILD, str(RELOADS), str(support.DECK300)],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
        env={**os.environ, "PYTHONPATH": str(support.REPO)},
    )
    assert done.returncode == 0, done.stderr[-800:]
    grown = int(done.stdout)
    assert grown < GROWTH_LIMIT, f"{grown / 2**20:.1f} MB over {RELOADS} reloads"
