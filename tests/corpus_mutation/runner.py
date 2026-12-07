"""Run a seeded damaged corpus, stopping to minimize the first discrepancy.

uv run python -m tests.corpus_mutation.runner --count 10000 --seed 33 --out target/t33-corpus

Each case runs the oracle's worker in the oracle environment and the candidate's in the
candidate environment (`scripts/oracle_envs.py` makes both), one process per side, so neither
side can lend the other an answer and one side's hang costs only that side. A run that finishes
inside its budget leaves `receipt.json`; `python -m tests.corpus_mutation.outcomes
--require-clean` is what accepts it.
"""

import argparse
import collections
import io
import json
import pathlib
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile

from tests import child_watch
from tests.oracle.canon import compare
from tests.oracle.harness import HarnessError, default_python, source_hash

from .mutations import KINDS, mutate
from .outcomes import classify
from .worker import LEVELS

ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKER = ROOT / "tests/corpus_mutation/worker.py"
CORPUS = ROOT / "tests/corpus/upstream"
BASES = (
    "minimal.pptx",
    "sld-notes.pptx",
    "tbl-cell.pptx",
    "shp-groupshape.pptx",
    "txt-text.pptx",
    "test-image-jpg-mime.pptx",
    "cht-charts.pptx",
    "shp-picture.pptx",
)
SIDES = ("oracle", "candidate")
OK_OUTCOMES = {"opened+saved equal", "same exception"}
CASE_TIMEOUT = 10
MAX_SECONDS = 1800
MEMORY_LIMIT = 2 * 1024**3
"""The most a side's process may have held at any moment, as its own peak reports it."""
CONTENT_TYPES = "[Content_Types].xml"


def minimize(data, reproduces):
    granularity = 2
    while data:
        size = (len(data) + granularity - 1) // granularity
        for start in range(0, len(data), size):
            shorter = data[:start] + data[start + size :]
            if reproduces(shorter):
                data = shorter
                granularity = max(2, granularity - 1)
                break
        else:
            if granularity >= len(data):
                break
            granularity = min(len(data), granularity * 2)
    return data


def content_types(blob: bytes):
    """The declared entries of `[Content_Types].xml` and how often each is declared; the
    canonical comparison looks only at the type each present member ends up with."""
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            root = ET.fromstring(archive.read(CONTENT_TYPES))
    except (KeyError, zipfile.BadZipFile, ET.ParseError):
        return None
    rows = [
        (
            element.tag.rpartition("}")[2],
            element.get("Extension") or element.get("PartName"),
            element.get("ContentType"),
        )
        for element in root
    ]
    return sorted(rows, key=repr)


def differences(oracle: bytes, candidate: bytes) -> list:
    found = [str(d) for d in compare(oracle, candidate)]
    declared = (content_types(oracle), content_types(candidate))
    if declared[0] != declared[1]:
        found.append(
            f"content types declared differently: {declared[0]} != {declared[1]}"
        )
    return found


def sides_progress(progresses, verdicts):
    """The two sides' progress, checked: a worker that exited cleanly finished every level with
    a well-formed result; one that did not leaves the result of the level it was in."""
    out = {}
    for side in SIDES:
        progress, verdict = dict(progresses[side]), verdicts[side]
        active = progress.get("active")
        if verdict.kind != "ok":
            if active not in LEVELS:
                raise HarnessError(
                    f"the {side} worker failed during {active}: {verdict.stderr}"
                )
            status = verdict.kind if verdict.kind in {"hang", "memory"} else "crash"
            progress[active] = {"status": status}
        else:
            if active != "done":
                raise HarnessError(
                    f"the {side} worker stopped without completing: {progress}"
                )
            for level in LEVELS:
                result = progress.get(level)
                if not isinstance(result, dict) or result.get("status") not in {
                    "ok",
                    "raised",
                }:
                    raise HarnessError(
                        f"the {side} worker has no {level} result: {progress}"
                    )
                if result["status"] == "raised" and not all(
                    isinstance(result.get(k), str) for k in ("phase", "type", "message")
                ):
                    raise HarnessError(
                        f"the {side} worker's {level} failure is malformed: {result}"
                    )
            peak = progress.get("peak_rss")
            if not isinstance(peak, int):
                raise HarnessError(
                    f"the {side} worker reported no peak memory: {progress}"
                )
            if peak > MEMORY_LIMIT:
                for level in LEVELS:
                    progress[level] = {"status": "memory"}
        out[side] = progress
    return out


def interpret(progresses, verdicts, output):
    """{level: (outcome, oracle, candidate, differences)} for each level a side reached."""
    progress = sides_progress(progresses, verdicts)
    results = {}
    for level in LEVELS:
        oracle, candidate = (progress[side].get(level) for side in SIDES)
        if oracle is None or candidate is None:
            if candidate and candidate.get("status") in {"crash", "hang", "memory"}:
                results[level] = ("candidate crash/hang/memory", oracle, candidate, [])
            continue
        paths = [output / f"{level}-{side}.pptx" for side in SIDES]
        for result, path in zip((oracle, candidate), paths):
            saved = (
                result["status"] == "ok" or result.get("then", {}).get("status") == "ok"
            )
            if saved and not path.is_file():
                raise HarnessError(f"the {level} level saved no output: {path.name}")
        diffs = []
        if all(path.exists() for path in paths):
            diffs = differences(*(path.read_bytes() for path in paths))
        elif oracle["status"] == candidate["status"] == "ok":
            raise HarnessError(f"the {level} level saved no output")
        results[level] = (classify(oracle, candidate, diffs), oracle, candidate, diffs)
    return results


