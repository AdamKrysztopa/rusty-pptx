"""Decks FP8 writes pass the XML, LibreOffice and Open XML SDK checks."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import zipfile

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import validate_artifacts as va

from tests import fp8_support as s
from tests.test_fp8_passthrough import descriptor_copy, repack

DECKS = ["minimal.pptx", "dml-fill.pptx", "cht-charts.pptx"]
EXPECTED = [
    "minimal-noop.pptx",
    "minimal-title.pptx",
    "dml-fill-noop.pptx",
    "dml-fill-title.pptx",
    "cht-charts-noop.pptx",
    "cht-charts-title.pptx",
    "minimal-stored.pptx",
    "minimal-descriptor.pptx",
]
CHECKERS = ("xml", "sdk", "libreoffice")


@pytest.mark.validity
def test_fast_rewrites_of_valid_decks_pass_every_validator(tmp_path):
    outputs = []
    for name in DECKS:
        src = s.UPSTREAM / name
        for label, title in (("noop", None), ("title", s.TITLE)):
            dst = tmp_path / f"{src.stem}-{label}.pptx"
            s.rewrite(src, dst, core_title=title)
            outputs.append((dst, va.expected_pages(src)))
    minimal = s.UPSTREAM / "minimal.pptx"
    for label, make in (
        ("stored", lambda a, b: repack(a, b, compression=zipfile.ZIP_STORED)),
        ("descriptor", descriptor_copy),
    ):
        repacked = make(minimal, tmp_path / f"repacked-{label}.pptx")
        dst = tmp_path / f"minimal-{label}.pptx"
        s.rewrite(repacked, dst, core_title=s.TITLE)
        outputs.append((dst, va.expected_pages(minimal)))
    assert [path.name for path, _ in outputs] == EXPECTED

    manifest = tmp_path / "manifest.txt"
    manifest.write_text(
        "".join(f"{path}\t\tpages={pages}\n" for path, pages in outputs),
        encoding="utf-8",
    )
    report = tmp_path / "report.json"
    done = subprocess.run(
        [
            sys.executable,
            str(s.REPO / "scripts" / "validate_artifacts.py"),
            str(manifest),
            "--min-count",
            str(len(EXPECTED)),
            "--report",
            str(report),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=1200,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    checked = ", ".join(f"{kind} {len(EXPECTED)}" for kind in CHECKERS)
    assert f"{len(EXPECTED)} artifact(s) listed; checked: {checked}" in done.stdout

    found = json.loads(report.read_text("utf-8"))
    assert sorted(pathlib.Path(p).name for p in found) == sorted(EXPECTED)
    pages = {path.name: n for path, n in outputs}
    for path, record in found.items():
        name = pathlib.Path(path).name
        for kind in CHECKERS:
            assert record[kind] is not None, f"{kind} did not check {name}"
        assert record["xml"] == [], name
        assert record["sdk"]["new"] == [], name
        assert record["libreoffice"]["pages"] == pages[name] > 0, name
