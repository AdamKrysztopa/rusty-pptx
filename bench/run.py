"""Paired benchmark runner for docs/experiments.md.

    uv run python -m bench.run --lib pptx --out results.json                    # baseline, all points
    uv run python -m bench.run --lib pptx --lib rusty_pptx --headline --out r.json
    uv run python -m bench.run --lib pptx --workload W1 --size 200 --blocks 5 --out r.json

Each side of each block runs in a fresh subprocess (`--child`), which prints one JSON sample.
"""

from __future__ import annotations

import argparse
import csv
import ctypes
import gc
import hashlib
import importlib
import importlib.metadata
import io
import json
import math
import os
import pickle
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable

from bench import protocol
from bench.receipts import block_orders

REPO = Path(__file__).resolve().parent.parent
MAX_REPS = 1_000_000
METADATA_COMMAND_TIMEOUT = 10
PACKAGES = (
    "python-pptx",
    "rusty-pptx",
    "lxml",
    "Pillow",
    "XlsxWriter",
    "openpyxl",
    "et_xmlfile",
    "pyperf",
    "typing_extensions",
)

Runner = Callable[[str, str, int, int, str], dict]


def reps_for(per_op_seconds: float, min_timed: float) -> int:
    if per_op_seconds <= 0:
        return MAX_REPS
    return max(1, min(MAX_REPS, math.ceil(min_timed / per_op_seconds - 1e-9)))


def normalize_maxrss(raw: int, system: str) -> int:
    return raw if system == "Darwin" else raw * 1024


def peak_rss_bytes() -> int | None:
    if sys.platform == "win32":
        try:
            import psutil

            return int(psutil.Process().memory_info().peak_wset)
        except ImportError:
            return _windows_peak_working_set()
    import resource

    return normalize_maxrss(
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, platform.system()
    )


def _windows_peak_working_set() -> int | None:
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(counters)
    handle = ctypes.windll.kernel32.GetCurrentProcess()
    if not ctypes.windll.psapi.GetProcessMemoryInfo(
        handle, ctypes.byref(counters), counters.cb
    ):
        return None
    return int(counters.PeakWorkingSetSize)


class ChildFailure(RuntimeError):
    """A side of a block that did not produce a sample: crash, bad output or hang."""


class Skipped(RuntimeError):
    """A side whose library lacks a public name the workload needs; the workload is not run."""


def _evidence_mismatch(a: dict, b: dict) -> list[str]:
    return sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))


def _describe(e: BaseException) -> str:
    return f"{type(e).__name__}: {str(e)[:2000]}"


