#!/usr/bin/env python3
"""Run upstream's unit tests by node id, against python-pptx or against rusty_pptx.

`--target rusty_pptx` aliases `pptx` to `rusty_pptx` with features-overlay/overlay.py, the same
import rewrite the behave runner uses, and reads the candidate wheel from .venv-candidate.
Collection options come from contracts/upstream-tests.json so ids resolve exactly as they did
when the ledger was generated.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
OVERLAY = REPO / "features-overlay"
DROPPED = ("--collect-only", "-q")
ORACLE_VERSION = "1.0.2"


def pytest_options() -> list[str]:
    meta = json.loads((REPO / "contracts" / "upstream-tests.json").read_text("utf-8"))[
        "meta"
    ]
    return [
        a
        for a in meta["pytest_args"]
        if a not in DROPPED and not a.startswith("tests/")
    ]


def candidate_site_packages(venv: pathlib.Path | None = None) -> pathlib.Path:
    venv = venv or REPO / ".venv-candidate"
    found = {p.resolve() for p in venv.glob("**/site-packages")}
    if not found:
        raise SystemExit(
            f"{venv} has no site-packages; run "
            "`uv run python scripts/oracle_envs.py candidate --build`"
        )
    if len(found) > 1:
        raise SystemExit(f"{venv} has several site-packages: {sorted(map(str, found))}")
    return found.pop()


def oracle_origin() -> pathlib.Path:
    """Resolve the installed oracle's module file before any tests run."""
    try:
        dist = importlib.metadata.distribution("python-pptx")
    except importlib.metadata.PackageNotFoundError:
        raise SystemExit(
            f"expected python-pptx {ORACLE_VERSION} to be installed"
        ) from None
    if dist.version != ORACLE_VERSION:
        raise SystemExit(f"expected python-pptx {ORACLE_VERSION}, found {dist.version}")
    path = pathlib.Path(dist.locate_file("pptx/__init__.py")).resolve()
    if not path.is_file():
        raise SystemExit(f"installed python-pptx module is missing: {path}")
    return path


def verify_alias(target: str, location: pathlib.Path | None) -> None:
    """Check the target name and the installed module's origin."""
    module = sys.modules.get("pptx")
    if module is None:
        raise SystemExit("pptx was never imported: the selection exercised nothing")
    if module.__name__ != target:
        raise SystemExit(f"pptx resolved to {module.__name__!r}, not {target}")
    origin = pathlib.Path(getattr(module, "__file__", None) or "").resolve()
    if target == "pptx":
        if origin != location:
            raise SystemExit(f"pptx was loaded from {origin}, not from {location}")
        version = getattr(module, "__version__", None)
        if version != ORACLE_VERSION:
            raise SystemExit(
                f"expected python-pptx {ORACLE_VERSION}, found {version!r}"
            )
    elif location is None or not origin.is_relative_to(location.resolve()):
        raise SystemExit(f"rusty_pptx was loaded from {origin}, not from {location}")


class AliasGuard:
    """Re-checks the alias once collection has imported the test modules."""

    def __init__(self, target: str, location: pathlib.Path):
        self.target, self.location = target, location

    def pytest_collection_finish(self, session):
        verify_alias(self.target, self.location)


class Passed:
    """The node ids whose call passed, outside any xfail, in this run."""

    def __init__(self):
        self.nodes: set[str] = set()
        self.root = pathlib.Path.cwd()

    def pytest_configure(self, config):
        self.root = config.rootpath

    def pytest_runtest_logreport(self, report):
        if report.when == "call" and report.passed and not hasattr(report, "wasxfail"):
            self.nodes.add(report.nodeid)

    def missing(self, ids: list[str]) -> list[str]:
        def key(node: str, base: pathlib.Path) -> tuple[pathlib.Path, str]:
            path, _, rest = node.partition("::")
            return (base / path).resolve(), rest

        passed = {key(node, self.root) for node in self.nodes}
        return [i for i in ids if key(i, pathlib.Path.cwd()) not in passed]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--target", choices=("pptx", "rusty_pptx"), required=True)
    ap.add_argument("--ids-file", type=pathlib.Path, required=True)
    ap.add_argument(
        "--candidate-site",
        type=pathlib.Path,
        help="site-packages holding the candidate wheel (default: the one in .venv-candidate)",
    )
    args = ap.parse_args(argv)
    ids = [
        line.strip()
        for line in args.ids_file.read_text("utf-8").splitlines()
        if line.strip()
    ]
    if not ids:
        print("no test ids given: an empty selection proves nothing", file=sys.stderr)
        return 2

    if args.target == "rusty_pptx":
        location = args.candidate_site or candidate_site_packages()
        loaded = sorted(m for m in sys.modules if m == "pptx" or m.startswith("pptx."))
        if loaded:
            raise SystemExit(
                f"pptx was imported before the alias was installed: {loaded[:3]}"
            )
        sys.path.insert(0, str(location))
    else:
        location = oracle_origin()
    sys.path.insert(0, str(OVERLAY))
    import overlay

    overlay.install(args.target)

    import pytest

    passed = Passed()
    code = int(
        pytest.main(
            pytest_options() + ids, plugins=[AliasGuard(args.target, location), passed]
        )
    )
    if code != 0:
        return code
    verify_alias(args.target, location)
    # Exit 0 also covers a test that was deselected, skipped or expected to fail.
    missing = passed.missing(ids)
    for ident in missing:
        print(f"requested test did not pass: {ident}", file=sys.stderr)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
