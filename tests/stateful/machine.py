"""The parent side: draw programs, replay them through both interpreters, compare.

Nothing here imports either library. Every replay runs in the differential harness's workers, so
a crash or a hang costs one process, and a process over the lane's memory ceiling is killed
(`tests/oracle/harness._watch`).

    python -m tests.stateful.machine run PROGRAM.json
    python -m tests.stateful.machine explore --cases N --seed S --out DIR [--area A] [--seconds T]
    python -m tests.stateful.machine emit PROGRAM.json NAME

Each command runs as a child of itself under the memory ceiling and a wall clock
(`tests/child_watch.guard`).
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import io
import json
import pathlib
import random
import re
import sys
import time
import zipfile

from hypothesis import HealthCheck, settings
from hypothesis import seed as hypothesis_seed
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    rule,
    run_state_machine_as_test,
)

from tests import child_watch
from tests.oracle import harness
from tests.oracle.outcome import compare
from tests.stateful import known, pptx_suite, replay

REGRESSIONS = pathlib.Path(__file__).resolve().with_name("regressions")
MIN_REPLAY = 5.0
"""Seconds a replay gets at least, however little of the run's budget is left."""
GUARD_GRACE = 120
"""Seconds a command may take past its budget before the guard kills it."""
HOSTILE = (
    0,
    1,
    -1,
    2**31 - 1,
    2**31,
    -(2**31) - 1,
    2**32,
    2**63 - 1,
    2**63,
    -(2**63) - 1,
    10**30,
)
JUNK = (None, True, 1.5, "7", float("nan"))
FLOATS = (0.25, 0.0, -0.0, 1.0, -1.0, 1.5, 360.5, 1e308, float("inf"), float("nan"))
TEXTS = (
    "text",
    "",
    "two\nlines\vbreak",
    " \t ",
    "<&>\"'",
    "_x000D_",
    "Zażółć \U0001f600",
    "\x00",
    "\x1b[0m\x07",
    "\ud800",
    "\r\n",
    "￾",
)


def strategy(domain):
    kind, *rest = domain
    if kind == "int":
        return st.integers(*rest)
    if kind == "choice":
        return st.sampled_from(rest[0])
    if kind == "text":
        return st.one_of(st.text(max_size=12), st.sampled_from(TEXTS))
    if kind == "body":
        return st.one_of(st.text(max_size=12), st.sampled_from(fixed(domain)))
    if kind == "emu":
        sane = st.integers(0, 12_000_000)
        return st.one_of(
            sane, sane, sane, st.sampled_from(HOSTILE), st.sampled_from(JUNK)
        )
    if kind == "value":
        small = st.integers(-3, 8)
        return st.one_of(
            small, small, small, st.sampled_from(HOSTILE), st.sampled_from(JUNK)
        )
    if kind == "float":
        return st.one_of(
            st.floats(-1.0, 1.0), st.sampled_from(FLOATS), st.sampled_from(JUNK)
        )
    raise ValueError(f"unknown domain {domain!r}")


def fixed(domain) -> list:
    """Representative values, an ordinary one first."""
    kind, *rest = domain
    if kind == "int":
        low, high = rest
        ordinary = (low, low + 1, 2, high) if low >= 0 else (2, 1, high, low)
        return [min(max(v, low), high) for v in ordinary]
    if kind == "choice":
        return list(rest[0])
    return {
        "text": list(TEXTS),
        "body": [t for t in TEXTS if "\ud800" not in t],
        "emu": [914400, 0, 12345, *HOSTILE, *JUNK],
        "value": [0, 1, -1, 7, *HOSTILE, *JUNK],
        "float": [*FLOATS, *JUNK],
    }[kind]


def sample(domain, rng: random.Random):
    values = fixed(domain)
    if domain[0] in ("emu", "value", "float", "text", "body") and rng.random() < 0.6:
        return values[0] if rng.random() < 0.5 else values[1]
    if domain[0] == "int":
        return rng.randint(domain[1], domain[2])
    return rng.choice(values)


def step_of(op, values: dict) -> list:
    return [op.area, op.name, values]