def run_workload(
    workload: str,
    size: int,
    libs: tuple[str, ...],
    runner: Runner,
    *,
    blocks: int = protocol.BLOCKS,
    warmups: int = protocol.WARMUPS,
    budget: float = protocol.BLOCK_BUDGET_SECONDS,
    min_blocks: int = protocol.MIN_BLOCKS,
    min_timed: float = protocol.MIN_TIMED_SECONDS,
    strict: Callable[[bytes, bytes], list] | None = None,
    strict_named: Callable[[str, bytes, bytes], list] | None = None,
    clock: Callable[[], float] = time.monotonic,
    log: Callable[[str], None] = lambda s: None,
    load: Callable[[], float] | None = None,
    max_load: float | None = None,
    load_wait: float = protocol.LOAD_WAIT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    stop_on_void: bool = False,
) -> dict:
    sides = dict(zip("AB", libs))
    record: dict = {
        "workload": workload,
        "size": size,
        "libs": sides,
        "reps": {},
        "blocks": [],
        "truncated": False,
        "timed_region_ok": True,
    }
    try:
        for side, lib in sides.items():
            cal = runner(lib, workload, size, protocol.CALIBRATION_REPS, "calibrate")
            walls = cal.get("rep_walls") or [cal["wall"] / cal["reps"]]
            record["reps"][side] = reps_for(
                statistics.median(walls), min_timed * protocol.CALIBRATION_MARGIN
            )
        for _ in range(warmups):
            for side, lib in sides.items():
                runner(lib, workload, size, record["reps"][side], "warmup")
    except Skipped as e:
        record["skipped"] = f"{lib}: {e}"
        log(f"{workload} {size} skipped, {record['skipped']}")
        return record
    except Exception as e:  # noqa: BLE001 - recorded; the workload is INVALID
        record["error"] = f"calibrate/warm-up: {_describe(e)}"
        log(f"{workload} {size} {record['error']}")
        return record

    reference: dict[str, bytes] = {}
    reference_evidence: dict | None = None
    compared: dict[tuple[str, str, str], list] = {}
    paired = len(sides) == 2
    orders = block_orders(blocks, f"{workload}:{size}") if paired else ["A"] * blocks
    start = clock()
    waiting = 0.0
    for i, order in enumerate(orders):
        block: dict = {"index": i, "order": order}
        for side in order:
            load1 = load() if load is not None else None
            if max_load is not None and load1 is not None and load1 > max_load:
                wait_start = clock()
                delay = load_wait
                while load1 > max_load and delay > 0:
                    sleep(min(5.0, delay))
                    load1 = load()
                    delay = load_wait - (clock() - wait_start)
                waiting += clock() - wait_start
                if load1 > max_load:
                    block[side] = {"load1": load1, "started_above_ceiling": True}
                    block["over_load"] = True
                    block["void_reason"] = f"side {side}: load wait timed out"
                    break
            try:
                sample = runner(
                    sides[side], workload, size, record["reps"][side], f"block{i}"
                )
                sample["short"] = sample["wall"] < min_timed
                record["timed_region_ok"] &= not sample["short"]
            except Exception as e:  # noqa: BLE001 - recorded; the block is INVALID
                sample = {"failed": _describe(e)}
            sample["load1"] = load1
            block[side] = sample
        if block.get("over_load"):
            for side in order:
                block.get(side, {}).pop("outputs", None)
            record["blocks"].append(block)
            log(
                f"{workload} {size} block {i + 1}/{blocks} void: {block['void_reason']}"
            )
            break
        failed = [s for s in sides if "failed" in block[s]]
        outs = {s: block[s].pop("outputs", {}) for s in sides if s not in failed}
        mismatch: list[str] = []
        pairs: dict[str, tuple] = {}
        if failed:
            mismatch = [f"side {s} failed" for s in failed]
        elif paired:
            mismatch = _evidence_mismatch(
                block["A"]["evidence"], block["B"]["evidence"]
            )
            pairs = {
                n: (outs["A"].get(n), outs["B"].get(n))
                for n in outs["A"].keys() | outs["B"].keys()
            }
        else:
            if reference_evidence is None:
                reference_evidence, reference = block["A"]["evidence"], outs["A"]
            mismatch = _evidence_mismatch(reference_evidence, block["A"]["evidence"])
            pairs = {
                n: (reference.get(n), outs["A"].get(n))
                for n in reference.keys() | outs["A"].keys()
            }
        diffs = {}
        if strict is not None or strict_named is not None:
            for name, (a, b) in sorted(pairs.items()):
                if a is None or b is None:
                    diffs[name] = ["missing on one side"]
                    continue
                key = (name if strict_named else "", _content_key(a), _content_key(b))
                if key not in compared:
                    try:
                        found = (
                            strict_named(name, a, b) if strict_named else strict(a, b)
                        )
                        compared[key] = [str(d) for d in found][:20]
                    except Exception as e:  # noqa: BLE001 - malformed outputs void the block
                        compared[key] = [_describe(e)]
                if compared[key]:
                    diffs[name] = compared[key]
        block["correct"] = not mismatch and not diffs
        if mismatch:
            block["mismatch"] = mismatch
        if diffs:
            block["strict"] = diffs
        record["blocks"].append(block)
        log(
            f"{workload} {size} block {i + 1}/{blocks} {order} correct={block['correct']}"
        )
        if stop_on_void:
            if not block["correct"]:
                block["void_reason"] = "correctness or child failure"
            elif any(block[s]["short"] for s in sides):
                block["void_reason"] = "timed region below the minimum"
            elif any(block[s].get("imported_while_timed") for s in sides):
                block["void_reason"] = "imports inside timed region"
            if "void_reason" in block:
                log(
                    f"{workload} {size} block {i + 1}/{blocks} void: {block['void_reason']}"
                )
                break
        record["budget_elapsed_seconds"] = clock() - start - waiting
        if (
            record["budget_elapsed_seconds"] >= budget
            and i + 1 >= min_blocks
            and i + 1 < blocks
        ):
            record["truncated"] = True
            break
    return record


