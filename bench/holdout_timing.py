"""Diagnostic equality and paired timings for the frozen holdout scripts."""

from __future__ import annotations

import argparse
import gc
import hashlib
import importlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from bench import protocol
from bench.holdout import runner
from bench.receipts import OFFICIAL_SETTINGS
from bench.run import (
    REPO,
    ChildFailure,
    _load1,
    environment,
    library_origin,
    peak_rss_bytes,
    run_workload,
)
from tests.oracle.harness import source_hash

HOLDOUT = REPO / "bench" / "holdout"
FREEZE = "f753b7e121d7f12f370f381d7a6fe73e335dbeb6cd3957fb10b529ce0246e2d1"
LIBS = ("pptx", "rusty_pptx")
DECK_EXTENSIONS = {".pptx", ".pptm"}
T31_WHEEL_SHA256 = "462dc6a17acfcfcaac25f384f75c95c4830ccc728c16192d207c9d453cc4fb0e"

# Counts of consecutive SheetN members created by each frozen script. The other
# six members of replaced_repeatedly.pptx come straight from the input deck.
GENERATED_SHEETS = {
    "replaced_basic.pptx": 7,
    "replaced_types.pptx": 31,
    "replaced_repeatedly.pptx": 1,
    "charts_column.pptx": 1,
    "charts_cookbook.pptx": 5,
    "population_objects.pptx": 2,
}


def verify_release(wheel: Path) -> str:
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != T31_WHEEL_SHA256:
        raise ValueError("the supplied archive is not the pinned T31 release wheel")
    import pptx
    import rusty_pptx
    from rusty_pptx import _native

    for lib in (pptx, rusty_pptx):
        library_origin(lib)
    expected = source_hash(timeout=10)
    if (
        _native.__source_hash__ != expected
        or _native.__test_hooks__
        or _native.__build_opt_level__ != "3"
    ):
        raise ValueError(
            "the installed wheel must match this checkout and be a release build"
        )
    origin = Path(_native.__file__).resolve()
    if (
        origin.parent != Path(rusty_pptx.__file__).resolve().parent
        or Path(sys.prefix) not in origin.parents
    ):
        raise ValueError(f"native module outside the measurement environment: {origin}")
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.startswith("rusty_pptx/") and not name.endswith("/"):
                installed = origin.parent.parent / name
                if not installed.is_file() or installed.read_bytes() != archive.read(
                    name
                ):
                    raise ValueError(
                        f"installed file differs from the T31 wheel: {name}"
                    )
    if (
        not getattr(sys, "_is_gil_enabled", lambda: True)()
        or pptx.__version__ != "1.0.2"
    ):
        raise ValueError(
            "the protocol requires GIL-enabled Python and python-pptx 1.0.2"
        )
    return expected


def scripts() -> dict[str, Path]:
    manifest = (HOLDOUT / "MANIFEST.sha256").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != FREEZE:
        raise ValueError("the holdout manifest differs from the preregistered freeze")
    found = {}
    for line in manifest.decode().splitlines():
        digest, name = line.split(maxsplit=1)
        path = HOLDOUT / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"{name} differs from the preregistered freeze")
        if path.suffix == ".py" and path.stem not in ("__init__", "runner"):
            found[path.stem] = path
    return found


def diagnostic(out: Path, wheel: Path) -> int:
    verify_release(wheel)
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = {"meta": environment(wheel), "freeze": FREEZE, "scripts": {}}
    for name, script in scripts().items():
        runs = {}
        row = report["scripts"][name] = {}
        for lib in LIBS:
            sample = row[lib] = {"load1": _load1()}
            try:
                result = runner.run_script(script, lib, out / name / lib)
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                sample["error"] = str(e)
                continue
            sample.update(
                seconds=result.seconds,
                outputs={
                    p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in result.outputs
                    if p.is_file()
                },
            )
            if any(p.suffix in DECK_EXTENSIONS for p in result.outputs):
                runs[lib] = result
        if len(runs) == 2:
            baseline, candidate = (
                {p.name: p for p in runs[lib].outputs} for lib in LIBS
            )
            differences = {}
            for output in sorted(baseline.keys() | candidate.keys()):
                a, b = baseline.get(output), candidate.get(output)
                if a is None or b is None or not a.is_file() or not b.is_file():
                    differences[output] = ["output missing on one side"]
                elif diffs := compare_output(output, a.read_bytes(), b.read_bytes()):
                    differences[output] = list(map(str, diffs))
            row["differences"] = differences
        row["strict_equal"] = row.get("differences") == {}
    (out / "diagnostic.json").write_text(json.dumps(report, indent=2) + "\n")
    return int(any(not row["strict_equal"] for row in report["scripts"].values()))


def compare_output(name: str, a: bytes, b: bytes) -> list:
    if Path(name).suffix in DECK_EXTENSIONS:
        from tests.oracle.canon import compare

        generated = frozenset(
            f"ppt/embeddings/Microsoft_Excel_Sheet{i}.xlsx"
            for i in range(1, GENERATED_SHEETS.get(name, 0) + 1)
        )
        return compare(a, b, generated_workbooks=generated)
    return [] if a == b else ["bytes differ"]