def random_program(rng: random.Random, ops: list, steps: int, deck=None) -> dict:
    chosen = []
    for _ in range(steps):
        op = rng.choice(ops)
        chosen.append(step_of(op, {k: sample(d, rng) for k, d in op.domains.items()}))
    return {"deck": deck or rng.choice(pptx_suite.DECKS), "steps": chosen}


def sweep_program(ops: list, variants: int, deck: str = "rich") -> dict:
    """Every operation `variants` times, from its ordinary arguments onwards."""
    steps = []
    for op in ops:
        for variant in range(variants):
            values = {
                k: fixed(d)[variant % len(fixed(d))] for k, d in op.domains.items()
            }
            steps.append(step_of(op, values))
    return {"deck": deck, "steps": steps}


def members(data: bytes):
    """What the package holds, in order; equal fingerprints need no comparator run."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return tuple(
                (i.filename, hashlib.sha256(z.read(i)).digest()) for i in z.infolist()
            )
    except (zipfile.BadZipFile, OSError, ValueError):
        return hashlib.sha256(data).digest()


def differences(oracle, candidate) -> list[str]:
    """`outcome.compare`, without re-comparing packages whose members are byte-identical."""
    same = {
        name
        for name in oracle.artifacts.keys() & candidate.artifacts.keys()
        if members(oracle.artifacts[name]) == members(candidate.artifacts[name])
    }

    def without(outcome):
        kept = {k: v for k, v in outcome.artifacts.items() if k not in same}
        return dataclasses.replace(outcome, artifacts=kept)

    return compare(without(oracle), without(candidate))


def remaining(program: dict, oracle, candidate) -> tuple[list[str], set]:
    """The differences no known finding explains, and the findings that explained some."""
    if not differences(oracle, candidate):
        return [], set()
    explained, used = known.explain(program, oracle, candidate)
    return differences(oracle, explained), used


class Counterexample(AssertionError):
    def __init__(self, program: dict, diffs: list[str]):
        self.program = program
        self.diffs = diffs
        super().__init__(
            f"{len(diffs)} difference(s)\nprogram = {json.dumps(program)}\n"
            + "\n".join(d[:600] for d in diffs[:20])
        )


class Cut(Exception):
    """The run's budget ended a replay before it finished."""


@dataclasses.dataclass
class Runner:
    oracle: harness.Side
    candidate: harness.Side
    suite: str = replay.PPTX
    job_timeout: float = 60.0
    replays: int = 0
    steps: int = 0
    known_hits: dict = dataclasses.field(default_factory=dict)
    deadline: float | None = None
    """When the whole run's budget ends (`time.monotonic`)."""
    cut: int = 0

    def run(self, programs: list) -> list:
        """(oracle outcome, candidate outcome) per program, one worker per side."""
        child_watch.require_measure()
        child_watch.require_ceiling()
        jobs = [harness.job(replay.REF, program=p, suite=self.suite) for p in programs]
        timeout = self.job_timeout
        if self.deadline is not None:
            left = self.deadline - time.monotonic()
            timeout = min(timeout, max(MIN_REPLAY, left))
        oracle, candidate = harness.run_pair(self.oracle, self.candidate, jobs, timeout)
        shortened = timeout < self.job_timeout
        if shortened and any(o.status == "timeout" for o in oracle + candidate):
            raise Cut
        self.replays += len(programs)
        self.steps += sum(len(p["steps"]) for p in programs)
        for program, outcome in zip(programs, oracle):
            ended = outcome.trace and outcome.trace[-1] == "return"
            if outcome.status != "ok" or not ended:
                last = outcome.results[-1:] or outcome.info
                raise harness.HarnessError(
                    f"the oracle did not finish: {outcome.status} {last}\n"
                    f"program = {json.dumps(program)}"
                )
        return list(zip(oracle, candidate))

    def unexplained(self, program: dict) -> list[str]:
        """Replay `program` and return what differs beyond the known findings, counting those.
        A replay the budget cut short is counted in `cut` and reports nothing."""
        try:
            ((oracle, candidate),) = self.run([program])
        except Cut:
            self.cut += 1
            return []
        diffs, used = remaining(program, oracle, candidate)
        for finding in sorted(used):
            self.known_hits[finding] = self.known_hits.get(finding, 0) + 1
        return diffs

    def check(self, program: dict) -> None:
        diffs = self.unexplained(program)
        if diffs:
            raise Counterexample(program, diffs)


