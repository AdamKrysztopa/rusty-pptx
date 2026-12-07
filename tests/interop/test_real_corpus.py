"""Every public real deck opens, saves and compares strictly on python-pptx and rusty_pptx, and
the saves pass lxml, the Open XML SDK (against the oracle's own save) and LibreOffice."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from tests.corpus_mutation.runner import differences
from tests.interop.manifest import (
    REPORT_DIR,
    append_to_environment,
    write_manifest,
)
from tests.interop.real import EQUAL, PLANTED, plant, public_decks

REPO = REPORT_DIR.parents[1]
VALIDATE = REPO / "scripts" / "validate_artifacts.py"
DECKS = public_decks()
LEVELS = ("package", "presentation")
KIND_EXTENSION = {True: ".pptm", False: ".pptx"}

pytestmark = pytest.mark.validity


def test_the_corpus_is_not_empty():
    assert len(DECKS) >= 20
    assert {d.producer for d in DECKS} >= {"libreoffice", "powerpoint"}


@pytest.mark.parametrize("deck", DECKS, ids=lambda d: d.id)
def test_deck_opens_saves_and_compares_strictly(deck, corpus_runs):
    for level in LEVELS:
        run = corpus_runs[deck.id][level]
        assert run.outcome == EQUAL, (
            f"{deck.id} {level}: {run.outcome}\n"
            f"oracle: {run.oracle}\ncandidate: {run.candidate}\n"
            + "\n".join(map(str, run.differences[:20]))
        )
        assert run.oracle_save and run.candidate_save


@pytest.mark.parametrize("deck", DECKS, ids=lambda d: d.id)
def test_the_presentation_level_read_the_deck(deck, corpus_runs):
    run = corpus_runs[deck.id]["presentation"]
    assert run.oracle["seen"] == run.candidate["seen"]
    assert run.oracle["seen"] != "[]"


@pytest.mark.parametrize("kind", PLANTED)
def test_strict_comparison_sees_a_planted_difference(kind, corpus_runs):
    save = corpus_runs["lo-media-images"]["package"].oracle_save.read_bytes()
    assert differences(save, save) == []
    assert differences(save, plant(save, kind)), kind


def test_saved_decks_pass_every_validator(corpus_runs, tmp_path_factory):
    stage = tmp_path_factory.mktemp("real-corpus-saves")
    pairs = []
    for deck in DECKS:
        extension = KIND_EXTENSION["macro" in deck.traits]
        for level in LEVELS:
            run = corpus_runs[deck.id][level]
            named = []
            for side, save in (
                ("candidate", run.candidate_save),
                ("oracle", run.oracle_save),
            ):
                path = stage / f"{deck.id}.{level}.{side}{extension}"
                path.write_bytes(save.read_bytes())
                named.append(path)
            pairs.append((*named, deck.expected_pages))
    manifest = write_manifest(stage / "manifest.txt", pairs)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = REPORT_DIR / "real-corpus.json"
    done = subprocess.run(
        [sys.executable, str(VALIDATE), str(manifest)]
        + ["--min-count", str(len(pairs)), "--jobs", "2", "--report", str(report)],
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-3000:]
    found = json.loads(report.read_text("utf-8"))
    assert len(found) == len(pairs)
    for entry in found.values():
        assert entry["xml"] == [] and entry["sdk"]["new"] == []
        assert entry["libreoffice"]["problems"] == []
    assert append_to_environment("real-corpus", pairs) in (0, len(pairs))
