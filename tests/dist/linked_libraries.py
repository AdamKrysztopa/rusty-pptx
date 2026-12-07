"""Fail when a wheel's extension loads anything but the operating system's own libraries.

    python tests/dist/linked_libraries.py WHEEL [WHEEL ...]

A macOS wheel needs `otool` (macOS), a Linux wheel `readelf` (any host), a Windows wheel the
pefile package.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from dist import artifacts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("wheels", nargs="+", type=pathlib.Path)
    args = ap.parse_args(argv)
    failed = False
    for wheel in args.wheels:
        with tempfile.TemporaryDirectory() as work:
            libraries = artifacts.wheel_libraries(wheel, pathlib.Path(work))
        problems = artifacts.library_problems(
            libraries, artifacts.system_of(wheel), artifacts.wheel_bundled(wheel)
        )
        failed |= bool(problems)
        verdict = "; ".join(problems) or "system libraries only"
        print(f"{wheel.name}: {verdict} ({', '.join(libraries)})")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
