"""FP14 summary from raw receipts: bounds, per-job dispositions and Markdown.

    python -m bench.fp14_report RECEIPT... --markdown PATH [--json PATH] [--results PAGE]
        [--pinned-at REV]

Receipts of one system and architecture form a cohort of one frozen plan. Release dispositions
come from the macOS arm64 cohort over the whole predeclared family, whatever the receipts hold.
Exit 0 only when every job passes, 1 otherwise, 2 for receipts that cannot be combined.

A receipt belongs to the harness that took it. `--pinned-at REV` reads receipts of an earlier
harness: the plan's file hashes must be those of the git revision REV, and every setting the plan
froze must still hold.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.append(str(REPO))

from bench import analyze, fp14_jobs, fp14_run, protocol
from bench.fp14_text import TEXT

SPEEDUP = 10.0
RSS_CEILING = 1.0
RELEASE_PLATFORM = "macOS-arm64"
PASS, REMOVE, UNPROVEN, INVALID = "PASS", "REMOVE FROM RELEASE", "UNPROVEN", "INVALID"
START, END = "<!-- fp14:summary -->", "<!-- /fp14:summary -->"
RESULTS_START, RESULTS_END = "<!-- fp14:results -->", "<!-- /fp14:results -->"
Refused = fp14_run.Refused


def platform_of(receipt: dict) -> str:
    return f"{receipt['host']['system']}-{receipt['host']['arch']}"


def speed(value: float) -> str:
    """A speed relative to A. Below 1 it is cut to two places, so a slower job never reads 1.0x."""
    if value < 1:
        return f"{min(math.floor(value * 100 + 1e-9), 99) / 100:.2f}x"
    return f"{value:.1f}x"


def runner_hashes_at(revision: str) -> dict:
    """What `fp14_run.runner_hashes` gave in the tree of `revision`."""

    def git(*args: str) -> bytes:
        try:
            return subprocess.run(
                ["git", "-C", str(REPO), *args], capture_output=True, check=True
            ).stdout
        except (OSError, subprocess.CalledProcessError) as error:
            raise Refused(f"git cannot read {revision}: {error}") from error

    globs = [
        re.compile(re.escape(g).replace(r"\*", "[^/]*")) for g in fp14_run.RUNNER_GLOBS
    ]
    out = {}
    for name in git("ls-tree", "-r", "--name-only", revision).decode().splitlines():
        file = name.rsplit("/", 1)[-1]
        if (
            any(g.fullmatch(name) for g in globs)
            and not file.startswith("test_")
            and file != "conftest.py"
            and name not in fp14_run.UNFROZEN
        ):
            blob = git("cat-file", "blob", f"{revision}:{name}")
            out[name] = hashlib.sha256(blob).hexdigest()
    return out


def _check_conditions(receipt: dict, runner: dict, pinned: bool) -> None:
    plan = receipt["plan"]
    if plan.get("runner") != runner:
        raise Refused("the harness code is not the one the plan froze")
    frozen, current = plan.get("settings"), fp14_run.run_settings()
    if pinned and frozen:
        current = {name: current.get(name) for name in frozen}
    if frozen != current:
        raise Refused("the protocol settings are not the ones the plan froze")
    if not receipt.get("host") or receipt["host"] != plan.get("host"):
        raise Refused("a receipt of another host than the plan's")


def _merged(row: dict) -> dict:
    declared = fp14_jobs.JOBS.get(row["job"])
    if declared is not None and row["sides"] != declared.sides:
        raise Refused(
            f"{row['key']}: sides {row['sides']}, but the job's are {declared.sides}"
        )
    into = {
        "row": row,
        "blocks": {},
        "reps": {},
        "invalid": "",
        "blocked": "",
        "reason": "",
    }
    _judge_records({"preflight": row.get("preflight", {})}, into)
    return into


def merge(receipts: list[dict], pinned_at: str | None = None) -> dict:
    cohorts: dict = {}
    runner = (
        fp14_run.runner_hashes() if pinned_at is None else runner_hashes_at(pinned_at)
    )
    for receipt in receipts:
        if receipt.get("kind") != "fp14-receipt" or receipt.get("schema") != 1:
            raise Refused("not an FP14 receipt")
        _check_conditions(receipt, runner, pinned_at is not None)
        name = platform_of(receipt)
        cohort = cohorts.setdefault(
            name,
            {
                "plan": receipt["plan"],
                "plan_sha256": receipt["plan_sha256"],
                "diagnostic": receipt["diagnostic"],
                "invocations": [],
                "rows": {row["key"]: _merged(row) for row in receipt["plan"]["rows"]},
            },
        )
        if (
            receipt["plan_sha256"] != cohort["plan_sha256"]
            or receipt["plan"] != cohort["plan"]
        ):
            raise Refused(f"{name}: receipts of two plans (mixed provenance)")
        if receipt["diagnostic"] != cohort["diagnostic"]:
            raise Refused(f"{name}: a diagnostic receipt among official ones")
        cohort["invocations"].append(
            {k: receipt[k] for k in ("invocation", "finished", "stopped")}
        )
        if set(receipt["rows"]) != set(cohort["rows"]):
            raise Refused(f"{name}: the rows are not the plan's")
        for key, record in receipt["rows"].items():
            _merge_row(key, record, cohort["rows"][key], cohort["plan"])
    return cohorts


def _samples(record: dict):
    for phase in ("preflight", "calibration"):
        yield from record.get(phase, {}).values()
    yield from record.get("warmups", ())
    for block in record.get("blocks", ()):
        yield from block["samples"].values()


def _judge_records(record: dict, into: dict) -> None:
    """A wrong or oversized sample of any side voids the row and a failed preflight leaves it
    incomplete, whatever the record's own status says."""
    for sample in _samples(record):
        if sample["status"] in ("wrong", "memory"):
            into["invalid"] = into["invalid"] or (
                f"side {sample['side']}: a {sample['status']} sample"
            )
    for sample in record.get("preflight", {}).values():
        if sample["status"] not in ("ok", "wrong", "memory"):
            into["blocked"] = f"side {sample['side']}: preflight failed"
            into["reason"] = into["blocked"]