def machine_for(check, ops: dict, decks) -> type:
    """A state machine whose rules (one per area, for Hypothesis' swarm testing) only extend
    the program; it is replayed once, at teardown, and compared after every step."""

    def start(self, deck):
        self.program = {"deck": deck, "steps": []}

    def teardown(self):
        program = getattr(self, "program", None)
        if program and program["steps"]:
            check(program)

    body = {"start": initialize(deck=st.sampled_from(decks))(start)}
    body["teardown"] = teardown
    areas: dict = {}
    for op in ops.values():
        areas.setdefault(op.area, []).append(
            st.tuples(
                st.just(op.area),
                st.just(op.name),
                st.fixed_dictionaries({k: strategy(d) for k, d in op.domains.items()}),
            ).map(list)
        )
    for area, choices in sorted(areas.items()):

        def extend(self, step):
            self.program["steps"].append(step)

        extend.__name__ = f"do_{area}"
        body[extend.__name__] = rule(step=st.one_of(choices))(extend)
    return type("PptxMachine", (RuleBasedStateMachine,), body)


def run_machine(
    runner: Runner,
    ops: dict,
    decks,
    *,
    examples: int,
    steps: int,
    seed: int,
    seconds: float,
    rounds: int = 1,
) -> int:
    """Up to `rounds` Hypothesis rounds of `examples` programs (0: as many as there is time
    for), round `i` seeded `seed + i`. Returns the number of rounds started.

    The whole run, shrinking included, has `seconds`. Once they are spent no further program is
    replayed; one that already failed fails again, so Hypothesis can report the smallest it
    found. A replay in flight gets what is left, and at least MIN_REPLAY.
    """
    if not seconds > 0:
        raise ValueError(f"a run needs a time budget in seconds, not {seconds}")
    config = settings(
        max_examples=examples,
        stateful_step_count=steps,
        deadline=None,
        database=None,
        suppress_health_check=list(HealthCheck),
        print_blob=False,
    )
    deadline = time.monotonic() + seconds
    runner.deadline = deadline
    failed: dict = {}

    def check(program):
        key = json.dumps(program, sort_keys=True)
        if key in failed:
            error, trace = failed[key]
            raise error.with_traceback(trace)
        if time.monotonic() >= deadline:
            return
        try:
            runner.check(program)
        except Exception as exc:
            failed[key] = exc, exc.__traceback__
            raise

    done = 0
    while done == 0 or (time.monotonic() < deadline and (rounds == 0 or done < rounds)):
        machine = hypothesis_seed(seed + done)(machine_for(check, ops, decks))
        run_state_machine_as_test(machine, settings=config)
        done += 1
    return done


def signature(diffs: list[str]) -> str:
    """The first difference with its indices and values removed, to group counterexamples."""
    first = diffs[0]
    first = re.sub(r"\d+", "N", first)
    return re.sub(r'"[^"]*"|\'[^\']*\'', "S", first)[:160]


