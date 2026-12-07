"""Run a holdout script on one side in a fresh interpreter and compare saved outputs strictly.

    python bench/holdout/runner.py SCRIPT LIB OUT_DIR

The script gets the already-imported root module, so only that import differs between sides.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CORPUS = REPO / "tests" / "corpus" / "upstream"
CHILD_TIMEOUT_SECONDS = 600


@dataclass(frozen=True)
class Run:
    lib: str
    seconds: float
    outputs: list[Path]


def fixtures() -> dict[str, Path]:
    return {
        p.stem: p for p in sorted(CORPUS.iterdir()) if p.suffix in (".pptx", ".pptm")
    }


def child(script: str, lib: str, out_dir: str) -> dict:
    root = importlib.import_module(lib)
    spec = importlib.util.spec_from_file_location("holdout_script", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    produced = module.main(root, out, fixtures())
    seconds = time.perf_counter() - started
    names = []
    for path in produced:
        path = Path(path)
        if path.parent != out:
            raise SystemExit(f"{script}: output {path} is outside {out}")
        names.append(path.name)
    return {"seconds": seconds, "outputs": names}


def run_script(
    script: Path, lib: str, out_dir: Path, python: str = sys.executable
) -> Run:
    out_dir = Path(out_dir)
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(
        [python, "-I", str(Path(__file__).resolve()), str(script), lib, str(out_dir)],
        check=False,
        capture_output=True,
        text=True,
        timeout=CHILD_TIMEOUT_SECONDS,
        cwd=out_dir.parent,
    )
    if done.returncode != 0:
        raise RuntimeError(
            f"{script.name} on {lib} exited {done.returncode}:\n{done.stderr}"
        )
    report = json.loads(done.stdout.strip().splitlines()[-1])
    return Run(lib, report["seconds"], [out_dir / n for n in report["outputs"]])


def compare_runs(a: Run, b: Run) -> dict[str, list]:
    """Per output name, what differs; empty when every output is equal."""
    sys.path.insert(0, str(REPO))
    from bench.run import strict_compare

    by_a = {p.name: p for p in a.outputs}
    by_b = {p.name: p for p in b.outputs}
    diffs: dict[str, list] = {}
    for name in sorted(by_a.keys() | by_b.keys()):
        pa, pb = by_a.get(name), by_b.get(name)
        if pa is None or pb is None or not pa.is_file() or not pb.is_file():
            diffs[name] = ["output missing on one side"]
            continue
        data_a, data_b = pa.read_bytes(), pb.read_bytes()
        if pa.suffix in (".pptx", ".pptm"):
            found = strict_compare(data_a, data_b)
        else:
            found = [] if data_a == data_b else ["bytes differ"]
        if found:
            diffs[name] = list(found)
    return diffs


if __name__ == "__main__":
    print(json.dumps(child(*sys.argv[1:4])))
