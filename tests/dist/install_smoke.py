"""Install a wheel by path into an empty environment and run smoke.py outside the checkout.

    python tests/dist/install_smoke.py WHEEL [--sha256 HEX] [--expect-python 3.N]
                                        [--chart-workbook SOURCE_HASH]
                                        [--hooks NAME ...]

Prints the wheel's sha256 and the interpreter, so every cell of a matrix shows which file it ran;
`--sha256` fails the run when it is another file, `--expect-python` when it is another minor.
Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import platform
import shutil
import subprocess
import sys
import tempfile
import venv

HERE = pathlib.Path(__file__).resolve().parent
FONT = HERE.parent / "corpus" / "fonts" / "Carlito-Regular.ttf"


def run(argv: list[str], cwd: str) -> int:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    return subprocess.run(argv, cwd=cwd, env=env, check=False).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("wheel", type=pathlib.Path)
    ap.add_argument("--sha256")
    ap.add_argument("--expect-python")
    ap.add_argument(
        "--chart-workbook", metavar="SOURCE_HASH", help="run the chart workbook probe"
    )
    ap.add_argument("--hooks", nargs="*", default=[])
    args = ap.parse_args(argv)
    wheel = args.wheel.resolve()
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    print(
        f"wheel {wheel.name} sha256 {digest}\n"
        f"CPython {platform.python_version()} {sys.platform} {platform.machine()}",
        flush=True,
    )
    minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    if args.expect_python and args.expect_python != minor:
        print(f"expected CPython {args.expect_python}, ran {minor}", file=sys.stderr)
        return 1
    if args.sha256 and args.sha256 != digest:
        print(f"expected sha256 {args.sha256}", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="rusty-pptx-smoke-") as work:
        env = pathlib.Path(work, "env")
        # EnvBuilder copies the interpreter by default, and a copied python-build-standalone
        # 3.9 aborts on macOS: link it, as `python -m venv` does.
        venv.EnvBuilder(with_pip=True, symlinks=os.name != "nt").create(env)
        python = str(env / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        install = [python, "-I", "-m", "pip", "install", "--quiet", "--no-deps"]
        install += ["--no-index", "--no-cache-dir", "--disable-pip-version-check"]
        code = run([*install, str(wheel)], work)
        if code:
            return code
        shutil.copy(HERE / "smoke.py", work)
        if args.chart_workbook is not None:
            return run(
                [
                    python,
                    "-I",
                    "smoke.py",
                    "--chart-workbook",
                    args.chart_workbook,
                    str(wheel),
                    *args.hooks,
                ],
                work,
            )
        shutil.copy(FONT, work)
        return run([python, "-I", "smoke.py", FONT.name, *args.hooks], work)


if __name__ == "__main__":
    sys.exit(main())