def _merge_row(key: str, record: dict, into: dict, plan: dict) -> None:
    """A block counts only if its raw samples say so; one marked verified whose samples do not
    is a receipt that cannot be trusted."""
    row = into["row"]
    if record["status"] == "invalid":
        into["invalid"] = record["reason"]
    elif record["status"] != "complete" and record["reason"]:
        into["reason"] = record["reason"]
    _judge_records(record, into)
    reps = record.get("reps") or {}
    if reps and into["reps"] and reps != into["reps"]:
        raise Refused(f"{key}: the receipts disagree on repetitions")
    into["reps"] = reps or into["reps"]
    for block in record["blocks"]:
        if not fp14_run.ran(block):
            continue
        at = block["index"]
        if at in into["blocks"]:
            raise Refused(f"{key}: block {at} appears twice")
        if not 0 <= at < row["blocks"] or block["order"] != row["orders"][at]:
            raise Refused(f"{key}: block {at} is not in the frozen schedule")
        if block.get("verified"):
            _check_block(key, at, block, into, plan)
        into["blocks"][at] = block


def _check_block(key: str, at: int, block: dict, into: dict, plan: dict) -> None:
    row, samples = into["row"], block["samples"]
    if set(samples) != set(row["sides"]):
        raise Refused(f"{key}: block {at} lacks a side")
    for side, sample in samples.items():
        lane = plan["lanes"].get(row["lane"], {})
        try:
            if (sample["side"], sample["block"], sample["phase"]) != (
                side,
                at,
                "block",
            ):
                raise Refused(f"{key}: block {at} side {side} holds another sample")
            kind, why = fp14_run.sample_problem(
                sample,
                lane.get("oracle" if side == "A" else "candidate"),
                row=row,
                reps=into["reps"].get(side),
                settings=plan["settings"],
            )
        except (KeyError, TypeError) as error:
            raise Refused(f"{key}: block {at} side {side}: no {error}") from error
        if kind:
            raise Refused(f"{key}: block {at} is marked verified, but {why}")


def verified_blocks(merged: dict) -> list[dict]:
    return [b for _, b in sorted(merged["blocks"].items()) if b.get("verified")]


