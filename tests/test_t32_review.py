"""Regression cases for T32's release, comparison and campaign boundaries."""

from __future__ import annotations

import io
import os
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from bench import holdout_timing, scale
from bench.holdout import runner
from bench.receipts import OFFICIAL_SETTINGS
from tests.test_bench_scale import receipt


def test_rejects_unrelated_wheel(tmp_path, monkeypatch):
    monkeypatch.setattr(holdout_timing, "scripts", dict)
    wheel = tmp_path / "fake.whl"
    wheel.write_bytes(b"wheel")
    with pytest.raises(ValueError, match="T31.*wheel"):
        holdout_timing.diagnostic(tmp_path / "run", wheel)
    assert not (tmp_path / "run").exists()


def test_same_native_binary_different_wheel_is_refused(tmp_path):
    native = pytest.importorskip("rusty_pptx._native")
    wheel = tmp_path / "rebuilt.whl"
    origin = Path(native.__file__)
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.write(origin, "rusty_pptx/" + origin.name)
    with pytest.raises(ValueError, match="T31.*wheel"):
        scale.provenance(wheel, False)


def replace_zip_member(data, name, rewrite):
    sink = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(sink, "w") as new:
        for entry in old.infolist():
            content = old.read(entry)
            new.writestr(entry, rewrite(content) if entry.filename == name else content)
    return sink.getvalue()


def test_diagnostic_rejects_changed_passthrough_workbook(tmp_path, monkeypatch):
    path = holdout_timing.scripts()["chart_data_report"]
    monkeypatch.setattr(holdout_timing, "scripts", lambda: {path.stem: path})
    monkeypatch.setattr(
        holdout_timing, "verify_release", lambda _wheel: None, raising=False
    )
    frozen = runner.run_script

    def run(script, lib, out):
        result = frozen(script, "pptx", out)
        if lib == "rusty_pptx":
            deck = out / "replaced_repeatedly.pptx"
            seed = runner.fixtures()["cht-replace-data"]
            with zipfile.ZipFile(seed) as original, zipfile.ZipFile(deck) as saved:
                untouched = next(
                    n
                    for n in saved.namelist()
                    if n.endswith(".xlsx") and saved.read(n) == original.read(n)
                )
            deck.write_bytes(
                replace_zip_member(
                    deck.read_bytes(),
                    untouched,
                    lambda x: replace_zip_member(
                        x, "docProps/core.xml", lambda xml: xml + b"\n"
                    ),
                )
            )
        return result

    monkeypatch.setattr(runner, "run_script", run)
    wheel = tmp_path / "placeholder.whl"
    wheel.write_bytes(b"placeholder")
    assert holdout_timing.diagnostic(tmp_path / "run", wheel) == 1
    row = scale.read_json(tmp_path / "run" / "diagnostic.json")["scripts"][path.stem]
    assert "replaced_repeatedly.pptx" in row["differences"]


@pytest.mark.parametrize("zip_container", [False, True])
def test_timed_repetition_rejects_empty_deck(tmp_path, monkeypatch, zip_container):
    script = tmp_path / "external.py"
    write = "zipfile.ZipFile(p, 'w').close()" if zip_container else "p.touch()"
    script.write_text(
        "import zipfile\n"
        "def main(root, out, fixtures):\n"
        "    p = out / 'empty.pptx'\n"
        f"    {write}\n"
        "    return [p]\n"
    )
    monkeypatch.setattr(holdout_timing, "scripts", lambda: {"external": script})
    # The deck check is under test; the full lane can alias `pptx`, which the origin check rejects first.
    monkeypatch.setattr(holdout_timing, "library_origin", lambda module: "stub")
    with pytest.raises(holdout_timing.ChildFailure, match="invalid deck"):
        holdout_timing.child("external", "pptx", 1, tmp_path)


def test_atomic_receipt_preserves_unrelated_sibling(tmp_path):
    sibling = tmp_path / "campaign.tmp"
    sibling.write_text("unrelated file")
    scale.write_json(tmp_path / "campaign.json", {"ok": True})
    assert sibling.read_text() == "unrelated file"


def test_rejects_truncation_without_budget_evidence():
    with pytest.raises(ValueError, match="budget"):
        scale.samples(receipt(), smoke=False)


def test_rejects_missing_timed_import_receipt():
    rec = receipt()
    rec["budget_elapsed_seconds"] = 601
    with pytest.raises(ValueError, match="timed import"):
        scale.samples(rec, smoke=False)


