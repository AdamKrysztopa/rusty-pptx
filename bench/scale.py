"""Resumable T32 scale and holdout campaign, invoked by the night launcher."""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from bench import fixtures, protocol
from bench.holdout_timing import FREEZE, LIBS, scripts, verify_release
from bench.receipts import block_schedule_problem, official_protocol_problems
from bench.run import REPO, environment

STEP_SECONDS = 105 * 60
START_LOAD = 1.5
STEP_LOAD_WAIT = 15 * 60


def points(smoke: bool = False) -> dict[str, tuple[int, ...]]:
    return {"W7": (10, 100)} if smoke else protocol.SCALE


def read_json(path: Path) -> dict:
    return json.loads(path.read_text())


def write_json(path: Path, data: dict) -> None:
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".t32-write-") as tmp:
        pending = Path(tmp) / path.name
        pending.write_text(json.dumps(data, indent=2) + "\n")
        pending.replace(path)


def wait_for_load() -> float:
    deadline = time.monotonic() + STEP_LOAD_WAIT
    while (load := os.getloadavg()[0]) >= START_LOAD:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"load stayed above the start limit ({load:.2f})")
        time.sleep(min(5, remaining))
    return load


def run_group(cmd: list, timeout: float, **kwargs) -> int:
    """Bound a process and its descendants and cancel the whole group on signals."""
    interrupted = 0

    def request_stop(signum, _frame):
        nonlocal interrupted
        interrupted = signum

    signals = (signal.SIGTERM, signal.SIGINT)
    old = {sig: signal.signal(sig, request_stop) for sig in signals}
    try:
        deadline = time.monotonic() + timeout
        proc = subprocess.Popen(cmd, start_new_session=True, **kwargs)
        try:
            while not interrupted and (remaining := deadline - time.monotonic()) > 0:
                try:
                    status = proc.wait(timeout=min(remaining, 0.25))
                except subprocess.TimeoutExpired:
                    continue
                if not interrupted:
                    return status
            if interrupted:
                raise SystemExit(128 + interrupted)
            raise subprocess.TimeoutExpired(cmd, timeout)
        finally:
            if interrupted or proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=5)
    finally:
        for sig, previous in old.items():
            signal.signal(sig, previous)


