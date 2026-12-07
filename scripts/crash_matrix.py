#!/usr/bin/env python3
"""The E0 crash matrix: every target's cells on python-pptx and rusty_pptx, one child per side.

    uv run python scripts/crash_matrix.py --targets table-iterators,chart-categories
    uv run python scripts/crash_matrix.py --all --python 3.9 --python 3.15

Without `--python` the running checkout's `.venv-oracle` and `.venv-candidate` are used. With
it, one oracle and one candidate venv per interpreter are made under target/crash-matrix/<version>/
(the newest abi3 wheel in dist/, refused when its source hash is not this checkout's). Exit 0: every
cell agrees or is red only as contracts/crash-expected-red.toml says (owned, strict both ways); 1: a
crash, memory, hang, family or depth difference with no registered divergence and no owner, or an owned
cell that no longer fails that way; 2: the run itself is invalid (unknown or empty target, no wheel,
stale wheel). A child is killed at --timeout seconds or when its resident size passes
$CRASH_RSS_MB (default 4096) and the cell is a "memory" verdict.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from tests.crash import expected, runner
from tests.crash.targets import TARGETS, UNTARGETED, has_guarded_entries
from tests.oracle import harness

WORK = REPO / "target" / "crash-matrix"
DIST = REPO / "dist"
ORACLE_DEPS = ["python-pptx==1.0.2"]


SRC = "crates/rusty-pptx-py/src/"
FEAT = "feat/rusty-pptx-implementation"


class RunInvalid(Exception):
    pass


def _git(root: pathlib.Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    if done.returncode:
        raise RunInvalid(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def nearest_base(root: pathlib.Path) -> str:
    """Choose the base with the fewest first-parent commits to HEAD, feat on a tie.

    Commits brought in by later merges do not measure distance along the task branch.
    """
    names = [
        FEAT,
        *sorted(
            _git(
                root,
                "for-each-ref",
                "--format=%(refname:short)",
                "refs/heads/integrate/",
            ).split()
        ),
    ]
    best: tuple | None = None
    for name in names:
        done = subprocess.run(
            ["git", "-C", str(root), "merge-base", "HEAD", name],
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode:
            continue
        behind = int(
            _git(
                root,
                "rev-list",
                "--first-parent",
                "--count",
                f"{done.stdout.strip()}..HEAD",
            )
        )
        if best is None or behind < best[0]:
            best = (behind, name)
    if best is None:
        raise RunInvalid(f"no integration branch to diff against: {', '.join(names)}")
    return best[1]


def changed_files(root: pathlib.Path, base: str) -> list:
    """Files this branch changed since it left `base`, committed or not."""
    fork = _git(root, "merge-base", "HEAD", base).strip()
    tracked = _git(root, "diff", "--name-only", fork).split()
    untracked = _git(root, "ls-files", "--others", "--exclude-standard").split()
    return sorted(set(tracked) | set(untracked))


def resolve(declared: list, n_a: str | None, changed: list, root: pathlib.Path) -> list:
    """The targets to run: the declared ones, which must include every target with a guard site in
    a file `changed` names. A native change that selects none and declares no n/a is invalid."""
    unknown = [t for t in declared if t not in TARGETS]
    if unknown:
        raise RunInvalid(
            f"unknown targets {unknown}; known: {', '.join(sorted(TARGETS))}"
        )
    registered = {site for target in TARGETS.values() for site in target.sites}
    unmapped = [
        path[len(SRC) :]
        for path in changed
        if path.startswith(SRC)
        and path[len(SRC) :] not in registered
        and path[len(SRC) :] not in UNTARGETED
        and has_guarded_entries(root / path)
    ]
    if unmapped:
        raise RunInvalid(f"E0: unmapped guard sites: {', '.join(unmapped)}")
    derived = sorted(
        t.id for t in TARGETS.values() if any(SRC + site in changed for site in t.sites)
    )
    if n_a is not None and derived:
        raise RunInvalid(
            f"E0: crash is declared n/a ({n_a}) but this branch changed files with guard sites "
            f"of {', '.join(derived)}"
        )
    missing = [t for t in derived if t not in declared]
    if missing:
        raise RunInvalid(
            f"E0: this branch changed files with guard sites of {', '.join(missing)}; "
            "the task's crash key does not name them"
        )
    chosen = sorted(declared)
    native = [f for f in changed if f.startswith(SRC)]
    if native and not chosen and n_a is None:
        raise RunInvalid(
            f"E0: native binding changed ({', '.join(native[:3])}), no crash target selected "
            "and no n/a declared"
        )
    return chosen


def venv_python(venv: pathlib.Path) -> pathlib.Path:
    return venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def uv(*args: str) -> None:
    subprocess.run(["uv", *args], check=True, cwd=REPO)


def wheel() -> pathlib.Path:
    wheels = sorted(DIST.glob("rusty_pptx-*.whl"), key=lambda p: p.stat().st_mtime)
    if not wheels:
        raise RunInvalid(f"no rusty_pptx wheel in {DIST}; build it first")
    return wheels[-1]


def check_fresh(python: pathlib.Path) -> None:
    probe = "import rusty_pptx._native as n; print(n.__source_hash__)"
    got = subprocess.run(
        [str(python), "-I", "-c", probe], capture_output=True, text=True, check=False
    )
    if got.stdout.strip() != harness.source_hash():
        raise RunInvalid(
            f"{python}: wheel source hash {got.stdout.strip() or got.stderr.strip()[-120:]!r} "
            "is not this checkout's; rebuild with scripts/oracle_envs.py candidate --build"
        )


def sides_for(version: str | None) -> tuple:
    if version is None:
        oracle = harness.default_python("oracle")
        candidate = harness.default_python("candidate")
        for python in (oracle, candidate):
            if not pathlib.Path(python).exists():
                raise RunInvalid(
                    f"{python} is missing; run scripts/oracle_envs.py --build"
                )
    else:
        root = WORK / version
        oracle, candidate = (
            str(venv_python(root / n)) for n in ("oracle", "candidate")
        )
        if not pathlib.Path(oracle).exists():
            uv("venv", "-q", "--python", version, str(root / "oracle"))
            uv("pip", "install", "-q", "--no-cache", "--python", oracle, *ORACLE_DEPS)
        uv("venv", "-q", "--clear", "--python", version, str(root / "candidate"))
        uv(
            "pip",
            "install",
            "-q",
            "--no-cache",
            "--python",
            candidate,
            "--no-deps",
            str(wheel()),
        )
    check_fresh(pathlib.Path(candidate))
    return runner.Side("oracle", oracle, "pptx"), runner.Side(
        "candidate", candidate, "rusty_pptx"
    )


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--targets", help="comma-separated target ids")
    ap.add_argument("--all", action="store_true", help="every registered target")
    ap.add_argument(
        "--n-a", dest="n_a", help="the task declares no crash target, with a reason"
    )
    ap.add_argument(
        "--derive-from-diff",
        action="store_true",
        help="require the targets whose guard sites are in files changed since the nearest integration branch",
    )
    ap.add_argument(
        "--base",
        help=f"the branch the diff starts at (default: the nearest of {FEAT} and integrate/*)",
    )
    ap.add_argument(
        "--root", default=str(REPO), help="git checkout the diff is taken in"
    )
    ap.add_argument(
        "--python", action="append", help="interpreter request (repeatable)"
    )
    ap.add_argument(
        "--resolve-only",
        action="store_true",
        help="print the targets the declaration and the diff select and stop: no interpreter, venv or cell",
    )
    ap.add_argument("--jobs", type=int, default=int(os.environ.get("CRASH_JOBS", "4")))
    ap.add_argument("--timeout", type=float, default=60.0)
    args = ap.parse_args(argv)
    names = (
        sorted(TARGETS)
        if args.all
        else [t for t in (args.targets or "").split(",") if t]
    )
    try:
        if args.derive_from_diff or args.n_a is not None:
            changed = []
            root = pathlib.Path(args.root)
            if args.derive_from_diff:
                base = args.base or nearest_base(root)
                print(f"crash-matrix base: {base}")
                changed = changed_files(root, base)
            names = resolve(names, args.n_a, changed, root)
            if not names:
                print(
                    f"crash-matrix n/a: {args.n_a}"
                    if args.n_a is not None
                    else "crash-matrix: no native binding file changed, nothing to run"
                )
                return 0
        unknown = [n for n in names if n not in TARGETS]
        if unknown or not names:
            raise RunInvalid(
                f"unknown or no targets {unknown or names}; known: {', '.join(sorted(TARGETS))}"
            )
        if args.resolve_only:
            print(f"crash-matrix targets: {','.join(names)}")
            return 0
        total = red = owned = 0
        entries = expected.load()
        stale: list = []
        interpreters = args.python or [None]
        for version in interpreters:
            oracle, candidate = sides_for(version)
            for name in names:
                report = runner.run_target(
                    TARGETS[name],
                    oracle,
                    candidate,
                    jobs=args.jobs,
                    timeout=args.timeout,
                    python=version or "checkout",
                )
                stale += expected.apply(report, version or "checkout", entries)
                total += len(report.verdicts)
                red += len(report.red)
                owned += sum(1 for v in report.verdicts if v.owned)
                print(
                    f"{name} [{version or 'checkout'}]: {len(report.verdicts)} cells, "
                    f"{len(report.red)} red, {sum(1 for v in report.verdicts if v.owned)} owned, python-pptx reached the call in {report.drove}"
                    + (f", first failing depth {report.depth}" if report.depth else "")
                )
                for v in report.verdicts:
                    if v.verdict.startswith("oracle-"):
                        print(
                            f"  ORACLE {v.verdict}: {name} [{version or 'checkout'}] {v.cell}\n"
                            f"    python-pptx {v.oracle}\n    rusty_pptx  {v.candidate}"
                        )
                for v in report.red:
                    print(
                        f"  RED {v.verdict}: {v.cell}\n    python-pptx {v.oracle}\n    rusty_pptx  {v.candidate}"
                    )
    except (RunInvalid, ValueError) as exc:
        print(f"crash-matrix invalid: {exc}", file=sys.stderr)
        return 2
    for problem in stale:
        print(f"  EXPECTED-RED CHANGED: {problem}")
    print(
        f"crash-matrix {','.join(names)} cells={total} red={red} owned={owned} stale={len(stale)}"
    )
    return 1 if red or stale else 0


if __name__ == "__main__":
    sys.exit(main())
