"""First failing depth of three re-entry cycles that run through kit mixin members.

    uv run python bench/k1_depth.py [--lib pptx|rusty_pptx] [--label TEXT]

Run it in the environment of the library it measures (python-pptx's, or a rusty_pptx build). Each cell is
the number of times the user's function ran (or the levels of the nest that survived) before the first
RecursionError at that recursion limit:

* ColorFormat.__init__: a subclass whose __setattr__ builds another instance when _xFill is set;
* FillFormat.solid: a parent whose get_or_change_to_solidFill calls solid() on the same FillFormat;
* add_line_segments: a subclass whose _add_close calls add_line_segments again (T19's method cycle).
"""

from __future__ import annotations

import argparse
import importlib
import sys

LIMITS = (200, 1000, 10000)


def first_failing(survives, limit: int) -> int:
    low, high = 1, limit + 500
    while low < high:
        middle = (low + high) // 2
        incoming = sys.getrecursionlimit()
        sys.setrecursionlimit(limit)
        try:
            ok = survives(middle)
        finally:
            sys.setrecursionlimit(incoming)
        if ok:
            low = middle + 1
        else:
            high = middle
    return low


def color_init(lib: str):
    ColorFormat = importlib.import_module(f"{lib}.dml.color").ColorFormat
    left = [0]

    class Reenter(ColorFormat):
        def __setattr__(self, key, value):
            if key == "_xFill" and left[0] > 0:
                left[0] -= 1
                Reenter(None, None)
            object.__setattr__(self, key, value)

    def survives(levels: int) -> bool:
        left[0] = levels
        try:
            Reenter(None, None)
            return True
        except RecursionError:
            return False

    return survives


def fill_solid(lib: str):
    FillFormat = importlib.import_module(f"{lib}.dml.fill").FillFormat
    left = [0]
    holder: list = []

    class Parent:
        eg_fillProperties = None

        def get_or_change_to_solidFill(self):
            if left[0] > 0:
                left[0] -= 1
                holder[0].solid()

    holder.append(FillFormat(Parent(), None))

    def survives(levels: int) -> bool:
        left[0] = levels
        try:
            holder[0].solid()
            return True
        except RecursionError:
            return False

    return survives


def line_segments(lib: str):
    FreeformBuilder = importlib.import_module(f"{lib}.shapes.freeform").FreeformBuilder
    count = [0]

    class M(FreeformBuilder):
        def _add_close(self):
            count[0] += 1
            return self.add_line_segments([], close=True)

    builder = M(None, 0, 0, 1, 1)

    def ran(limit: int) -> int:
        count[0] = 0
        incoming = sys.getrecursionlimit()
        sys.setrecursionlimit(limit)
        try:
            builder.add_line_segments([], close=True)
        except RecursionError:
            pass
        finally:
            sys.setrecursionlimit(incoming)
        return count[0]

    return ran


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lib", default="rusty_pptx")
    parser.add_argument("--label", default="")
    args = parser.parse_args(argv)
    label = args.label or args.lib
    ran = line_segments(args.lib)
    rows = {
        "ColorFormat.__init__": [
            first_failing(color_init(args.lib), n) for n in LIMITS
        ],
        "FillFormat.solid": [first_failing(fill_solid(args.lib), n) for n in LIMITS],
        "add_line_segments": [ran(n) for n in LIMITS],
    }
    for name, cells in rows.items():
        print(
            f"{label:28s} {name:22s}",
            "  ".join(f"{n}={v}" for n, v in zip(LIMITS, cells)),
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
