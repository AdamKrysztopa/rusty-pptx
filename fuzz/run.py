"""Fuzz one target for a bounded time.

    uv run python fuzz/run.py TARGET [--seconds 60] [--seed N] [--out DIR] [--keep-going] [--shipped]

Seeds the corpus, builds the target with the nightly of fuzz/rust-toolchain.toml, replays
fuzz/regressions/TARGET/, then runs libFuzzer with `-rss_limit_mb=2048 -timeout=10`. The whole
run, this process included, is bounded from outside by the test lanes' memory ceiling and a wall
clock; compilers are spared the ceiling and have the build's own wall clock. The budget is
written to fuzz/artifacts/TARGET/budget.json before the run starts, and the fuzzer's log to
run.log beside it. With --out, that directory holds the logs, artifacts and a fresh corpus.
Exit status: 0 when every regression input and the whole budget passed, 1 otherwise, 137 when
the run was killed.

By default the build has debug assertions and overflow checks. `--shipped` builds as the release
wheel does, without them. `--keep-going` runs one fuzzing process at a time under `-fork=1`,
carries on past each crash, hang or exhausted limit, and lists where the panics came from: for
a target with a filed crash that would otherwise stop every run at once.
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import os
import pathlib
import re
import subprocess
import sys

FUZZ = pathlib.Path(__file__).resolve().parent
sys.path.append(str(FUZZ.parent))

import seeds

from tests import child_watch

LIMITS = ["-rss_limit_mb=2048", "-timeout=10"]
GRACE = 180
"""Seconds past the budget for loading the corpus and one last slow input."""
BUILD_TIMEOUT = 900
"""Seconds one `cargo fuzz build` may take."""
QUERY_TIMEOUT = 120
"""Seconds for a version query, which rustup may answer by installing the toolchain."""


def output(*argv: str) -> str:
    return subprocess.run(
        argv,
        cwd=FUZZ,
        check=True,
        capture_output=True,
        text=True,
        timeout=QUERY_TIMEOUT,
    ).stdout.strip()


def build(target: str, shipped: bool) -> pathlib.Path:
    profile = ["--release"] if shipped else []
    target_dir = pathlib.Path(
        os.environ.get("CARGO_TARGET_DIR", FUZZ / "target")
    ).resolve()
    built = child_watch.run(
        ["cargo", "fuzz", "build", "--target-dir", str(target_dir), *profile, target],
        BUILD_TIMEOUT,
        cwd=FUZZ,
        spare=child_watch.COMPILERS,
        inherit=True,
    )
    if built.kind != "ok":
        raise SystemExit(f"build of {target}: {built.kind} {built.why or built.code}")
    host = re.search(r"^host: (\S+)$", output("rustc", "-vV"), re.MULTILINE)[1]
    return target_dir / host / "release" / target


@dataclasses.dataclass
class Scan:
    stats: dict
    panics: collections.Counter
    forked: tuple = ("0", "0", "0")
    """oom, timeout and crash counts of a `-fork` run."""
    units: str | None = None
    """The running total a forking parent prints in place of the final statistics."""
    completed_seconds: int | None = None
    stopped_early: bool = False


def scan(log: pathlib.Path) -> Scan:
    """What a libFuzzer log reports, read one line at a time: it can be large."""
    found = Scan({}, collections.Counter())
    with open(log, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if stat := re.match(r"stat::(\w+):\s+(\d+)", line):
                found.stats[stat[1]] = stat[2]
            if panic := re.search(r"panicked at (\S+):\d+:\s*$", line):
                found.panics[panic[1]] += 1
            if counts := re.search(r"oom/timeout/crash: (\d+)/(\d+)/(\d+)", line):
                found.forked = counts.groups()
            if total := re.match(r"#(\d+): cov:", line):
                found.units = total[1]
            if done := re.fullmatch(r"Done \d+ runs in (\d+) second\(s\)\s*", line):
                found.completed_seconds = int(done[1])
            if done := re.fullmatch(
                r"INFO: fuzzed for (\d+) seconds, wrapping up soon\s*", line
            ):
                found.completed_seconds = int(done[1])
            if "libFuzzer: exiting as requested" in line:
                found.stopped_early = True
    return found


def main(argv: list) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=sorted(seeds.MAX_LEN))
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--seed", type=int, default=0, help="0: libFuzzer picks one")
    parser.add_argument("--out", type=pathlib.Path)
    parser.add_argument("--keep-going", action="store_true")
    parser.add_argument("--shipped", action="store_true")
    args = parser.parse_args(argv)
    if args.seconds <= 0:
        parser.error("--seconds must be positive")
    regressions = sorted(
        p for p in (FUZZ / "regressions" / args.target).glob("*") if p.is_file()
    )
    whole = BUILD_TIMEOUT + args.seconds + (len(regressions) + 2) * GRACE
    status = child_watch.guard(
        [sys.executable, str(FUZZ / "run.py"), *argv],
        whole,
        spare=child_watch.COMPILERS,
    )
    return fuzz(args, regressions) if status is None else status


def fuzz(args: argparse.Namespace, regressions: list) -> int:
    if args.out is None:
        artifacts = FUZZ / "artifacts" / args.target
        corpus = FUZZ / "corpus" / args.target
    else:
        artifacts = args.out.resolve()
        artifacts.mkdir(parents=True, exist_ok=True)
        if any(artifacts.iterdir()):
            raise SystemExit(f"output directory is not empty: {artifacts}")
        corpus = artifacts / "corpus"
    count = seeds.build(args.target, corpus)
    binary = build(args.target, args.shipped)
    artifacts.mkdir(parents=True, exist_ok=True)
    flags = [
        *LIMITS,
        f"-max_len={seeds.MAX_LEN[args.target]}",
        f"-max_total_time={args.seconds}",
        f"-seed={args.seed}",
        "-print_final_stats=1",
        f"-artifact_prefix={artifacts}/",
    ]
    if args.keep_going:
        flags += [
            "-fork=1",
            "-ignore_crashes=1",
            "-ignore_timeouts=1",
            "-ignore_ooms=1",
        ]
    budget = {
        "target": args.target,
        "seconds": args.seconds,
        "seeds": count,
        "flags": flags,
        "overflow_checks": not args.shipped,
        "rustc": output("rustc", "-V"),
        "cargo_fuzz": output("cargo", "fuzz", "--version"),
    }
    (artifacts / "budget.json").write_text(json.dumps(budget, indent=2), "utf-8")
    print(json.dumps(budget, indent=2), flush=True)
    failing = []
    for path in regressions:
        replayed = child_watch.run([str(binary), *LIMITS, str(path)], GRACE, cwd=FUZZ)
        if replayed.kind != "ok":
            failing.append(path.name)
            print(f"regression {path.name}: {replayed.kind}")
    log = artifacts / "run.log"
    verdict = child_watch.run(
        [str(binary), *flags, str(corpus)], args.seconds + GRACE, cwd=FUZZ, log=log
    )
    found = scan(log)
    shown = verdict.stderr.splitlines()[-(80 if verdict.kind != "ok" else 12) :]
    print("\n".join(shown))
    complete = (
        not found.stopped_early
        and (found.completed_seconds or 0) >= args.seconds
        and verdict.seconds >= args.seconds
    )
    if verdict.kind == "ok" and not complete:
        print(f"fuzzer exited without completing the {args.seconds} s budget")
    passed = verdict.kind == "ok" and complete and not failing
    if args.keep_going:
        print(f"keep-going: oom/timeout/crash {'/'.join(found.forked)}")
        for place, times in found.panics.most_common():
            print(f"  {times} x panicked at {place}")
        passed = passed and set(found.forked) == {"0"}
        found.stats["number_of_executed_units"] = found.units
    print(
        f"{args.target}: {verdict.kind} (exit {verdict.code}) after "
        f"{verdict.seconds:.0f} s, {len(failing)} of {len(regressions)} regression input(s) "
        f"failing, runs {found.stats.get('number_of_executed_units')}, "
        f"peak RSS {found.stats.get('peak_rss_mb')} MB, slowest unit "
        f"{found.stats.get('slowest_unit_time_sec')} s"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
