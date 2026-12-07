"""No binding may run Python (finalizers, __eq__, __hash__, __bool__) while holding one of its locks."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.lock_scan import scan

ROOT = Path(__file__).resolve().parent.parent
HARNESS = ROOT / "tests" / "lock_reentry_harness.py"
SOURCES = sorted((ROOT / "crates" / "rusty-pptx-py" / "src").glob("*.rs"))


def test_every_member_survives_reentrant_callbacks(tmp_path):
    progress = tmp_path / "progress"
    done = subprocess.run(
        [sys.executable, "-I", str(HARNESS), str(progress)],
        check=False,
        capture_output=True,
        text=True,
        timeout=900,
    )
    last = (
        progress.read_bytes().decode(errors="replace").strip()
        if progress.exists()
        else "?"
    )
    assert done.returncode == 0 and done.stdout.startswith("ok"), (
        f"deadlock or failure in {last}\n{done.stderr[-1500:]}"
    )


def test_no_python_or_container_work_under_a_lock_guard():
    """See `tests/lock_scan.py`: sort/dedup/truncate/retain/clear/drain/`mem::take`/`drop` and calls
    on Python objects while a guard is alive, and assignment through a guard."""
    bad = [v for src in SOURCES for v in scan(src.name, src.read_text())]
    assert not bad, "\n".join(bad)


INJECTED = {
    "sort": """
        let mut state = me.state.lock();
        if let RelsState::Standalone { entries, .. } = &mut *state {
            loaded.sort_by(|a, b| {
                let left = a.1.bind(py).getattr("reltype").unwrap();
                if left.lt(&b.1.bind(py)).unwrap() { Less } else { Greater }
            });
        }
""",
    "dedup": """
        let mut state = me.state.lock();
        loaded.dedup_by(|a, b| a.0 == b.0);
""",
    "truncate": """
        let mut state = me.state.lock();
        if let RelsState::Standalone { entries, .. } = &mut *state {
            entries.truncate(0);
        }
""",
    "retain": """
        let mut state = me.state.lock();
        entries.retain(|e| e.0 != "rId1");
""",
    "container-drop": """
        let mut state = me.state.lock();
        if let RelsState::Standalone { entries, .. } = &mut *state {
            drop(std::mem::take(entries));
        }
""",
    "temporary guard": """
        drop(std::mem::take(&mut *me.cache.lock()));
""",
    "assignment": """
        *me.state.lock() = RelsState::Blank;
""",
    "closure under the package lock": """
        handle.write(py, move |pkg| {
            callback.bind(py).call0().unwrap();
            Ok(())
        })?;
""",
}

CLEAN = """
        let mut state = me.state.lock();
        let old = std::mem::replace(entries, loaded);
        drop(state);
        drop(old);
        let displaced = put(&me.state, RelsState::Blank);
        drop(displaced);
"""


def test_the_scan_flags_each_injected_fault_and_passes_the_clean_form():
    for label, body in INJECTED.items():
        assert scan("injected.rs", "fn f() {\n" + body + "}\n"), label
    assert scan("clean.rs", "fn f() {\n" + CLEAN + "}\n") == []