def row_status(merged: dict) -> str:
    if merged["invalid"] or merged["row"].get("blocked", {}).get("status") == "invalid":
        return "invalid"
    planned = merged["row"]["blocks"]
    if (
        planned > 0
        and not merged["blocked"]
        and len(verified_blocks(merged)) == planned
    ):
        return "complete"
    return "incomplete"


def seconds_per_op(sample: dict) -> float:
    return sum(sample["wall_ns"]) / sample["reps"] / 1e9


VALUES = {"time": seconds_per_op, "rss": lambda s: s["peak_rss_bytes"]}


def _quartiles(values: list[float]) -> list[float]:
    if len(values) < 2:
        return [values[0], values[0]]
    cut = statistics.quantiles(values, n=4, method="inclusive")
    return [cut[0], cut[2]]


def _geomean(values) -> float:
    return math.exp(statistics.fmean(map(math.log, values)))


def row_numbers(merged: dict) -> dict:
    """Medians per side, and for a complete row the paired ratios against A. A wrong result
    leaves no number at all."""
    row, status = merged["row"], row_status(merged)
    blocks = verified_blocks(merged)
    out = {
        "status": status,
        "reason": merged["invalid"]
        or merged["reason"]
        or row.get("blocked", {}).get("reason", ""),
        "planned": row["blocks"],
        "attempted": len(merged["blocks"]),
        "verified": len(blocks),
        "sides": {},
        "ratios": {},
    }
    if status == "invalid" or not blocks:
        return out
    for side in row["sides"]:
        out["sides"][side] = {}
        for kind, value in VALUES.items():
            found = [value(b["samples"][side]) for b in blocks]
            out["sides"][side][kind] = {
                "median": statistics.median(found),
                "iqr": _quartiles(found),
            }
    if status != "complete":
        return out
    for side in row["sides"].replace("A", ""):
        out["ratios"][side] = {}
        for kind, value in VALUES.items():
            paired = [
                value(b["samples"][side]) / value(b["samples"]["A"]) for b in blocks
            ]
            out["ratios"][side][kind] = {
                "geomean": _geomean(paired),
                "median": statistics.median(paired),
                "iqr": _quartiles(paired),
            }
    return out


def family() -> list[dict]:
    """The predeclared hypotheses' rows: every required row on both interpreters."""
    return fp14_run.matrix(groups=fp14_run.REQUIRED)


def hypotheses(cohort: dict) -> list[analyze.Hypothesis]:
    out = []
    for wanted in family():
        key = wanted["key"]
        merged = cohort["rows"].get(key)
        blockers, reason, blocks = [], "", []
        valid = True
        if merged is None:
            blockers.append("not in the receipts")
        else:
            status = row_status(merged)
            blocks = verified_blocks(merged)
            if status == "invalid":
                valid, reason = False, merged["invalid"] or "wrong result"
            elif status != "complete":
                blockers.append(f"incomplete: {len(blocks)}/{merged['row']['blocks']}")
            if merged["row"]["blocks"] != protocol.BLOCKS:
                blockers.append(f"planned {merged['row']['blocks']} blocks")
        if cohort["diagnostic"]:
            blockers.append("diagnostic run")
        for kind, threshold in (("time", SPEEDUP), ("rss", 1.0 / RSS_CEILING)):
            value = VALUES[kind]
            samples = analyze.log_ratios(
                [value(b["samples"]["A"]) for b in blocks],
                [value(b["samples"]["C"]) for b in blocks],
            )
            out.append(
                analyze.Hypothesis(
                    f"{key} {kind}",
                    kind,
                    threshold,
                    samples,
                    valid,
                    reason,
                    tuple(blockers),
                )
            )
    return out


def gates(cohort: dict) -> dict:
    """{row key: {"disposition", "time": Result fields, "rss": ...}} by Holm over the family."""
    results = analyze.holm(
        hypotheses(cohort),
        protocol.ALPHA,
        protocol.BOOTSTRAP_RESAMPLES,
        protocol.BOOTSTRAP_SEED,
    )
    out: dict = {}
    for result in results:
        key, kind = result.name.rsplit(" ", 1)
        bound = result.bound if math.isfinite(result.bound) else None
        out.setdefault(key, {})[kind] = {
            "bound": bound,
            "status": "unproven" if result.blocked else result.status,
            "reason": "blocked by an earlier Holm step"
            if result.blocked
            else result.reason,
        }
    for entry in out.values():
        found = {entry["time"]["status"], entry["rss"]["status"]}
        if "INVALID" in found:
            entry["disposition"] = INVALID
        elif "missed" in found:
            entry["disposition"] = REMOVE
        elif found == {"proven"}:
            entry["disposition"] = PASS
        else:
            entry["disposition"] = UNPROVEN
    return out


