"""T13j crash/depth matrix over the candidate (rusty_pptx): one line per case, `case -> returncode stdout`.

Cases: the four chain tests and three DIV-100 residue tests of tests/test_t23_*.py (candidate side
only), then a bisection of the first failing (intermediary, iter_cells) pair count for G, P, I, M at
limits 10000 and 100000. Run from the repository root: `uv run python bench/t13j_matrix.py OUT`.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path.cwd()))

from tests.test_t23_regressions import MIXED, run_chain, run_nested

ROOT = "rusty_pptx"
out = pathlib.Path(sys.argv[1]).open("w", encoding="utf-8")  # noqa: SIM115


def emit(case, *result):
    out.write(f"{case} -> {' '.join(map(str, result))}\n")
    out.flush()


def pairs(middle, count):
    chain = []
    for _ in range(count):
        chain += [[middle, 1], ["T", 1]]
    return chain


for limit in (200, 1000, 10000, 100000):
    for nonempty in (0, 1, 2):
        emit(
            f"stack_safe limit={limit} nonempty={nonempty} depth=10000",
            *run_nested(ROOT, limit, 10000, nonempty),
        )

for limit in (300, 1000):
    for nonempty in (1, 2):
        first = None
        for depth in range(limit - 12, limit + 2):
            if run_nested(ROOT, limit, depth, nonempty)[0] != "yielded":
                first = depth
                break
        emit(f"first_failing_depth limit={limit} nonempty={nonempty}", first)

for middle in "GPIM":
    for limit in (1000, 10000, 100000):
        for depth in (3000, 10000, 50000):
            emit(
                f"intermediaries middle={middle} limit={limit} depth={depth}",
                *run_chain(ROOT, limit, "real", pairs(middle, depth)),
            )

for name in sorted(MIXED):
    for scale in (1, 3):
        src, ops, limit = MIXED[name]
        ops = [[op, count * scale if count > 1 else count] for op, count in ops]
        for extra in range(-3, 4):
            shifted = [list(o) for o in ops]
            shifted[-1][1] += extra
            emit(
                f"mixed {name} scale={scale} extra={extra}",
                *run_chain(ROOT, limit * scale, src, shifted),
            )

for middle, depth in (("G", 3000), ("I", 4000), ("M", 4000), ("I", 3000), ("M", 3000)):
    emit(
        f"residue1 middle={middle} depth={depth} limit=10000",
        *run_chain(ROOT, 10000, "real", pairs(middle, depth)),
    )
first = None
for depth in range(180, 206):
    code, res = run_chain(ROOT, 200, "empty", [["P", 5], ["T", depth]])
    if res and res[0] != "StopIteration":
        first = depth
        break
emit("residue2 first failing depth (5 P, limit 200)", first)
emit(
    "residue3 raising source",
    *run_chain(
        ROOT, 200, "broken", [["M", 50], ["P", 1], ["M", 50], ["I", 1], ["T", 202]]
    ),
)


def fails(middle, limit, count):
    code, res = run_chain(ROOT, limit, "real", pairs(middle, count))
    return code != 0 or not res or res[0] != "yielded"


for limit in (10000, 100000):
    for middle in "GPIM":
        lo, hi = 1, 40000
        if not fails(middle, limit, hi):
            emit(f"bisect middle={middle} limit={limit}", f"no failure up to {hi}")
            continue
        while lo < hi:
            mid = (lo + hi) // 2
            if fails(middle, limit, mid):
                hi = mid
            else:
                lo = mid + 1
        emit(f"bisect middle={middle} limit={limit}", f"first failing pairs {lo}")