def run_case(data: bytes, limit: float = CASE_TIMEOUT):
    with tempfile.TemporaryDirectory(prefix="t33-corrupt-") as folder:
        return run_case_in(pathlib.Path(folder), data, limit)


def run_case_in(output: pathlib.Path, data: bytes, limit: float = CASE_TIMEOUT):
    """`run_case` into `output`, which keeps `<level>-<side>.pptx` for every save."""
    deadline = time.monotonic() + limit
    source = output / "input.pptx"
    source.write_bytes(data)
    verdicts, progresses = {}, {}
    for side in SIDES:
        argv = [
            default_python(side),
            "-I",
            str(WORKER),
            side,
            str(source),
            str(output),
        ]
        if side == "candidate":
            argv.append(source_hash())
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("case exceeded its budget")
        verdicts[side] = child_watch.run(argv, remaining)
        try:
            progresses[side] = json.loads(
                (output / f"progress-{side}.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as exc:
            raise HarnessError(
                f"the {side} worker produced no readable progress: {verdicts[side]}"
            ) from exc
    return interpret(progresses, verdicts, output)


def base_name(index: int) -> str:
    """Every kind of damage reaches every base deck."""
    return BASES[(index // len(KINDS)) % len(BASES)]


def preflight():
    """Both environments exist; each worker checks its own library, version and wheel."""
    for side in SIDES:
        if not pathlib.Path(default_python(side)).exists():
            raise HarnessError(f"no {side} environment: run scripts/oracle_envs.py")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=10000)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--seed", type=int, default=33)
    parser.add_argument("--seconds", type=int, default=MAX_SECONDS)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    args = parser.parse_args(argv)
    if args.count <= 0 or args.start < 0 or not 1 <= args.seconds <= MAX_SECONDS:
        parser.error("count must be positive, start nonnegative, and seconds 1 to 1800")
    guarded = child_watch.guard(
        [sys.executable, "-m", "tests.corpus_mutation.runner", *argv], args.seconds + 60
    )
    if guarded is not None:
        return guarded
    preflight()
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        raise HarnessError(f"output directory is not empty: {args.out}")
    budget = {
        "count": args.count,
        "start": args.start,
        "seed": args.seed,
        "seconds": args.seconds,
    }
    (args.out / "budget.json").write_text(
        json.dumps(budget, indent=2), encoding="utf-8"
    )
    deadline = time.monotonic() + args.seconds
    counts = collections.Counter()
    bases = {name: (CORPUS / name).read_bytes() for name in BASES}
    for index in range(args.start, args.start + args.count):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return exhausted(args, index, counts)
        name = base_name(index)
        mutation = mutate(bases[name], seed=args.seed, index=index)
        try:
            observed = run_case(mutation.data, min(CASE_TIMEOUT, remaining))
        except TimeoutError:
            return exhausted(args, index, counts)
        for level, found in observed.items():
            counts[f"{level}: {found[0]}"] += 1
        failing = [
            level for level, found in observed.items() if found[0] not in OK_OUTCOMES
        ]
        if failing:
            level = failing[0]
            (args.out / "original.pptx").write_bytes(mutation.data)
            record = {
                "seed": args.seed,
                "index": index,
                "base": name,
                "kind": mutation.kind,
                "level": level,
                "outcome": observed[level],
                "counts": counts,
            }
            (args.out / "finding.json").write_text(
                json.dumps(record, indent=2), encoding="utf-8"
            )

            def reproduces(data, level=level, found=observed[level]):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("minimization exceeded the run budget")
                return run_case(data, min(CASE_TIMEOUT, remaining)).get(level) == found

            try:
                reduced = minimize(mutation.data, reproduces)
            except TimeoutError:
                reduced = mutation.data
            (args.out / "minimized.pptx").write_bytes(reduced)
            print(
                f"finding at {index} ({name}, {level}), {len(mutation.data)} -> {len(reduced)} bytes: {observed[level]}",
                flush=True,
            )
            return 1
    if time.monotonic() > deadline:
        return exhausted(args, args.start + args.count, counts)
    receipt = {
        **budget,
        "completed": True,
        "source_hash": source_hash(),
        "counts": dict(counts),
        "findings": 0,
    }
    (args.out / "receipt.json").write_text(
        json.dumps(receipt, indent=2), encoding="utf-8"
    )
    print(f"{args.count} cases: {dict(counts)}", flush=True)
    return 0


def exhausted(args, index, counts):
    print(
        f"budget exhausted after {index - args.start} cases: {dict(counts)}", flush=True
    )
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
