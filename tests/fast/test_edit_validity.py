"""Decks the edit writes pass the XML, LibreOffice and Open XML SDK checks."""

from __future__ import annotations

import subprocess
import sys

import pytest
from rusty_pptx import fast

from tests.fast import edit_fixtures
from tests.fast.support import REPO

sys.path.insert(0, str(REPO / "scripts"))

import validate_artifacts as va

DECK10 = REPO / "bench" / "fixtures" / "deck10.pptx"


@pytest.mark.validity
def test_edited_decks_pass_every_validator(tmp_path):
    source = edit_fixtures.build(tmp_path / "source.pptx")
    outputs = []

    def out(name: str, original):
        return tmp_path / name, va.expected_pages(original)

    dst, pages = out("cross-run.pptx", source)
    report = fast.replace_text(source, dst, {"bc": "X", "tok": "T"}, scope="slides")
    assert report.replacements > 0
    outputs.append((dst, pages))

    dst, pages = out("notes.pptx", source)
    report = fast.replace_text(source, dst, {"tok": "N"}, scope="notes")
    assert report.replacements == 2
    outputs.append((dst, pages))

    dst, pages = out("core.pptx", source)
    fast.set_core_properties(source, dst, title="Validity Ω", revision=5)
    outputs.append((dst, pages))

    dst, pages = out("regex.pptx", DECK10)
    report = fast.replace_text(DECK10, dst, {r"\bbudget\b": "forecast"}, regex=True)
    assert report.replacements > 0
    outputs.append((dst, pages))

    manifest = tmp_path / "manifest.txt"
    manifest.write_text(
        "".join(f"{path}\t\tpages={pages}\n" for path, pages in outputs),
        encoding="utf-8",
    )
    done = subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts" / "validate_artifacts.py"),
            str(manifest),
            "--min-count",
            str(len(outputs)),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"{len(outputs)} artifact(s)" in done.stdout
