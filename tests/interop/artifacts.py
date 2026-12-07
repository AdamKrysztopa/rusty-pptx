"""The saved packages the repository's own harnesses produce, as candidate/oracle manifests.

Each builder writes a manifest in the format of `scripts/validate_artifacts.py` (one
`candidate<TAB>oracle` line per saved package) and returns its path."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

from bench import run as bench_run
from bench.holdout import runner as holdout
from tests.corpus_mutation.mutations import mutate
from tests.corpus_mutation.runner import (
    BASES,
    CORPUS,
    OK_OUTCOMES,
    base_name,
    run_case_in,
)
from tests.interop.manifest import ENV, write_manifest
from tests.oracle.harness import default_python

REPO = pathlib.Path(__file__).resolve().parents[2]
HOLDOUT = REPO / "bench" / "holdout"
THEMES = ("template_population", "chart_data_report", "external_deck_edit")
PACKAGES = (".pptx", ".pptm")
WORKLOADS = (("W1", 10), ("W3", 10), ("W4", 10))
EQUAL_SAVE_CASES = 60
EQUAL_SAVE_SEED = 33
SCENARIO_TIMEOUT = 1800


def holdout_scripts() -> list[pathlib.Path]:
    found = [HOLDOUT / f"{name}.py" for name in THEMES]
    found += sorted(
        p for p in (HOLDOUT / "docs_examples").glob("*.py") if p.name != "__init__.py"
    )
    return found


def scenario_manifest(root: pathlib.Path) -> pathlib.Path:
    """Every package the oracle scenarios save, as the harness records them."""
    manifest = root / "scenarios.txt"
    manifest.write_text("", "utf-8")
    done = subprocess.run(
        [sys.executable, "scripts/test.py", "standard", "tests/oracle/scenarios"]
        + ["-q", "-n", "2", "-p", "no:cacheprovider"],
        cwd=REPO,
        env={**os.environ, ENV: str(manifest)},
        capture_output=True,
        text=True,
        check=False,
        timeout=SCENARIO_TIMEOUT,
    )
    if done.returncode != 0:
        raise RuntimeError(f"the scenarios failed:\n{done.stdout[-3000:]}")
    return manifest


def holdout_runs(root: pathlib.Path) -> dict[str, tuple]:
    """{script stem: (oracle run, candidate run)}, each side in its own interpreter."""
    runs = {}
    for script in holdout_scripts():
        sides = [
            holdout.run_script(
                script, lib, root / side / script.stem, default_python(side)
            )
            for side, lib in (("oracle", "pptx"), ("candidate", "rusty_pptx"))
        ]
        runs[script.stem] = tuple(sides)
    return runs


def holdout_pairs(runs: dict[str, tuple]) -> list[tuple]:
    pairs = []
    for oracle, candidate in runs.values():
        oracle_out = {p.name: p for p in oracle.outputs}
        for path in candidate.outputs:
            if path.suffix in PACKAGES and path.name in oracle_out:
                pairs.append((path, oracle_out[path.name], None))
    return pairs


def workload_pairs(root: pathlib.Path) -> list[tuple]:
    """The deck each of W1, W3 and W4 saves, from both sides."""
    pairs = []
    for workload, size in WORKLOADS:
        saved = {}
        for side, lib in (("oracle", "pptx"), ("candidate", "rusty_pptx")):
            run = bench_run.subprocess_runner(default_python(side), root)
            sample = run(lib, workload, size, 1, f"{side}-{workload}")
            path = root / f"{workload}-{side}.pptx"
            path.write_bytes(sample["outputs"]["out.pptx"])
            saved[side] = path
        pairs.append((saved["candidate"], saved["oracle"], None))
    return pairs


def equal_save_pairs(root: pathlib.Path) -> tuple[list[tuple], dict]:
    """Saves of damaged decks that python-pptx and rusty_pptx saved equal (T33b), with the
    case count and how many cases ended in each outcome."""
    pairs, counts = [], {}
    for index in range(EQUAL_SAVE_CASES):
        name = base_name(index)
        mutation = mutate(
            (CORPUS / name).read_bytes(), seed=EQUAL_SAVE_SEED, index=index
        )
        folder = root / f"{index:03d}-{mutation.kind}"
        folder.mkdir()
        for level, found in run_case_in(folder, mutation.data, 60).items():
            counts[found[0]] = counts.get(found[0], 0) + 1
            if found[0] == "opened+saved equal":
                pairs.append(
                    (
                        folder / f"{level}-candidate.pptx",
                        folder / f"{level}-oracle.pptx",
                        None,
                    )
                )
    return pairs, {"cases": EQUAL_SAVE_CASES, "outcomes": counts, "bases": len(BASES)}


def require_clean_outcomes(counts: dict) -> None:
    """Every case at both levels ended in an outcome of the clean set, none dropped."""
    outcomes = counts["outcomes"]
    unclean = {k: v for k, v in outcomes.items() if k not in OK_OUTCOMES}
    assert not unclean, f"outcomes outside the clean set: {unclean}"
    assert sum(outcomes.values()) == counts["cases"] * 2, (
        f"{sum(outcomes.values())} outcomes for {counts['cases']} cases at two levels"
    )


def strict_differences(pairs: list[tuple]) -> dict[str, list]:
    """{candidate file name: differences} for each pair whose two packages differ strictly."""
    found = {}
    for candidate, oracle, _ in pairs:
        diffs = bench_run.strict_compare(
            pathlib.Path(candidate).read_bytes(), pathlib.Path(oracle).read_bytes()
        )
        if diffs:
            found[pathlib.Path(candidate).name] = [str(d) for d in diffs]
    return found


def pair_manifest(root: pathlib.Path, name: str, pairs: list[tuple]) -> pathlib.Path:
    return write_manifest(root / f"{name}.txt", pairs)