def _content_key(data: bytes) -> str:
    from bench.fixtures import content_digest

    try:
        return content_digest(data)
    except Exception:  # noqa: BLE001 - unreadable output is still compared by raw bytes
        return hashlib.sha256(data).hexdigest()


def _load1() -> float | None:
    return os.getloadavg()[0] if hasattr(os, "getloadavg") else None


def strict_compare(a: bytes, b: bytes) -> list:
    sys.path.insert(0, str(REPO / "tests"))
    import zipfile

    from oracle.canon import compare

    def workbooks(data: bytes) -> set[str]:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return {n for n in z.namelist() if n.endswith(".xlsx")}

    return compare(a, b, generated_workbooks=frozenset(workbooks(a) | workbooks(b)))


def child(lib: str, workload: str, size: int, reps: int, out_dir: str | None) -> dict:
    from bench.workloads import missing_member

    try:
        return _measure(lib, workload, size, reps, out_dir)
    except AttributeError as e:
        missing = missing_member(e, lib)
        if missing is None:
            raise
        raise missing from e


def library_origin(m) -> str:
    lib = m.__name__
    origin = Path(m.__file__).resolve()
    dist = "python-pptx" if lib == "pptx" else lib.replace("_", "-")
    installed = importlib.metadata.distribution(dist).locate_file(f"{lib}/__init__.py")
    if "site-packages" not in origin.parts or origin != installed.resolve():
        raise ChildFailure(f"{lib} imported from {origin}, not the installed {dist}")
    return str(origin)