def dispositions(row_gates: dict) -> dict:
    out = {}
    for job in fp14_jobs.HEADLINE:
        mine = {k: v for k, v in row_gates.items() if k.split("/")[1] == job}
        found = {v["disposition"] for v in mine.values()}
        worst = next((d for d in (INVALID, REMOVE, UNPROVEN) if d in found), None)
        out[job] = {
            "disposition": worst or (PASS if mine else UNPROVEN),
            "rows": {k: v for k, v in mine.items() if v["disposition"] != PASS},
        }
    return out


def corpus(cohort: dict) -> list[dict]:
    frozen = cohort["plan"].get("corpus")
    if not frozen:
        return []
    selected = len(frozen["selected"])
    lanes = list(dict.fromkeys(r["row"]["lane"] for r in cohort["rows"].values()))
    out = []
    for lane in lanes:
        for job in fp14_jobs.CORPUS_JOBS:
            decks = [
                row_numbers(cohort["rows"][key])
                for at in range(selected)
                if (key := f"{lane}/{job}/corpus-{at:02d}") in cohort["rows"]
            ]
            verified = [d for d in decks if d["status"] == "complete"]
            entry = {
                "lane": lane,
                "job": job,
                "eligible": sum(frozen["eligible"].values()),
                "selected": selected,
                "verified": len(verified),
                "ratios": {},
            }
            if selected and len(verified) == selected:
                for side in ("B", "C"):
                    if all(side in d["ratios"] for d in verified):
                        entry["ratios"][side] = {
                            kind: _geomean(
                                d["ratios"][side][kind]["geomean"] for d in verified
                            )
                            for kind in VALUES
                        }
            out.append(entry)
    return out


def summarise(receipts: list[dict], pinned_at: str | None = None) -> dict:
    out = {}
    for name, cohort in merge(receipts, pinned_at).items():
        row_gates = gates(cohort)
        out[name] = {
            "diagnostic": cohort["diagnostic"],
            "plan_sha256": cohort["plan_sha256"],
            "plan": cohort["plan"],
            "invocations": cohort["invocations"],
            "rows": {k: row_numbers(v) for k, v in cohort["rows"].items()},
            "gates": row_gates,
            "dispositions": dispositions(row_gates) if name == RELEASE_PLATFORM else {},
            "corpus": corpus(cohort),
        }
    return out


# ---- Markdown


def _time(seconds: float) -> str:
    return f"{seconds:.3g} s" if seconds >= 1 else f"{seconds * 1000:.3g} ms"


def _ratio(value) -> str:
    return "—" if value is None else f"{value:.3g}"


def shortfall(key: str, gate: dict, numbers: dict) -> str:
    """The bounds of a row that does not pass, or why it has none."""
    if numbers.get("verified"):
        bounds = _ratio(gate["time"]["bound"]), _ratio(gate["rss"]["bound"])
        return f"{key}: {bounds[0]}× / {bounds[1]}"
    reason = numbers.get("reason") or gate["time"]["reason"]
    over = "side A: INVALID-memory: "
    if reason.startswith(over):
        reason = f"{TEXT['a_over_ceiling']}: {reason[len(over) :]}"
    return f"{key}: {TEXT['unavailable']} — {reason[:300]}"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += [
        "| " + " | ".join(c.replace("|", "\\|").replace("\n", " ") for c in row) + " |"
        for row in rows
    ]
    return [*lines, ""]