def minimise(runner: Runner, program: dict, key: str, budget: int = 80) -> dict:
    """Drop steps, then the starting deck, while the same first difference remains and the
    runner's budget lasts."""

    def still(candidate_program) -> bool:
        if runner.deadline is not None and time.monotonic() >= runner.deadline:
            return False
        diffs = runner.unexplained(candidate_program)
        return bool(diffs) and signature(diffs) == key

    best = program
    size = max(len(best["steps"]) // 2, 1)
    while budget > 0:
        removed = False
        at = 0
        while at < len(best["steps"]) and budget > 0:
            trial = dict(best, steps=best["steps"][:at] + best["steps"][at + size :])
            budget -= 1
            if still(trial):
                best, removed = trial, True
            else:
                at += size
        if size == 1 and not removed:
            break
        size = max(size // 2, 1)
    for deck in ("default", "rich"):
        if best["deck"] != deck and budget > 0:
            budget -= 1
            if still(dict(best, deck=deck)):
                best = dict(best, deck=deck)
                break
    return best


def explore(
    runner: Runner, ops: list, cases: int, seed: int, steps: int, out: pathlib.Path
) -> dict:
    """Seeded random programs; one minimised program per distinct first difference."""
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    found: dict = {}
    for case in range(cases):
        if runner.deadline is not None and time.monotonic() >= runner.deadline:
            print(f"budget spent after {case} of {cases} cases", flush=True)
            break
        program = random_program(rng, ops, steps)
        try:
            diffs = runner.unexplained(program)
        except harness.HarnessError as exc:
            (out / f"harness-{seed}-{case}.txt").write_text(str(exc), "utf-8")
            print(f"case {case}: HARNESS {str(exc)[:300]}", flush=True)
            continue
        if not diffs:
            continue
        key = signature(diffs)
        found[key] = found.get(key, 0) + 1
        if found[key] == 1:
            small = minimise(runner, program, key)
            detail = runner.unexplained(small)
            name = hashlib.sha256(key.encode()).hexdigest()[:10]
            (out / f"{name}.json").write_text(json.dumps(small), "utf-8")
            (out / f"{name}.txt").write_text(
                "\n".join([key, *detail[:40]]), "utf-8", errors="backslashreplace"
            )
            printable = key.encode("ascii", "backslashreplace").decode()
            print(f"case {case}: {name} {printable}", flush=True)
    return found


def regression_source(program: dict, name: str) -> str:
    return (
        f'"""Minimised counterexample of the state machine: {name}."""\n\n'
        "from tests.stateful.support import agree\n\n"
        f"PROGRAM = {program!r}\n\n\n"
        f"def test_{name}(request):\n"
        "    agree(request, PROGRAM)\n"
    )


def local_runner() -> Runner:
    python = harness.default_python("candidate")
    return Runner(
        harness.oracle_side(harness.default_python("oracle")),
        harness.candidate_side(python, harness.source_hash()),
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "emit"):
        one = sub.add_parser(command)
        one.add_argument("program", type=pathlib.Path)
        if command == "emit":
            one.add_argument("name")
    many = sub.add_parser("explore")
    many.add_argument("--cases", type=int, default=50)
    many.add_argument("--seed", type=int, default=1)
    many.add_argument("--steps", type=int, default=20)
    many.add_argument("--area", action="append")
    many.add_argument("--out", type=pathlib.Path, required=True)
    many.add_argument("--seconds", type=float, default=600.0)
    args = parser.parse_args(argv)
    budget = getattr(args, "seconds", 600.0)
    status = child_watch.guard(
        [sys.executable, "-m", "tests.stateful.machine", *argv], budget + GUARD_GRACE
    )
    if status is not None:
        return status
    if args.command == "emit":
        REGRESSIONS.mkdir(exist_ok=True)
        target = REGRESSIONS / f"test_{args.name}.py"
        program = json.loads(args.program.read_text("utf-8"))
        target.write_text(regression_source(program, args.name), "utf-8")
        print(target)
        return 0
    runner = local_runner()
    if args.command == "run":
        program = json.loads(args.program.read_text("utf-8"))
        ((oracle, candidate),) = runner.run([program])
        diffs = differences(oracle, candidate)
        text = "\n".join(diffs[:60]) or "equal"
        print(text.encode("utf-8", "backslashreplace").decode())
        return 1 if diffs else 0
    ops = [
        op for op in pptx_suite.ops().values() if not args.area or op.area in args.area
    ]
    runner.deadline = time.monotonic() + args.seconds
    found = explore(runner, ops, args.cases, args.seed, args.steps, args.out)
    print(
        f"seed {args.seed}: {args.cases} cases, {runner.replays} replays, "
        f"{len(found)} distinct first differences, "
        f"known findings hit {runner.known_hits}"
    )
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
