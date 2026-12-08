"""One FP14 process: `python -I bench/fp14_worker.py --side A|B|C --spec SPEC.json`.

`sample` times one job on one side `reps` times and checks every repetition after its clock
stops. `expect` builds the expectation (python-pptx's interpreter) and `verify` checks one
writer's saved packages (the controller's interpreter). The answer goes to `spec["answer"]`.
"""

from __future__ import annotations

import argparse
import gc
import importlib
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.append(str(REPO))

from bench import fp14_jobs, fp14_watch
from bench.run import peak_rss_bytes
from tests.oracle import memory_cap

VERIFY_TIMEOUT = 900
ORIGINS = ("pptx", "rusty_pptx", "rusty_pptx._native")


def _origins() -> dict:
    found = {}
    for name in ORIGINS:
        module = sys.modules.get(name)
        if module is not None:
            found[name] = getattr(module, "__file__", None)
    return found


def _preimport(names) -> None:
    for name in names:
        try:
            importlib.import_module(name)
        except ImportError:
            pass  # still reported if the timed operation imports it


def _from_the_result(error: Exception, dest: Path) -> bool:
    """Whether reading a side's result or outputs under `dest` raised because they are wrong,
    not because this machine or harness failed."""
    if isinstance(error, (MemoryError, ImportError, subprocess.SubprocessError)):
        return False
    if isinstance(error, OSError):
        name = error.filename
        return name is not None and Path(os.fsdecode(name)).is_relative_to(dest)
    return True


def _malformed(error: Exception) -> str:
    return f"malformed result: {type(error).__name__}: {error}"[:300]


class MemoryVoid(Exception):
    pass


def _verify_in_child(spec: dict, side: str, dest: Path, result) -> list[str]:
    folder = Path(spec["scratch"])
    answer, request = folder / "verify-answer.json", folder / "verify-spec.json"
    try:
        encoded = json.dumps(
            {
                "mode": "verify",
                "job": spec["job"],
                "paths": spec["paths"],
                "dest": str(dest),
                "expected_dir": spec["expected_dir"],
                "result": result,
                "answer": str(answer),
            }
        )
    except (TypeError, ValueError) as error:
        return [_malformed(error)]
    request.write_text(encoded, encoding="utf-8")
    answer.unlink(missing_ok=True)
    done = fp14_watch.run(
        [
            spec["verifier"],
            "-I",
            spec["worker"],
            "--side",
            side,
            "--spec",
            str(request),
        ],
        VERIFY_TIMEOUT,
    )
    if done.kind == "invalid-memory":
        raise MemoryVoid(f"verifier: {done.why}")
    if done.kind != "ok" or not answer.exists():
        raise RuntimeError(f"verifier {done.kind} {done.why}: {done.stderr[-2000:]}")
    return json.loads(answer.read_text(encoding="utf-8"))["problems"]


def sample(spec: dict, side: str) -> dict:
    fp14_jobs.setup_side(side)
    job = fp14_jobs.JOBS[spec["job"]]
    operation = job.bind(side, spec["paths"])
    _preimport(spec["preimport"])
    verified = set(spec["verified"])
    out = {
        "status": "ok",
        "wall_ns": [],
        "cpu_ns": [],
        "imported_while_timed": [],
        "mismatches": [],
        "problems": [],
    }
    imported: set = set()
    for rep in range(spec["reps"]):
        dest = Path(spec["scratch"]) / f"op{rep}"
        dest.mkdir()
        gc.collect()
        before = set(sys.modules)
        wall, cpu = time.perf_counter_ns(), time.process_time_ns()
        result = operation(str(dest))
        cpu, wall = time.process_time_ns() - cpu, time.perf_counter_ns() - wall
        if rep == 0:
            out["peak_rss_bytes"] = peak_rss_bytes()
        imported |= set(sys.modules) - before
        out["wall_ns"].append(wall)
        out["cpu_ns"].append(cpu)
        evidence = None
        try:
            evidence = job.evidence(result, dest)
            out["mismatches"] = fp14_jobs.mismatches(spec["expected"], evidence)
        except Exception as error:
            if not _from_the_result(error, dest):
                raise
            out["mismatches"] = [_malformed(error)]
        if rep == 0 and evidence is not None:
            out["counts"] = evidence.get("counts")
            out["output_bytes"] = evidence.get("output_bytes")
            out["digest"] = fp14_jobs.digest(evidence["sections"])
        key = None if evidence is None else evidence.get("verified_key")
        if not out["mismatches"] and key is not None and key not in verified:
            out["problems"] = _verify_in_child(spec, side, dest, result)
            if not out["problems"]:
                verified.add(key)
        del result, evidence
        shutil.rmtree(dest)
        if out["mismatches"] or out["problems"]:
            out["status"] = "wrong"
            break
    out["imported_while_timed"] = sorted(imported)
    out["verified"] = sorted(verified)
    out["foreign"] = fp14_jobs.foreign_modules(side)
    if out["foreign"]:
        out["status"] = "wrong"
    out["origins"] = _origins()
    out["lifetime_peak_bytes"] = memory_cap.peak_footprint(os.getpid())
    return out


def expect(spec: dict) -> dict:
    return fp14_jobs.expect(
        fp14_jobs.JOBS[spec["job"]],
        spec["paths"],
        spec["meta"],
        Path(spec["expected_dir"]),
    )


def verify(spec: dict, side: str) -> dict:
    dest = Path(spec["dest"])
    try:
        problems = fp14_jobs.JOBS[spec["job"]].verify(
            side, spec["paths"], dest, Path(spec["expected_dir"]), spec["result"]
        )
    except Exception as error:
        if not _from_the_result(error, dest):
            raise
        problems = [_malformed(error)]
    return {"problems": problems}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--side", required=True, choices=("A", "B", "C"))
    parser.add_argument("--spec", required=True, type=Path)
    args = parser.parse_args(argv)
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    try:
        if spec["mode"] == "sample":
            answer = sample(spec, args.side)
        elif spec["mode"] == "expect":
            answer = expect(spec)
        else:
            answer = verify(spec, args.side)
    except MemoryVoid as void:
        answer = {"status": "memory", "error": str(void)}
    except Exception:  # noqa: BLE001 - the controller records every failure
        answer = {"status": "error", "error": traceback.format_exc()[-4000:]}
        if spec["mode"] != "sample":
            print(answer["error"], file=sys.stderr)
            return 1
    Path(spec["answer"]).write_text(json.dumps(answer), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