def _row_line(name: str, numbers: dict, gate: dict | None) -> list[str]:
    sides, ratios = numbers["sides"], numbers["ratios"]

    def median(side, kind):
        if side not in sides:
            return "—"
        value = sides[side][kind]["median"]
        return _time(value) if kind == "time" else f"{value / 2**20:.1f} MiB"

    def ratio(side, kind):
        return _ratio(ratios.get(side, {}).get(kind, {}).get("geomean"))

    bounds = [_ratio(gate[k]["bound"]) if gate else "—" for k in ("time", "rss")]
    if numbers["status"] != "complete":
        bounds = ["—", "—"]
    return [
        name,
        f"{numbers['planned']}/{numbers['attempted']}/{numbers['verified']}",
        *[median(s, "time") for s in "ABC"],
        *[median(s, "rss") for s in "ABC"],
        ratio("B", "time"),
        ratio("C", "time"),
        ratio("B", "rss"),
        ratio("C", "rss"),
        *bounds,
    ]


def render(summary: dict) -> str:
    lines = [f"## {TEXT['title']}", ""]
    for platform, cohort in sorted(summary.items()):
        plan = cohort["plan"]
        lines += [f"### {platform}", ""]
        if cohort["diagnostic"]:
            lines += [f"**{TEXT['diagnostic']}**", ""]
        lines += [f"#### {TEXT['identity']}", ""]
        lines += [
            f"- plan `{cohort['plan_sha256']}`",
            f"- wheel `{plan['wheel']['name']}` `{plan['wheel']['sha256']}`",
            f"- source `{plan.get('source_hash', '')}`",
        ]
        lines += [
            f"- CPython {lane}: {found['candidate']['version'].split()[0]}, "
            f"python-pptx {found['oracle']['pptx']['version']}"
            for lane, found in plan["lanes"].items()
        ]
        lines += [
            f"- {run['invocation'].get('started')} — {run['invocation'].get('ended')}"
            + (f" ({run['stopped']})" if run["stopped"] else "")
            for run in cohort["invocations"]
        ]
        lines.append("")
        if platform == RELEASE_PLATFORM:
            lines += [f"#### {TEXT['dispositions']}", ""]
            rows = []
            for job, found in cohort["dispositions"].items():
                short = [
                    shortfall(key, gate, cohort["rows"].get(key, {}))
                    for key, gate in found["rows"].items()
                ]
                rows.append([job, found["disposition"], "; ".join(short)])
            lines += _table([TEXT["job"], TEXT["disposition"], TEXT["why"]], rows)
        lines += _input_tables(platform, cohort)
        gaps = [
            f"- `{key}`: {numbers['status']} — {numbers['reason'][:300]}"
            for key, numbers in cohort["rows"].items()
            if numbers["status"] != "complete"
        ]
        # A job's own note is read from the code: rewording it must not need a new plan.
        gaps += [
            f"- `{row['key']}`: {side} — "
            f"{fp14_jobs.JOBS[row['job']].unavailable.get(side, why)[:300]}"
            for row in plan["rows"]
            for side, why in row["unavailable"].items()
            if row["group"] != "corpus"
        ]
        if gaps:
            lines += [f"#### {TEXT['problems']}", ""]
            lines += [gap.replace("\n", " ") for gap in gaps] + [""]
        if cohort["corpus"]:
            lines += [f"#### {TEXT['corpus']}", ""]
            rows = []
            for entry in cohort["corpus"]:
                cells = [
                    _ratio(entry["ratios"][side][kind])
                    if side in entry["ratios"]
                    else TEXT["withheld"]
                    for kind in ("time", "rss")
                    for side in "BC"
                ]
                counts = f"{entry['eligible']}/{entry['selected']}/{entry['verified']}"
                rows.append([entry["job"], entry["lane"], counts, *cells])
            lines += _table(
                [
                    TEXT["job"],
                    "CPython",
                    "eligible/selected/verified",
                    "B/A time",
                    "C/A time",
                    "B/A RSS",
                    "C/A RSS",
                ],
                rows,
            )
    return "\n".join(lines).rstrip() + "\n"