def _measure(
    lib: str, workload: str, size: int, reps: int, out_dir: str | None
) -> dict:
    t0 = time.perf_counter()
    m = importlib.import_module(lib)
    import_seconds = time.perf_counter() - t0
    rss_after_import = peak_rss_bytes()
    from bench.workloads import WORKLOADS

    wl = WORKLOADS[workload]
    warm_state = wl.prepare(m, size)
    t0 = time.perf_counter()
    wl.op(m, warm_state)
    warm_seconds = time.perf_counter() - t0
    del warm_state
    wall = cpu = 0.0
    rep_walls: list[float] = []
    evidence, outputs, keys = {}, {}, {}
    timed_imports: set[str] = set()

    def check_result(rep, result):
        nonlocal evidence, outputs, keys
        current = wl.evidence(m, result)
        saved = wl.outputs(result)
        if rep == 0:
            evidence, outputs = current, saved
            keys = {name: _content_key(data) for name, data in saved.items()}
            return
        differences = _evidence_mismatch(evidence, current)
        for name in sorted(outputs.keys() | saved.keys()):
            if (
                name not in outputs
                or name not in saved
                or (
                    keys[name] != _content_key(saved[name])
                    and strict_compare(outputs[name], saved[name])
                )
            ):
                differences.append(name)
        if differences:
            raise ChildFailure(
                f"repetition {rep + 1} correctness differs: {', '.join(differences)}"
            )

    with ExitStack() as stack:
        # Stash plain results without keeping prior bytes live or reopening decks
        # before measuring the block's peak. Live objects need immediate evidence.
        spool = (
            stack.enter_context(tempfile.TemporaryFile())
            if wl.defer_evidence and reps > 1
            else None
        )
        for rep in range(reps):
            state = wl.prepare(m, size)
            gc.collect()
            modules_before = set(sys.modules)
            c0, w0 = time.process_time(), time.perf_counter()
            result = wl.op(m, state)
            w1, c1 = time.perf_counter(), time.process_time()
            timed_imports.update(sys.modules.keys() - modules_before)
            wall += w1 - w0
            cpu += c1 - c0
            if rep < 16:
                rep_walls.append(w1 - w0)
            # Movie blob reads can allocate large buffers. For this ungated
            # diagnostic, take the peak before the first verification.
            if (workload == "W7-media-open" and rep == 0) or (
                workload != "W7-media-open" and rep == reps - 1
            ):
                peak = peak_rss_bytes()
            if spool is None:
                check_result(rep, result)
            else:
                pickle.dump(result, spool, protocol=5)
            del state, result
        if spool is not None:
            spool.seek(0)
            for rep in range(reps):
                check_result(rep, pickle.load(spool))
    paths = {}
    if out_dir:
        for name, data in outputs.items():
            p = Path(out_dir) / name
            p.write_bytes(data)
            paths[name] = str(p)
    return {
        "wall": wall,
        "cpu": cpu,
        "reps": reps,
        "rep_walls": rep_walls,
        "warm_op_seconds": warm_seconds,
        "imported_while_timed": sorted(timed_imports),
        "peak_rss": peak,
        "rss_after_import": rss_after_import,
        "import_seconds": import_seconds,
        "output_bytes": sum(len(d) for d in outputs.values()) if outputs else None,
        "evidence": evidence,
        "output_paths": paths,
        "module_file": library_origin(m)
        if lib in {"pptx", "rusty_pptx"}
        else getattr(m, "__file__", None),
    }


def _w0_sample(python: str, lib: str, reps: int) -> dict:
    code = f"import {lib}; {lib}.Presentation()"
    wall = cpu = 0.0
    peak = 0
    rep_walls = []
    for _ in range(reps):
        t0 = time.perf_counter()
        proc = subprocess.Popen([python, "-I", "-c", code])
        if hasattr(os, "wait4"):
            _, status, ru = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
            cpu += ru.ru_utime + ru.ru_stime
            peak = max(peak, normalize_maxrss(ru.ru_maxrss, platform.system()))
        else:
            proc.wait()
        rep_walls.append(time.perf_counter() - t0)
        wall += rep_walls[-1]
        if proc.returncode:
            raise ChildFailure(f"W0 child exited {proc.returncode} for {lib}")
    return {
        "wall": wall,
        "cpu": cpu if hasattr(os, "wait4") else None,
        "reps": reps,
        "rep_walls": rep_walls[:16],
        "peak_rss": peak or None,
        "output_bytes": None,
        "evidence": {},
        "outputs": {},
    }