def run_step(
    root: Path,
    name: str,
    cmd: list[str],
    smoke: bool,
    *,
    reuse: bool = True,
    guard: Callable[[], float] | None = None,
) -> Path:
    step = root / name
    step.mkdir(exist_ok=True)
    done = step / "done.json"
    if reuse and done.exists():
        receipt = read_json(done)
        result = step / receipt["result"]
        if not result.is_file():
            raise ValueError(f"{done}: completed result is missing")
        print(f"Reusing {result}", flush=True)
        return result

    attempt = step / f"attempt-{len(list(step.glob('attempt-*'))) + 1:03}"
    attempt.mkdir()
    result = attempt / "result.json"
    start = time.monotonic()
    load = guard() if guard else os.getloadavg()[0] if smoke else wait_for_load()
    print(f"Starting {attempt} at load {load:.2f}", flush=True)
    command = [sys.executable, *cmd, str(result)]
    status = None
    try:
        with (attempt / "run.log").open("w") as log:
            status = run_group(
                command,
                STEP_SECONDS - (time.monotonic() - start),
                cwd=REPO,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
    finally:
        write_json(
            attempt / "step.json",
            {
                "command": command,
                "load1": load,
                "elapsed_seconds": time.monotonic() - start,
                "exit_status": status,
            },
        )
    if status or not result.is_file():
        raise RuntimeError(f"{name} stopped (exit {status}); see {attempt}")
    write_json(done, {"result": str(result.relative_to(step))})
    return result


def verified_fixture(name: str) -> dict:
    return fixtures.identity(name)


def samples(rec: dict, smoke: bool) -> tuple[list[float], list[float]]:
    planned = 1 if smoke else protocol.BLOCKS
    blocks = rec["blocks"]
    problem = block_schedule_problem(rec, planned)
    if problem:
        raise ValueError(problem)
    if not blocks or (not rec.get("truncated") and len(blocks) != planned):
        raise ValueError("incomplete point")
    if rec.get("truncated"):
        elapsed = rec.get("budget_elapsed_seconds")
        if (
            not isinstance(elapsed, (int, float))
            or not math.isfinite(elapsed)
            or elapsed < protocol.BLOCK_BUDGET_SECONDS
        ):
            raise ValueError("truncation lacks elapsed budget evidence")
    if rec.get("error") or rec.get("skipped") or rec["libs"] != dict(zip("AB", LIBS)):
        raise ValueError("point has failed or uses the wrong libraries")
    baseline, candidate = [], []
    for block in blocks:
        if block.get("void_reason") or not block.get("correct"):
            raise ValueError(f"void point at block {block['index']}")
        for side, values in (("A", baseline), ("B", candidate)):
            sample = block[side]
            if "imported_while_timed" not in sample:
                raise ValueError(
                    f"missing timed import evidence at block {block['index']} side {side}"
                )
            load = sample["load1"]
            wall = sample["wall"]
            reps = sample["reps"]
            if (
                load is None
                or not math.isfinite(load)
                or (not smoke and load > protocol.LOAD_CEILING)
                or wall < protocol.MIN_TIMED_SECONDS
                or type(reps) is not int
                or reps < 1
                or sample.get("short")
                or sample["imported_while_timed"] != []
                or not math.isfinite(wall)
            ):
                raise ValueError(
                    f"invalid sample at block {block['index']} side {side}"
                )
            values.append(wall / reps)
    return baseline, candidate


def fit(rows: dict[int, tuple[list[float], list[float]]], workload: str) -> list[dict]:
    """Log-log OLS on size medians, with jointly resampled A/B pairs at each size."""
    sizes = sorted(rows)
    logs = [math.log(n) for n in sizes]
    center = statistics.mean(logs)
    centered = [x - center for x in logs]
    variance = sum(x * x for x in centered)

    def exponents(medians: list[tuple[float, float]]) -> list[float]:
        return [
            sum(x * math.log(m[side]) for x, m in zip(centered, medians)) / variance
            for side in range(len(LIBS))
        ]

    medians = [tuple(map(statistics.median, rows[n])) for n in sizes]
    estimate = exponents(medians)
    rng = random.Random(f"{protocol.BOOTSTRAP_SEED}:T32:{workload}")
    resampled = []
    for _ in range(protocol.BOOTSTRAP_RESAMPLES):
        draws = []
        for n in sizes:
            base, cand = rows[n]
            indexes = rng.choices(range(len(base)), k=len(base))
            draws.append(
                (
                    statistics.median(base[i] for i in indexes),
                    statistics.median(cand[i] for i in indexes),
                )
            )
        resampled.append(exponents(draws))

    return [
        {
            "library": lib,
            "exponent": estimate[side],
            "95_percent_ci": [
                ordered[math.floor(protocol.ALPHA / 2 * len(ordered))],
                ordered[math.ceil((1 - protocol.ALPHA / 2) * len(ordered)) - 1],
            ],
            "points": [
                {
                    "size": n,
                    "median_seconds": medians[i][side],
                    "pairs": len(rows[n][side]),
                }
                for i, n in enumerate(sizes)
            ],
        }
        for side, (lib, ordered) in enumerate(zip(LIBS, map(sorted, zip(*resampled))))
    ]


def point_samples(
    step: Path, wid: str, size: int, smoke: bool
) -> tuple[list[float], list[float]]:
    result = completed_result(step)
    identity = read_json(step.parent / "campaign.json")
    if stable_environment(result["meta"]) != identity["environment"]:
        raise ValueError(f"{step}: receipt environment differs from the campaign")
    if wid in ("W2", "W3", "W7"):
        name = protocol.DECK_FOR_SIZE[size]
        fixture = result.get("fixture", {})
        if (
            fixture.get("fixture") != name
            or fixture.get("content_sha256") != protocol.FIXTURES[name].content_sha256
            or fixture != completed_result(step.parent / name)
        ):
            raise ValueError(f"{step}: receipt fixture differs from the campaign")
    if step.name.startswith("holdout-") and result.get("freeze") != FREEZE:
        raise ValueError(f"{step}: receipt holdout freeze differs from the campaign")
    if not smoke and (problems := official_protocol_problems(result["protocol"])):
        raise ValueError(problems)
    [rec] = result["runs"]
    if (rec["workload"], rec["size"]) != (wid, size):
        raise ValueError(f"{step}: receipt for wrong point")
    return samples(rec, smoke)


def fit_campaign(root: Path, out: Path, smoke: bool) -> None:
    fits = {}
    for wid, sizes in points(smoke).items():
        rows = {
            size: point_samples(root / f"{wid}-{size}", wid, size, smoke)
            for size in sizes
        }
        fits[wid] = fit(rows, wid)
    holdouts = {}
    for name in selected_holdouts(smoke):
        baseline, candidate = point_samples(root / f"holdout-{name}", name, 1, smoke)
        holdouts[name] = {
            "pairs": len(baseline),
            "median_seconds": dict(
                zip(LIBS, map(statistics.median, (baseline, candidate)))
            ),
            "paired_median_speedup": math.exp(
                statistics.median(math.log(a / b) for a, b in zip(baseline, candidate))
            ),
        }
    write_json(
        out,
        {
            "official": not smoke,
            "bootstrap_resamples": protocol.BOOTSTRAP_RESAMPLES,
            "bootstrap_seed": protocol.BOOTSTRAP_SEED,
            "confidence_level": 1 - protocol.ALPHA,
            "fits": fits,
            "holdouts": holdouts,
        },
    )


def completed_result(step: Path) -> dict:
    pointer = read_json(step / "done.json")["result"]
    result = (step / pointer).resolve()
    if step.resolve() not in result.parents:
        raise ValueError(f"{step}: receipt points outside its step")
    return read_json(result)


def stable_environment(meta: dict) -> dict:
    return {
        key: value
        for key, value in meta.items()
        if key
        not in {"timestamp", "loadavg", "python_executable", "dist_record_sha256"}
    }


def provenance(wheel: Path, smoke: bool) -> dict:
    expected = verify_release(wheel)
    return {
        "environment": stable_environment(environment(wheel)),
        "source_hash": expected,
        "official": not smoke,
        "scale": {wid: list(sizes) for wid, sizes in points(smoke).items()},
        "holdouts": selected_holdouts(smoke),
    }


def selected_holdouts(smoke: bool) -> list[str]:
    return ["quickstart_hello"] if smoke else list(scripts())


def campaign(
    root: Path,
    wheel: Path,
    smoke: bool,
    *,
    guard: Callable[[], float] | None = None,
) -> None:
    identity = provenance(wheel, smoke)
    plan = root / "campaign.json"
    if plan.exists():
        if read_json(plan) != identity:
            previous = read_json(plan)
            changes = sorted(
                key
                for key in identity.keys() | previous.keys()
                if identity.get(key) != previous.get(key)
            )
            if "environment" in changes:
                old_env, new_env = (
                    previous.get("environment", {}),
                    identity["environment"],
                )
                changes.extend(
                    key
                    for key in sorted(old_env.keys() | new_env.keys())
                    if old_env.get(key) != new_env.get(key)
                )
            raise ValueError(
                f"{plan}: resume requires the same benchmark inputs ({', '.join(changes)})"
            )
    else:
        write_json(plan, identity)

    for name in selected_holdouts(smoke):
        cmd = ["-m", "bench.holdout_timing", "--script", name, "--wheel", str(wheel)]
        if smoke:
            cmd.append("--smoke")
        run_step(root, f"holdout-{name}", [*cmd, "--out"], smoke, guard=guard)
        point_samples(root / f"holdout-{name}", name, 1, smoke)

    for wid, sizes in points(smoke).items():
        for size in sizes:
            if wid in ("W2", "W3", "W7"):
                name = protocol.DECK_FOR_SIZE[size]
                run_step(
                    root,
                    name,
                    ["-m", "bench.scale", "--fixture", name, "--out"],
                    smoke,
                    reuse=fixtures.path(name).exists(),
                    guard=guard,
                )
            settings = ["--blocks", "1", "--warmups", "0"] if smoke else ["--official"]
            if wid in ("W2", "W3", "W7"):
                settings.append("--record-fixture")
            run_step(
                root,
                f"{wid}-{size}",
                [
                    "-m",
                    "bench.run",
                    "--lib",
                    LIBS[0],
                    "--lib",
                    LIBS[1],
                    "--workload",
                    wid,
                    "--size",
                    str(size),
                    "--wheel",
                    str(wheel),
                    "--stop-on-void",
                    *settings,
                    "--out",
                ],
                smoke,
                guard=guard,
            )
            point_samples(root / f"{wid}-{size}", wid, size, smoke)

    cmd = ["-m", "bench.scale", "--fit", str(root)]
    if smoke:
        cmd.append("--smoke")
    result = run_step(root, "fit", [*cmd, "--out"], smoke, guard=guard, reuse=False)
    print(f"Scale exponent fit: {result}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--smoke", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--fit", type=Path)
    modes.add_argument("--fixture", choices=protocol.FIXTURES)
    args = parser.parse_args()
    if args.fixture:
        write_json(args.out, verified_fixture(args.fixture))
    elif args.fit:
        fit_campaign(args.fit, args.out, args.smoke)
    else:
        import fcntl

        if args.wheel is None:
            parser.error("--wheel is required for a campaign")
        root = args.out.resolve()
        root.mkdir(parents=True, exist_ok=True)
        with (root / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            campaign(root, args.wheel.resolve(), args.smoke)
    return 0


if __name__ == "__main__":
    sys.exit(main())
