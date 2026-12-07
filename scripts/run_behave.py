#!/usr/bin/env python3
"""Run the upstream behave acceptance suite against python-pptx or rusty_pptx.

Every run happens in a scratch directory that mirrors the upstream layout, so behave's
`features/_scratch` output never lands in the repository. `--cases` stages only the step
modules whose definitions the selected cases use, plus their import closure, because the
candidate cannot import most step modules until their owner task lands.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

REPO = pathlib.Path(__file__).resolve().parent.parent
FEATURES = REPO / "features"
STEPS = FEATURES / "steps"
OVERLAY_DIR = REPO / "features-overlay"
CONTRACTS = REPO / "contracts"
LEDGER = CONTRACTS / "behave.json"
BASELINE = CONTRACTS / "behave-baseline.json"
RATCHET = CONTRACTS / "behave-passing.txt"
NO_CORE_PROPS = "tests/test_files/no-core-props.pptx"
CASE_ID = re.compile(r"^features/([a-z0-9-]+\.feature):(\d+)(?::(\d+))?$")
DECORATORS = {"given", "when", "then", "step"}
TARGETS = ("pptx", "rusty_pptx")


class RunError(Exception):
    pass


def load_overlay():
    spec = importlib.util.spec_from_file_location("overlay", OVERLAY_DIR / "overlay.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_ledger() -> dict[str, dict]:
    doc = json.loads(LEDGER.read_text("utf-8"))
    return {case["id"]: case for case in doc["cases"]}


def expand_case_args(args: list[str]) -> list[str]:
    ids = []
    for arg in args:
        if arg.startswith("@"):
            lines = pathlib.Path(arg[1:]).read_text("utf-8").splitlines()
            ids += [line.strip() for line in lines if line.strip()]
        else:
            ids += [part for part in arg.split(",") if part]
    return ids


def validate_ids(ids: list[str], ledger: dict[str, dict]) -> None:
    unknown = [i for i in ids if i not in ledger]
    if unknown:
        raise RunError("not in contracts/behave.json: " + ", ".join(unknown[:5]))


def location(case_id: str) -> str:
    match = CASE_ID.match(case_id)
    if not match:
        raise RunError(f"bad case id {case_id!r}")
    name, line, row = match.groups()
    return f"features/{name}:{row or line}"


def step_types(steps: list[str]) -> list[tuple[str, str]]:
    """Resolve each ledger step to (given|when|then, text); And/But inherit the previous type."""
    out = []
    current = "given"
    for step in steps:
        keyword, text = step.split(" ", 1)
        if keyword in ("Given", "When", "Then"):
            current = keyword.lower()
        out.append((current, text))
    return out


def definitions(steps_dir: pathlib.Path) -> dict[str, list[tuple[str, str]]]:
    """Map each step module to its (decorator, pattern) pairs, read statically."""
    found = {}
    for path in sorted(steps_dir.glob("*.py")):
        pairs = []
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if not isinstance(node, ast.FunctionDef):
                continue
            for deco in node.decorator_list:
                if not (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Name)):
                    raise RunError(f"{path.name}:{node.lineno}: unreadable decorator")
                if deco.func.id not in DECORATORS:
                    continue
                arg = deco.args[0] if deco.args else None
                if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                    raise RunError(
                        f"{path.name}:{node.lineno}: non-literal step pattern"
                    )
                pairs.append((deco.func.id, arg.value))
        found[path.stem] = pairs
    return found


def local_imports(path: pathlib.Path, stems: set[str]) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names & stems


def modules_for(cases: list[dict], steps_dir: pathlib.Path = STEPS) -> set[str]:
    from behave.matchers import make_step_matcher

    defs = definitions(steps_dir)
    matchers = {
        stem: [
            (kind, make_step_matcher(lambda: None, pattern)) for kind, pattern in pairs
        ]
        for stem, pairs in defs.items()
    }
    needed: set[str] = set()
    for case in cases:
        for kind, text in step_types(case["steps"]):
            for stem, entries in matchers.items():
                if any(
                    k in (kind, "step") and m.check_match(text) is not None
                    for k, m in entries
                ):
                    needed.add(stem)
    stems = set(defs)
    queue = list(needed)
    while queue:
        for dep in local_imports(steps_dir / f"{queue.pop()}.py", stems):
            if dep not in needed:
                needed.add(dep)
                queue.append(dep)
    return needed


def stage(
    root: pathlib.Path,
    target: str,
    case_ids: list[str] | None,
    *,
    overlay: bool = True,
    hide: tuple[str, ...] = (),
    src: pathlib.Path = REPO,
) -> list[str]:
    """Build the scratch tree under `root` and return the behave locations to run."""
    ledger = load_ledger()
    features = src / "features"
    steps = features / "steps"
    patches = load_overlay() if overlay else None
    selected = None if case_ids is None else [ledger[i] for i in case_ids]
    feature_files = (
        sorted(p.name for p in features.glob("*.feature"))
        if selected is None
        else sorted({c["file"] for c in selected})
    )
    stems = (
        {p.stem for p in steps.glob("*.py")}
        if selected is None
        else modules_for(selected, steps)
    )

    out_features = root / "features"
    (out_features / "steps").mkdir(parents=True)
    shutil.copy2(features / "environment.py", out_features / "environment.py")
    for name in feature_files:
        shutil.copy2(features / name, out_features / name)
    for stem in sorted(stems):
        source = (steps / f"{stem}.py").read_text("utf-8")
        if patches is not None:
            source = patches.apply_patches(f"features/steps/{stem}.py", source, target)
        (out_features / "steps" / f"{stem}.py").write_text(source, "utf-8")
    shutil.copytree(steps / "test_files", out_features / "steps" / "test_files")

    fixtures = root / "tests" / "test_files"
    fixtures.mkdir(parents=True)
    for path in sorted((src / "tests" / "test_files").iterdir()):
        if f"tests/test_files/{path.name}" not in hide:
            shutil.copy2(path, fixtures / path.name)
    return ["features"] if selected is None else sorted({location(i) for i in case_ids})


@dataclass
class Outcome:
    records: dict[str, dict]
    missing: list[str]
    returncode: int
    output: str
    staged: list[str] = field(default_factory=list)

    def passed(self) -> list[str]:
        return sorted(i for i, r in self.records.items() if r["status"] == "passed")

    def not_passed(self) -> list[str]:
        return sorted(
            [i for i, r in self.records.items() if r["status"] != "passed"]
            + self.missing
        )


def run_cases(
    target: str,
    case_ids: list[str] | None = None,
    *,
    overlay: bool = True,
    hide: tuple[str, ...] = (),
    dry_run: bool = False,
    timeout: int = 1800,
) -> Outcome:
    if target not in TARGETS:
        raise RunError(f"unknown target {target!r}")
    if not overlay and target != "pptx":
        raise RunError("a run without the overlay can only target pptx")
    ledger = load_ledger()
    if case_ids is not None:
        validate_ids(case_ids, ledger)
    wanted = sorted(ledger) if case_ids is None else sorted(set(case_ids))
    with tempfile.TemporaryDirectory(prefix="behave-") as tmp:
        root = pathlib.Path(tmp)
        locations = stage(root, target, case_ids, overlay=overlay, hide=hide)
        out = root / "records.jsonl"
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        env["PYTHONPATH"] = os.pathsep.join(
            filter(None, [str(REPO / "scripts"), os.environ.get("PYTHONPATH")])
        )
        if overlay:
            cmd = [sys.executable, str(OVERLAY_DIR / "launch.py"), target]
        else:
            cmd = [sys.executable, "-m", "behave"]
        cmd += ["-f", "behave_recorder:Recorder", "-o", str(out), "--no-color"]
        cmd += ["--dry-run"] if dry_run else []
        proc = subprocess.run(
            cmd + locations,
            check=False,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        records = {}
        if out.exists():
            for line in out.read_text("utf-8").splitlines():
                record = json.loads(line)
                if record["id"] in wanted:
                    records[record["id"]] = record
    missing = [i for i in wanted if i not in records]
    return Outcome(
        records, missing, proc.returncode, proc.stdout + proc.stderr, locations
    )


def read_ratchet(path: pathlib.Path = RATCHET) -> list[str]:
    if not path.exists():
        return []
    return [
        line.strip() for line in path.read_text("utf-8").splitlines() if line.strip()
    ]


def ratchet_step(listed: list[str], outcome: Outcome) -> tuple[list[str], list[str]]:
    """Return (listed ids that no longer pass, the list grown by newly passing ids)."""
    passing = set(outcome.passed())
    regressions = sorted(i for i in listed if i not in passing)
    return regressions, sorted(set(listed) | passing)


def baseline_document(oracle: Outcome, without_fixture: Outcome) -> dict:
    import behave
    import pptx

    ids = sorted(oracle.records)
    return {
        "python_pptx": pptx.__version__,
        "behave": behave.__version__,
        "total": len(ids),
        "passed": len(oracle.passed()),
        "failed": len(oracle.not_passed()),
        "case_ids_sha256": hashlib.sha256("\n".join(ids).encode()).hexdigest(),
        "without_fixture": {
            "path": NO_CORE_PROPS,
            "failed": without_fixture.not_passed(),
        },
    }


def summarize(outcome: Outcome, out=None) -> None:
    bad = outcome.not_passed()
    for case_id in bad:
        record = outcome.records.get(case_id)
        first = ((record or {}).get("error") or "did not run").strip().splitlines()
        print(f"FAIL {case_id}: {first[-1] if first else ''}", file=out)
    total = len(outcome.records) + len(outcome.missing)
    print(f"{total - len(bad)}/{total} cases passed", file=out)
    if outcome.missing:
        print(outcome.output[-2000:], file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--target", choices=TARGETS)
    ap.add_argument("--cases", nargs="+", metavar="ID_OR_@FILE")
    ap.add_argument("--all", action="store_true")
    ap.add_argument(
        "--no-overlay", action="store_true", help="pristine run, no import rewrite"
    )
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--hide", action="append", default=[], metavar="REPO_PATH")
    ap.add_argument("--out", type=pathlib.Path, help="write the case records as JSON")
    ap.add_argument(
        "--ratchet", action="store_true", help="fail if a listed case fails"
    )
    ap.add_argument(
        "--update-ratchet", action="store_true", help="add newly passing cases"
    )
    ap.add_argument("--ratchet-file", type=pathlib.Path)
    ap.add_argument("--record-baseline", action="store_true")
    args = ap.parse_args(argv)

    if args.record_baseline:
        conflicts = [
            flag
            for flag, supplied in vars(args).items()
            if flag != "record_baseline" and supplied
        ]
        if conflicts:
            flags = ", ".join("--" + flag.replace("_", "-") for flag in conflicts)
            ap.error(f"--record-baseline requires a separate run; drop {flags}")
        oracle = run_cases("pptx")
        hidden = run_cases("pptx", hide=(NO_CORE_PROPS,))
        # Without the fixture cases fail by design; a case that did not run proves nothing.
        for outcome, bad in ((oracle, oracle.not_passed()), (hidden, hidden.missing)):
            if bad:
                summarize(outcome)
                print("no baseline recorded", file=sys.stderr)
                return 1
        doc = baseline_document(oracle, hidden)
        BASELINE.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", "utf-8")
        print(
            f"recorded {doc['passed']}/{doc['total']}; {len(doc['without_fixture']['failed'])} fail without fixture"
        )
        return 0

    ratcheting = args.ratchet or args.update_ratchet
    if ratcheting:
        banned = [
            flag
            for flag, on in [
                ("--no-overlay", args.no_overlay),
                ("--dry-run", args.dry_run),
                ("--hide", args.hide),
                (
                    "--target " + str(args.target),
                    args.target not in (None, "rusty_pptx"),
                ),
            ]
            if on
        ]
        if banned:
            ap.error(
                "the ratchet always runs rusty_pptx with the overlay; drop "
                + ", ".join(banned)
            )
        if args.cases and not args.update_ratchet:
            ap.error(
                "--ratchet checks every listed case and would ignore --cases; "
                "drop it, or add --update-ratchet"
            )
        if args.update_ratchet and not args.cases:
            ap.error(
                "--update-ratchet needs --cases @<owned ids>: a bare run stages every "
                "step module, and the unported areas fail to import and read as regressions"
            )
        ids = expand_case_args(args.cases) if args.cases else None
        return run_ratchet(
            args.ratchet_file or RATCHET, "rusty_pptx", ids, update=args.update_ratchet
        )

    ids = expand_case_args(args.cases) if args.cases else None
    if ids is None and not args.all:
        ap.error("give --cases, --all or a ratchet flag")
    target = args.target or "pptx"
    outcome = run_cases(
        target,
        ids,
        overlay=not args.no_overlay,
        hide=tuple(args.hide),
        dry_run=args.dry_run,
    )
    if args.out:
        args.out.write_text(
            json.dumps(outcome.records, indent=1, sort_keys=True) + "\n", "utf-8"
        )
    summarize(outcome)
    return 0 if not outcome.not_passed() else 1


def run_ratchet(
    path: pathlib.Path,
    target: str,
    cases: list[str] | None,
    *,
    update: bool,
    hide: tuple[str, ...] = (),
) -> int:
    """Check the ratchet at `path`; with `update`, grow it by newly passing cases.

    Only rusty_pptx results may reach the committed file; other targets are for tests
    that point `path` at a scratch file.
    """
    if path.resolve() == RATCHET.resolve() and target != "rusty_pptx":
        raise RunError("the committed ratchet only accepts rusty_pptx results")
    ledger = load_ledger()
    listed = read_ratchet(path)
    validate_ids(listed, ledger)
    ids = (
        sorted(set(listed) | set(cases if cases is not None else ledger))
        if update
        else listed
    )
    if not ids:
        print("ratchet is empty; nothing to check")
        return 0
    outcome = run_cases(target, ids, hide=hide)
    regressions, grown = ratchet_step(listed, outcome)
    unrun = [i for i in regressions if i in set(outcome.missing)]
    if unrun:
        print(
            f"{len(unrun)} listed case(s) did not run (a step module failed to import, "
            "or the run died); this is not a regression of those cases:\n"
            + outcome.output[-2000:],
            file=sys.stderr,
        )
        regressions = [i for i in regressions if i not in set(unrun)]
    if regressions:
        print("ratchet regressions:\n  " + "\n  ".join(regressions), file=sys.stderr)
    if unrun or regressions:
        return 1
    if update and len(grown) > len(listed):
        path.write_text("".join(f"{i}\n" for i in grown), "utf-8")
        print(f"ratchet grew from {len(listed)} to {len(grown)}")
    else:
        print(f"ratchet holds: {len(listed)} cases")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RunError as exc:
        sys.exit(f"run_behave: {exc}")
