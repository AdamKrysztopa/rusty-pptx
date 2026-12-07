"""Every saved package the repository's harnesses produce passes lxml, the Open XML SDK (against
the oracle's own save) and LibreOffice (page count, non-empty output), with the oracle beside it."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

from bench.holdout import runner as holdout
from tests.interop import artifacts
from tests.interop.manifest import REPORT_DIR

REPO = REPORT_DIR.parents[1]
VALIDATE = REPO / "scripts" / "validate_artifacts.py"

HOLDOUT_PAIRS = 22
"""The three themes save 13 decks and the nine docs examples 9."""

pytestmark = pytest.mark.validity


def validate(
    manifest: pathlib.Path, floor: int, name: str, match_oracle: bool = False
) -> dict:
    """Run the validator over `manifest`, which must list at least `floor` pairs."""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = REPORT_DIR / f"{name}.json"
    done = subprocess.run(
        [sys.executable, str(VALIDATE), str(manifest)]
        + ["--min-count", str(floor), "--jobs", "2", "--report", str(report)]
        + (["--match-oracle"] if match_oracle else []),
        capture_output=True,
        text=True,
        check=False,
        timeout=3600,
    )
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-3000:]
    found = json.loads(report.read_text("utf-8"))
    assert len(found) >= floor
    for entry in found.values():
        assert entry["oracle"] is not None
        assert entry["xml"] == []
        assert entry["sdk"]["new"] == []
        assert entry["libreoffice"]["problems"] == []
        if not any(entry["tolerated"].values()):
            assert entry["libreoffice"]["pages"] >= 1
    return found


@pytest.fixture(scope="module")
def holdout_runs(tmp_path_factory):
    return artifacts.holdout_runs(tmp_path_factory.mktemp("holdout"))


def test_scenario_saves(tmp_path_factory):
    root = tmp_path_factory.mktemp("scenario-saves")
    validate(artifacts.scenario_manifest(root), 300, "scenarios")


def test_holdout_outputs_equal_and_valid(holdout_runs, tmp_path_factory):
    for stem, (oracle, candidate) in holdout_runs.items():
        assert holdout.compare_runs(oracle, candidate) == {}, stem
    root = tmp_path_factory.mktemp("holdout-saves")
    pairs = artifacts.holdout_pairs(holdout_runs)
    validate(artifacts.pair_manifest(root, "holdout", pairs), HOLDOUT_PAIRS, "holdout")


def test_workload_outputs_valid(tmp_path_factory):
    root = tmp_path_factory.mktemp("workload-saves")
    pairs = artifacts.workload_pairs(root)
    assert len(pairs) == len(artifacts.WORKLOADS)
    assert artifacts.strict_differences(pairs) == {}
    validate(artifacts.pair_manifest(root, "workloads", pairs), len(pairs), "workloads")


def test_equal_saves_of_damaged_decks_valid(tmp_path_factory):
    root = tmp_path_factory.mktemp("equal-saves")
    pairs, counts = artifacts.equal_save_pairs(root)
    artifacts.require_clean_outcomes(counts)
    manifest = artifacts.pair_manifest(root, "equal-saves", pairs)
    found = validate(manifest, 10, "equal-saves", match_oracle=True)
    assert sum(1 for e in found.values() if not any(e["tolerated"].values())) >= 10
