"""Decks the template fill writes pass the XML, LibreOffice and Open XML SDK checks."""

from __future__ import annotations

import subprocess
import sys

import pytest
from rusty_pptx import fast

from tests.fast import template_fixtures
from tests.fast import template_support as ts
from tests.fast.support import REPO

sys.path.insert(0, str(REPO / "scripts"))

import validate_artifacts as va


def python_pptx_fill(source, data, out):
    """What python-pptx saves for the same fill, for the SDK issues upstream's own charts carry."""
    out.write_bytes(ts.reference(source, data).edited)
    return out


@pytest.mark.validity
def test_filled_decks_pass_every_validator(tmp_path):
    source = template_fixtures.build(tmp_path / "source.pptx")
    pages = va.expected_pages(source)
    outputs = []

    mixed = tmp_path / "mixed.pptx"
    report = fast.fill_template(source, mixed, ts.FULL)
    assert (report.replacements, report.rows_inserted, report.charts_updated) == (
        19,
        3,
        1,
    )
    outputs.append(
        (mixed, python_pptx_fill(source, ts.FULL, tmp_path / "o-mixed.pptx"), pages)
    )

    empty = tmp_path / "zero-records.pptx"
    report = fast.fill_template(source, empty, {**ts.FULL, "items": []})
    assert (report.rows_inserted, report.row_templates_expanded) == (0, 2)
    zero = {**ts.FULL, "items": []}
    outputs.append(
        (empty, python_pptx_fill(source, zero, tmp_path / "o-zero.pptx"), pages)
    )

    manifest = tmp_path / "manifest.txt"
    manifest.write_text(
        "".join(
            f"{path}\t{oracle}\tpages={count}\n" for path, oracle, count in outputs
        ),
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