def subprocess_runner(
    python: str, tmp: Path, timeout: float = protocol.CHILD_TIMEOUT_SECONDS
) -> Runner:
    from bench.workloads import MEDIA_POINTS, build_media_deck

    def runner(lib: str, workload: str, size: int, reps: int, tag: str) -> dict:
        if workload == "W0":
            return _w0_sample(python, lib, reps)
        out_dir = tmp / f"{lib}-{workload}-{size}-{tag}"
        out_dir.mkdir(parents=True, exist_ok=True)
        env = None
        if workload in MEDIA_POINTS:
            deck = tmp / "movies.pptx"
            if not deck.exists():
                build_media_deck(deck)
            env = {
                **os.environ,
                "RUSTY_PPTX_BENCH_MEDIA_DECK": str(deck),
                "RUSTY_PPTX_BENCH_MEDIA_OUTPUT": str(out_dir / "media-save.pptx"),
            }
        cmd = [
            python,
            "-m",
            "bench.run",
            "--child",
            "--lib",
            lib,
            "--workload",
            workload,
            "--size",
            str(size),
            "--reps",
            str(reps),
            "--out-dir",
            str(out_dir),
        ]
        try:
            proc = subprocess.run(
                cmd,
                cwd=REPO,
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as e:
            raise ChildFailure(f"hang: no result after {timeout:g} s") from e
        if proc.returncode:
            raise ChildFailure(f"exit {proc.returncode}: {proc.stderr[-2000:]}")
        try:
            sample = json.loads(proc.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError) as e:
            raise ChildFailure(f"no JSON sample: {proc.stdout[-500:]!r}") from e
        if "skipped" in sample:
            raise Skipped(sample["skipped"])
        origin = sample.get("module_file") or ""
        if "site-packages" not in Path(origin).parts:
            raise ChildFailure(f"{lib} imported from {origin}, not an installed wheel")
        sample["outputs"] = {
            n: Path(p).read_bytes() for n, p in sample.pop("output_paths").items()
        }
        shutil.rmtree(out_dir, ignore_errors=True)
        return sample

    return runner


def _cmd(*args: str) -> str | None:
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            check=True,
            timeout=METADATA_COMMAND_TIMEOUT,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None


def _cpu_model() -> str:
    if sys.platform == "darwin":
        return _cmd("sysctl", "-n", "machdep.cpu.brand_string") or platform.processor()
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor()


def _memory_bytes() -> int | None:
    if sys.platform == "darwin":
        v = _cmd("sysctl", "-n", "hw.memsize")
        return int(v) if v else None
    if hasattr(os, "sysconf") and "SC_PHYS_PAGES" in os.sysconf_names:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    return None


def _power() -> str | None:
    if sys.platform == "darwin":
        out = _cmd("pmset", "-g", "batt")
        return out.splitlines()[0] if out else None
    p = Path("/sys/class/power_supply/AC/online")
    return f"AC online={p.read_text().strip()}" if p.exists() else None


def _governor() -> str | None:
    p = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    if p.exists():
        return p.read_text().strip()
    if sys.platform == "darwin":
        out = _cmd("pmset", "-g")
        if out:
            modes = [
                ln.strip()
                for ln in out.splitlines()
                if "powermode" in ln or "lowpowermode" in ln
            ]
            return "; ".join(modes) or None
    return None


def _record_path(dist: str) -> Path | None:
    try:
        files = importlib.metadata.distribution(dist).files or []
    except importlib.metadata.PackageNotFoundError:
        return None
    return next((Path(f.locate()) for f in files if f.name == "RECORD"), None)


def _record_sha(dist: str) -> str | None:
    record = _record_path(dist)
    return hashlib.sha256(record.read_bytes()).hexdigest() if record else None


def _runtime_record_sha(record: Path) -> str:
    with record.open(newline="", encoding="utf-8") as stream:
        entries = []
        for name, digest, size in csv.reader(stream):
            path = PurePosixPath(name)
            if (
                path.is_absolute()
                or ".." in path.parts
                or path.parts[0].endswith(".dist-info")
            ):
                continue
            entries.append((name, digest, size))
    return hashlib.sha256(json.dumps(sorted(entries)).encode()).hexdigest()


def environment(wheel: Path | None = None) -> dict:
    packages = {}
    record_sha = {}
    runtime_record_sha = {}
    for dist in PACKAGES:
        try:
            packages[dist] = importlib.metadata.version(dist)
            if record := _record_path(dist):
                record_sha[dist] = hashlib.sha256(record.read_bytes()).hexdigest()
                runtime_record_sha[dist] = _runtime_record_sha(record)
        except importlib.metadata.PackageNotFoundError:
            pass
    lock = REPO / "uv.lock"
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": _cmd("git", "-C", str(REPO), "rev-parse", "HEAD"),
        "cpu": _cpu_model(),
        "cpu_count": os.cpu_count(),
        "memory_bytes": _memory_bytes(),
        "os": platform.platform(),
        "machine": platform.machine(),
        "python": sys.version.split()[0],
        "python_build": f"{platform.python_implementation()} {' '.join(platform.python_build())}",
        "python_executable": sys.executable,
        "gil_enabled": getattr(sys, "_is_gil_enabled", lambda: True)(),
        "power": _power(),
        "governor": _governor(),
        "loadavg": os.getloadavg() if hasattr(os, "getloadavg") else None,
        "packages": packages,
        "dist_record_sha256": record_sha,
        "dist_runtime_record_sha256": runtime_record_sha,
        "uv_lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest()
        if lock.exists()
        else None,
        "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()
        if wheel
        else None,
    }