def save_point(root, name="W7-10", **overrides):
    fixture_step = root / "deck10"
    if not fixture_step.exists():
        fixture_step.mkdir()
        scale.write_json(fixture_step / "result.json", scale.verified_fixture("deck10"))
        scale.write_json(fixture_step / "done.json", {"result": "result.json"})
    step = root / name
    step.mkdir()
    rec = receipt()
    rec["budget_elapsed_seconds"] = 601
    for block in rec["blocks"]:
        for side in "AB":
            block[side]["imported_while_timed"] = []
    data = {
        "meta": {"python": "3.13.18", "power": "AC", "governor": "normal"},
        "fixture": scale.verified_fixture("deck10"),
        "protocol": OFFICIAL_SETTINGS,
        "runs": [rec],
    }
    data.update(overrides)
    scale.write_json(step / "result.json", data)
    scale.write_json(step / "done.json", {"result": "result.json"})
    return data


@pytest.mark.parametrize(
    ("field", "difference"),
    [
        ("meta", {"python": "3.9.6", "power": "AC", "governor": "normal"}),
        ("meta", {"python": "3.13.18", "power": "battery", "governor": "normal"}),
        ("fixture", {"fixture": "deck10", "content_sha256": "wrong seed"}),
    ],
)
def test_fit_rejects_foreign_point(tmp_path, field, difference):
    scale.write_json(
        tmp_path / "campaign.json",
        {
            "environment": {"python": "3.13.18", "power": "AC", "governor": "normal"},
        },
    )
    save_point(tmp_path, **{field: difference})
    with pytest.raises(ValueError, match="environment|fixture"):
        scale.point_samples(tmp_path / "W7-10", "W7", 10, False)


def test_cached_fit_cannot_hide_void_point(tmp_path, monkeypatch):
    meta = {"python": "3.13.18", "power": "AC", "governor": "normal"}
    identity = {"environment": meta}
    monkeypatch.setattr(scale, "provenance", lambda *_: identity)
    monkeypatch.setattr(scale, "points", lambda _: {"W7": (10,)})
    monkeypatch.setattr(scale, "selected_holdouts", lambda _: [])
    scale.write_json(tmp_path / "campaign.json", identity)
    for name in ("deck10", "fit"):
        step = tmp_path / name
        step.mkdir()
        result = scale.verified_fixture("deck10") if name == "deck10" else {"fits": {}}
        scale.write_json(step / "result.json", result)
        scale.write_json(step / "done.json", {"result": "result.json"})
    data = save_point(tmp_path)
    data["runs"][0]["blocks"][-1]["void_reason"] = "load"
    scale.write_json(tmp_path / "W7-10" / "result.json", data)
    with pytest.raises(ValueError, match="void"):
        scale.campaign(tmp_path, tmp_path / "candidate.whl", False)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_sigterm_terminates_running_step_and_descendants(tmp_path):
    marker = tmp_path / "pids"
    worker = (
        "import os,subprocess,sys,time; from pathlib import Path; "
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)']); "
        f"Path({str(marker)!r}).write_text(f'{{os.getpid()}} {{p.pid}}'); time.sleep(20)"
    )
    supervisor = (
        "from bench.scale import run_step; from pathlib import Path; "
        f"run_step(Path({str(tmp_path)!r}), 'demo', ['-c', {worker!r}], True)"
    )
    with subprocess.Popen([sys.executable, "-c", supervisor]) as proc:
        pids = []
        try:
            until = time.monotonic() + 8
            while not marker.exists() and time.monotonic() < until:
                time.sleep(0.02)
            pids = [int(s) for s in marker.read_text().split()]
            proc.terminate()
            proc.wait(timeout=5)
            until = time.monotonic() + 3
            while time.monotonic() < until:
                listing = subprocess.run(
                    ["ps", "-o", "stat=", "-p", ",".join(map(str, pids))],
                    text=True,
                    check=False,
                    capture_output=True,
                )
                if not any(
                    line.strip() and not line.strip().startswith("Z")
                    for line in listing.stdout.splitlines()
                ):
                    break
                time.sleep(0.05)
            else:
                pytest.fail("live step or descendant after SIGTERM")
        finally:
            if proc.poll() is None:
                proc.kill()
            if pids:
                try:
                    os.killpg(pids[0], signal.SIGKILL)
                except ProcessLookupError:
                    pass


def test_reinstalled_cli_script_does_not_change_runtime_identity():
    first = {
        "power": "AC",
        "governor": "normal",
        "dist_record_sha256": {"XlsxWriter": "first generated script"},
        "dist_runtime_record_sha256": {"XlsxWriter": "same library payload"},
    }
    second = {
        **first,
        "dist_record_sha256": {"XlsxWriter": "second generated script"},
    }
    assert scale.stable_environment(first) == scale.stable_environment(second)
    second["dist_runtime_record_sha256"] = {"XlsxWriter": "different library payload"}
    assert scale.stable_environment(first) != scale.stable_environment(second)


def test_benchmark_metadata_command_is_bounded(monkeypatch):
    from bench import run

    monkeypatch.setattr(run, "METADATA_COMMAND_TIMEOUT", 0.05, raising=False)
    assert (
        run._cmd(sys.executable, "-c", "import time; time.sleep(0.3); print('late')")
        is None
    )