def child(name: str, lib: str, reps: int, root: Path) -> dict:
    load1 = _load1()
    start = time.perf_counter()
    module = importlib.import_module(lib)
    import_seconds = time.perf_counter() - start
    rss_after_import = peak_rss_bytes()
    origin = library_origin(module)

    spec = importlib.util.spec_from_file_location("holdout_script", scripts()[name])
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    fixtures = runner.fixtures()
    warm = root / "warm"
    warm.mkdir()
    script.main(module, warm, fixtures)

    wall, cpu = [], 0.0
    timed_imports: set[str] = set()
    paths = []
    for rep in range(reps):
        out = root / str(rep)
        out.mkdir()
        gc.collect()
        before = set(sys.modules)
        c0, w0 = time.process_time(), time.perf_counter()
        produced = script.main(module, out, fixtures)
        w1, c1 = time.perf_counter(), time.process_time()
        wall.append(w1 - w0)
        cpu += c1 - c0
        timed_imports.update(sys.modules.keys() - before)
        paths.append([Path(p) for p in produced])
    peak_rss = peak_rss_bytes()
    reference = {}
    for rep, produced in enumerate(paths):
        if any(p.parent != root / str(rep) or not p.is_file() for p in produced):
            raise ChildFailure(f"{name} repetition {rep + 1}: invalid output path")
        if not any(p.suffix in DECK_EXTENSIONS for p in produced):
            raise ChildFailure(f"{name} repetition {rep + 1}: no saved deck")
        current = {p.name: p.read_bytes() for p in produced}
        for output, data in current.items():
            if Path(output).suffix in DECK_EXTENSIONS:
                try:
                    with zipfile.ZipFile(io.BytesIO(data)) as deck:
                        deck.getinfo("[Content_Types].xml")
                        deck.getinfo("_rels/.rels")
                except (zipfile.BadZipFile, KeyError) as error:
                    raise ChildFailure(
                        f"{name} repetition {rep + 1}: invalid deck {output}"
                    ) from error
        if rep == 0:
            reference = current
        elif reference.keys() != current.keys() or any(
            reference[n] != data and compare_output(n, reference[n], data)
            for n, data in current.items()
        ):
            raise ChildFailure(f"{name} repetition {rep + 1}: outputs differ")

    return {
        "wall": sum(wall),
        "rep_walls": wall,
        "cpu": cpu,
        "reps": reps,
        "peak_rss": peak_rss,
        "rss_after_import": rss_after_import,
        "import_seconds": import_seconds,
        "module_file": origin,
        "imported_while_timed": sorted(timed_imports),
        "output_bytes": sum(map(len, reference.values())),
        "evidence": {"files": sorted(reference)},
        "output_paths": {p.name: str(p) for p in paths[0]},
        "child_load1": load1,
    }


def paired(name: str, out: Path, wheel: Path, *, smoke: bool = False) -> int:
    def run_side(lib: str, name: str, _size: int, reps: int, _tag: str) -> dict:
        with tempfile.TemporaryDirectory(prefix="holdout-") as tmp:
            done = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    (
                        "import json,sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
                        "from bench.holdout_timing import child; "
                        "print(json.dumps(child(sys.argv[2],sys.argv[3],int(sys.argv[4]),Path(sys.argv[5]))))"
                    ),
                    str(REPO),
                    name,
                    lib,
                    str(reps),
                    tmp,
                ],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=protocol.CHILD_TIMEOUT_SECONDS,
                check=False,
            )
            if done.returncode:
                raise ChildFailure(done.stderr[-4000:])
            sample = json.loads(done.stdout.splitlines()[-1])
            sample["outputs"] = {
                n: Path(p).read_bytes() for n, p in sample.pop("output_paths").items()
            }
            return sample

    if name not in scripts():
        raise ValueError(f"unknown frozen holdout {name}")
    verify_release(wheel)
    meta = environment(wheel)
    record = run_workload(
        name,
        1,
        LIBS,
        run_side,
        blocks=1 if smoke else protocol.BLOCKS,
        warmups=0 if smoke else protocol.WARMUPS,
        strict_named=compare_output,
        load=_load1,
        max_load=None if smoke else protocol.LOAD_CEILING,
        stop_on_void=True,
        log=lambda message: print(message, flush=True),
    )
    settings = dict(OFFICIAL_SETTINGS)
    if smoke:
        settings.update(official=False, blocks=1, warmups=0, max_load=None)
    report = {"meta": meta, "freeze": FREEZE, "protocol": settings, "runs": [record]}
    with out.open("x") as stream:
        json.dump(report, stream, indent=2)
    return int(
        bool(
            record.get("error")
            or record.get("skipped")
            or any(b.get("void_reason") for b in record["blocks"])
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--script", choices=scripts())
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    if args.script:
        return paired(args.script, args.out, args.wheel, smoke=args.smoke)
    return diagnostic(args.out, args.wheel)


if __name__ == "__main__":
    sys.exit(main())