def _input_tables(platform: str, cohort: dict) -> list[str]:
    groups: dict = {}
    for row in cohort["plan"]["rows"]:
        if row["group"] != "corpus":
            key = (row["lane"], "+".join(row["inputs"]))
            groups.setdefault(key, []).append(row)
    header = [
        TEXT["job"],
        TEXT["blocks"],
        "A time",
        "B time",
        "C time",
        "A RSS",
        "B RSS",
        "C RSS",
        "B/A time",
        "C/A time",
        "B/A RSS",
        "C/A RSS",
        TEXT["speedup"],
        TEXT["rss_bound"],
    ]
    lines = []
    for (lane, name), rows in groups.items():
        lines += [f"#### CPython {lane} · {name}", ""]
        body = []
        for row in rows:
            label = row["job"]
            if row["job"] == "thumbnail":
                label += f" ({TEXT['zip_reference']})"
            gate = (
                cohort["gates"].get(row["key"])
                if platform == RELEASE_PLATFORM
                else None
            )
            body.append(_row_line(label, cohort["rows"][row["key"]], gate))
        lines += _table(header, body)
    return lines


def results(summary: dict) -> str:
    """Every headline job of the release cohort, passed or not, for docs/fast-benchmarks.md."""
    cohort = summary.get(RELEASE_PLATFORM)
    if not cohort or cohort["diagnostic"]:
        raise Refused(f"no official {RELEASE_PLATFORM} cohort")
    started = cohort["invocations"][0]["invocation"]["started"][:10]
    lines = [TEXT["results_intro"].format(date=started), ""]
    headline = fp14_run.matrix(groups=("headline",))
    header = [
        TEXT["job"],
        TEXT["input"],
        "`rusty_pptx`",
        "`rusty_pptx.fast`",
        TEXT["memory"],
        TEXT["disposition"],
    ]
    for lane in fp14_run.LANES:
        body = []
        for row in (r for r in headline if r["lane"] == lane):
            ratios = cohort["rows"].get(row["key"], {}).get("ratios", {})
            speeds = [
                speed(1 / ratios[s]["time"]["geomean"]) if s in ratios else "—"
                for s in "BC"
            ]
            memory = "—"
            if "C" in ratios:
                # Rounded up: the table never reads better than the measurement.
                memory = f"{math.ceil(ratios['C']['rss']['geomean'] * 100) / 100:.2f}"
            label = row["job"]
            if label == "thumbnail":
                label += f" ({TEXT['zip_reference']})"
            verdict = cohort["dispositions"][row["job"]]["disposition"]
            body.append(
                [
                    label,
                    "+".join(row["inputs"]),
                    *speeds,
                    memory,
                    TEXT[f"verdict_{verdict}"],
                ]
            )
        lines += [f"### CPython {lane}", "", *_table(header, body)]
    lines += [TEXT["short_intro"], ""]
    for job, found in cohort["dispositions"].items():
        if found["disposition"] != PASS:
            short = "; ".join(
                shortfall(key, gate, cohort["rows"].get(key, {}))
                for key, gate in found["rows"].items()
            )
            lines.append(
                f"- {job} ({TEXT['verdict_' + found['disposition']]}): {short}"
            )
    return "\n".join(lines).rstrip() + "\n"


def write_markdown(path: Path, body: str, start: str = START, end: str = END) -> None:
    """Replace the generated section of `path`; a page without the markers is left alone."""
    section = f"{start}\n{body}{end}\n"
    if path.exists():
        text = path.read_text(encoding="utf-8")
        if text.count(start) != 1 or text.count(end) != 1:
            raise Refused(f"{path} has no single {start} section to replace")
        before, _, rest = text.partition(start)
        after = rest.partition(end)[2]
        section = before + section.rstrip("\n") + after
    path.write_text(section, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.fp14_report")
    parser.add_argument("receipts", nargs="+", type=Path)
    parser.add_argument("--markdown", required=True, type=Path)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--pinned-at", metavar="REV")
    parser.add_argument("--results", type=Path, metavar="PAGE")
    args = parser.parse_args(argv)
    try:
        summary = summarise(
            [json.loads(p.read_text(encoding="utf-8")) for p in args.receipts],
            args.pinned_at,
        )
        write_markdown(args.markdown, render(summary))
        if args.results:
            write_markdown(args.results, results(summary), RESULTS_START, RESULTS_END)
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 2
    if args.json:
        slim = {
            name: {k: v for k, v in cohort.items() if k != "plan"}
            for name, cohort in summary.items()
        }
        args.json.write_text(json.dumps(slim, indent=1), encoding="utf-8")
    release = summary.get(RELEASE_PLATFORM, {}).get("dispositions", {})
    passed = release and all(v["disposition"] == PASS for v in release.values())
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