def points(
    headline_only: bool, workloads: list[str] | None, size: int | None
) -> list[tuple[str, int]]:
    from bench.workloads import MEDIA_POINTS

    headline_sizes = {
        **protocol.HEADLINE,
        "W2-lite": protocol.HEADLINE["W2"],
        **MEDIA_POINTS,
    }
    ids = workloads or list(protocol.HEADLINE)
    out = []
    for wid in ids:
        if size is not None:
            out.append((wid, size))
        elif headline_only or wid not in protocol.SCALE:
            out.append((wid, headline_sizes[wid]))
        else:
            sizes = set(protocol.SCALE[wid])
            if wid in ("W1", "W4"):
                sizes.add(protocol.HEADLINE[wid])
            out.extend((wid, s) for s in sorted(sizes))
    return out


def pyperf_w6(wid: str, lib: str) -> int:
    """W6 diagnostic: `python -m bench.run --pyperf W6r-plain pptx --rigorous -o out.json`.

    Times one attribute access per loop with pyperf; not part of any gate.
    """
    import pyperf

    from bench.workloads import WORKLOADS

    m = importlib.import_module(lib)
    library_origin(m)
    _, shape, _ = WORKLOADS[wid].prepare(m, 1)

    def read(loops: int) -> float:
        t0 = time.perf_counter()
        for _ in range(loops):
            _ = shape.left
        return time.perf_counter() - t0

    def write(loops: int) -> float:
        t0 = time.perf_counter()
        for i in range(loops):
            shape.name = "even" if i % 2 == 0 else "odd"
        return time.perf_counter() - t0

    runner = pyperf.Runner(program_args=("-m", "bench.run", "--pyperf", wid, lib))
    runner.metadata["workload"] = wid
    runner.metadata["library"] = lib
    runner.metadata["benchmark_git_commit"] = _cmd(
        "git", "-C", str(REPO), "rev-parse", "HEAD"
    )
    dist = "python-pptx" if lib == "pptx" else "rusty-pptx"
    runner.metadata["library_record_sha256"] = _record_sha(dist)
    runner.bench_time_func(f"{wid} {lib}", write if wid == "W6w" else read)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--pyperf"]:
        wid, lib = argv[1], argv[2]
        sys.argv = [sys.argv[0], *argv[3:]]
        return pyperf_w6(wid, lib)
    ap = argparse.ArgumentParser()
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--lib", action="append", required=True)
    ap.add_argument("--workload", action="append")
    ap.add_argument("--size", type=int)
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--out-dir")
    ap.add_argument("--headline", action="store_true")
    ap.add_argument("--blocks", type=int, default=protocol.BLOCKS)
    ap.add_argument("--warmups", type=int, default=protocol.WARMUPS)
    ap.add_argument("--budget", type=float, default=protocol.BLOCK_BUDGET_SECONDS)
    ap.add_argument("--wheel", type=Path)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--out", type=Path)
    ap.add_argument(
        "--official",
        action="store_true",
        help=f"wait before each side until the 1-min load is <= {protocol.LOAD_CEILING}",
    )
    ap.add_argument("--max-load", type=float)
    ap.add_argument("--record-fixture", action="store_true")
    ap.add_argument(
        "--stop-on-void",
        action="store_true",
        help="stop and exit 1 after the first void block or invalid workload",
    )
    args = ap.parse_args(argv)
    if args.reps <= 0:
        ap.error("--reps must be positive")
    if args.child:
        from bench.workloads import MissingApi

        try:
            sample = child(
                args.lib[0], args.workload[0], args.size, args.reps, args.out_dir
            )
        except MissingApi as e:
            sample = {"skipped": f"missing API: {e.api}"}
        print(json.dumps(sample))
        return 0
    if len(args.lib) > 2:
        ap.error("at most two libraries: baseline first, candidate second")
    python = shutil.which(args.python) or args.python
    if os.path.abspath(python) != os.path.abspath(sys.executable):
        # Keep the controller, fixture generation, metadata, and workers on one
        # interpreter. Resolve the delegated interpreter's executable in that process.
        return subprocess.call(
            [
                python,
                "-c",
                (
                    "import sys; sys.path.insert(0, sys.argv[1]); from bench.run import main; "
                    "sys.exit(main([*sys.argv[2:], '--python', sys.executable]))"
                ),
                str(REPO),
                *argv,
            ]
        )
    with ExitStack() as stack:
        output = None
        if args.out:
            try:
                output = stack.enter_context(args.out.open("x", encoding="utf-8"))
            except FileExistsError:
                ap.error(
                    f"refusing to overwrite benchmark evidence: {args.out}; choose a new --out"
                )
        data = {
            "meta": environment(args.wheel),
            "protocol": {
                "blocks": args.blocks,
                "warmups": args.warmups,
                "budget_seconds": args.budget,
                "min_timed_seconds": protocol.MIN_TIMED_SECONDS,
                "order_seed": protocol.ORDER_SEED,
                "calibration_reps": protocol.CALIBRATION_REPS,
                "calibration_margin": protocol.CALIBRATION_MARGIN,
                "child_timeout_seconds": protocol.CHILD_TIMEOUT_SECONDS,
                "evidence_per_repetition": True,
                "official": args.official,
                "max_load": protocol.LOAD_CEILING if args.official else args.max_load,
            },
            "runs": [],
        }

        def log(s: str) -> None:
            print(s, file=sys.stderr, flush=True)

        tmp = stack.enter_context(
            tempfile.TemporaryDirectory(prefix="rusty-pptx-bench-")
        )
        runner = subprocess_runner(args.python, Path(tmp))
        selected = points(args.headline, args.workload, args.size)
        if args.record_fixture:
            from bench.fixtures import identity

            if len(selected) != 1 or selected[0][0] not in ("W2", "W3", "W7"):
                ap.error("--record-fixture requires one W2/W3/W7 point")
            data["fixture"] = identity(protocol.DECK_FOR_SIZE[selected[0][1]])
        for wid, size in selected:
            t0 = time.monotonic()
            rec = run_workload(
                wid,
                size,
                tuple(args.lib),
                runner,
                blocks=args.blocks,
                warmups=args.warmups,
                budget=args.budget,
                strict=strict_compare,
                log=log,
                load=_load1,
                max_load=protocol.LOAD_CEILING if args.official else args.max_load,
                stop_on_void=args.stop_on_void,
            )
            rec["elapsed_seconds"] = time.monotonic() - t0
            data["runs"].append(rec)
            if output is not None:
                output.seek(0)
                output.write(json.dumps(data, indent=1))
                output.truncate()
                output.flush()
            if args.stop_on_void and (
                rec.get("error")
                or rec.get("skipped")
                or any("void_reason" in b for b in rec["blocks"])
            ):
                if output is None:
                    print(json.dumps(data, indent=1))
                return 1
    if not args.out:
        print(json.dumps(data, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
