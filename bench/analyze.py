"""Analysis of bench/run.py output per docs/experiments.md § Analysis.

uv run python -m bench.analyze results.json [--render docs/benchmarks.md]
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

from bench import protocol
from bench.receipts import block_schedule_problem, official_protocol_problems

W2_LITE_GATE = (protocol.Gate("W2-lite", 5.0, rss=False),)
W2_LITE_SIZE = {"W2-lite": protocol.HEADLINE["W2"]}


@dataclass(frozen=True)
class Hypothesis:
    name: str
    kind: str
    threshold: float
    samples: list[float]
    valid: bool
    reason: str = ""
    blockers: tuple[str, ...] = ()


@dataclass(frozen=True)
class Result:
    name: str
    kind: str
    threshold: float
    estimate: float
    bound: float
    level: float
    status: str
    reason: str = ""
    blocked: bool = False
    """A miss only at the level an earlier step stopped at; its own step's level holds."""


@dataclass(frozen=True)
class Summary:
    blocks: int
    reps: int
    per_op_wall: float
    q1: float
    q3: float
    per_op_cpu: float
    peak_rss: float
    output_bytes: float | None
    truncated: bool


def log_ratios(base: list[float], cand: list[float]) -> list[float]:
    if len(base) != len(cand):
        raise ValueError(f"unpaired samples: {len(base)} != {len(cand)}")
    return [math.log(b / c) for b, c in zip(base, cand)]


def bootstrap_medians(x: list[float], resamples: int, seed: object) -> list[float]:
    rng = random.Random(str(seed))
    n = len(x)
    return sorted(statistics.median(rng.choices(x, k=n)) for _ in range(resamples))


def lower_bound(boot: list[float], level: float) -> float:
    """Order statistic with at most floor(level * B) resampled medians below it."""
    return boot[min(len(boot) - 1, math.floor(level * len(boot)))]


def _count_below(boot: list[float], t: float) -> int:
    lo, hi = 0, len(boot)
    while lo < hi:
        mid = (lo + hi) // 2
        if boot[mid] < t:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _as_ratio(kind: str, log_value: float) -> float:
    return math.exp(-log_value) if kind == "rss" else math.exp(log_value)


def _binom_cdf(c: int, n: int) -> float:
    return sum(math.comb(n, j) for j in range(c + 1)) / 2**n


def sign_lower_bound(xs: list[float], level: float) -> float:
    """Distribution-free lower confidence bound of the median: X_(k) for the largest k
    with P(Bin(n, 1/2) <= k - 1) <= level, or -inf when no such k exists."""
    n, k = len(xs), 0
    while k < n and _binom_cdf(k, n) <= level:
        k += 1
    return xs[k - 1] if k else -math.inf


def _p_value(h: Hypothesis, boot: list[float]) -> float:
    if not h.valid or h.blockers or len(h.samples) < protocol.BLOCKS:
        return 1.0
    t = math.log(h.threshold)
    p_boot = _count_below(boot, t) / len(boot)
    p_sign = _binom_cdf(sum(x < t for x in h.samples), len(h.samples))
    return max(p_boot, p_sign)


def step_down(
    entries: list[tuple[Hypothesis, list[float]]], alpha: float
) -> list[Result]:
    """Holm step-down over the gated family.

    A hypothesis's bound at level a is the smaller of the percentile-bootstrap bound
    and the exact sign-test bound (binomial order statistic) of the paired log ratio;
    it holds when that bound reaches log(threshold). Order is by the larger of the two
    p-values; INVALID hypotheses, fewer than protocol.BLOCKS blocks and protocol
    violations (`blockers`) take p = 1 and can never hold. Step j uses alpha / (k - j);
    after the first hypothesis that fails, subsequent bounds use that step's level.
    """
    k = len(entries)
    order = sorted(range(k), key=lambda i: (_p_value(*entries[i]), i))
    results: dict[int, Result] = {}
    stopped_level = None
    for j, i in enumerate(order):
        h, boot = entries[i]
        own = alpha / (k - j)
        earlier = stopped_level
        level = own if earlier is None else earlier
        reasons = list(h.blockers)
        if not h.valid:
            reasons.insert(0, h.reason or "correctness failure")
        elif len(h.samples) < protocol.BLOCKS:
            reasons.append(f"n={len(h.samples)} < {protocol.BLOCKS} blocks")

        def bound_at(at, h=h, boot=boot):
            return min(lower_bound(boot, at), sign_lower_bound(sorted(h.samples), at))

        if h.samples:
            bound = bound_at(level)
            estimate = _as_ratio(h.kind, statistics.median(h.samples))
        else:
            bound, estimate = -math.inf, math.nan
        passes = not reasons and bound >= math.log(h.threshold)
        blocked = (
            earlier is not None
            and not reasons
            and not passes
            and bound_at(own) >= math.log(h.threshold)
        )
        if stopped_level is None and not passes:
            stopped_level = level
        if not h.valid:
            status = "INVALID"
        elif reasons:
            status = "unproven"
        elif not passes:
            status = "missed"
            reasons.append("bound below threshold")
        elif stopped_level is not None:
            status = "unproven"
            reasons.append("blocked by an earlier Holm step")
        else:
            status = "proven"
        results[i] = Result(
            h.name,
            h.kind,
            h.threshold,
            estimate,
            _as_ratio(h.kind, bound),
            level,
            status,
            "; ".join(reasons),
            blocked,
        )
    return [results[i] for i in range(k)]


def holm(
    hypotheses: list[Hypothesis], alpha: float, resamples: int, seed: object
) -> list[Result]:
    entries = [
        (
            h,
            bootstrap_medians(h.samples, resamples, f"{seed}:{h.name}")
            if h.samples
            else [],
        )
        for h in hypotheses
    ]
    return step_down(entries, alpha)


def _per_op(sample: dict, key: str) -> float:
    return sample[key] / sample["reps"]


def _problems(
    rec: dict | None,
    gate: protocol.Gate,
    sizes: dict[str, int] = protocol.HEADLINE,
    settings: dict | None = None,
) -> tuple[str, list[dict], tuple[str, ...]]:
    """(invalidity reason, paired blocks, protocol blockers) for one gated record."""
    if rec is None:
        return (
            f"missing: no run of {gate.workload} at size {sizes[gate.workload]}",
            [],
            (),
        )
    if rec.get("error"):
        return f"run error: {rec['error']}", [], ()
    if rec.get("skipped"):
        return f"skipped: {rec['skipped']}", [], ()
    blocks = rec["blocks"]
    if not blocks:
        return "no blocks", [], ()
    settings = settings or {}
    problem = block_schedule_problem(rec, settings.get("blocks", protocol.BLOCKS))
    if problem:
        return problem, [], ()
    blockers = list(official_protocol_problems(settings))
    pairs = []
    for b in blocks:
        for side in "AB":
            if "failed" in b.get(side, {}):
                return f"block {b['index']}: {b[side]['failed']}", [], ()
        if any(b.get(s, {}).get("started_above_ceiling") for s in "AB"):
            blockers.append(f"block {b['index']}: load wait timed out")
            continue
        for side in ("A", "B"):
            if side not in b:
                return f"block {b['index']}: side {side} missing", [], ()
        # Older receipts treated timed imports as a correctness mismatch.
        legacy_import_only = (
            b.get("mismatch")
            and all(
                m.startswith(
                    ("side A imported_while_timed:", "side B imported_while_timed:")
                )
                for m in b["mismatch"]
            )
            and any(b[s].get("imported_while_timed") for s in "AB")
            and not b.get("strict")
        )
        if not b.get("correct", False) and not legacy_import_only:
            return f"block {b['index']}: correctness evidence differs", [], ()
        pairs.append(b)
    if rec.get("truncated"):
        blockers.append("truncated by the time budget")
    if any(b[s]["wall"] < protocol.MIN_TIMED_SECONDS for b in pairs for s in "AB"):
        blockers.append(f"timed region < {protocol.MIN_TIMED_SECONDS * 1000:.0f} ms")
    imported = [b[s].get("imported_while_timed") for b in pairs for s in "AB"]
    if any(not isinstance(names, list) for names in imported):
        blockers.append("missing timed-import evidence")
    imports = sorted(
        {m for names in imported if isinstance(names, list) for m in names}
    )
    if imports:
        blockers.append(f"imports inside timed region: {', '.join(imports)}")
    readings = [b.get(s, {}).get("load1") for b in blocks for s in "AB" if s in b]
    loads = [
        v
        for v in readings
        if isinstance(v, (int, float)) and math.isfinite(v) and v >= 0
    ]
    if len(loads) != len(readings):
        blockers.append("missing or invalid load reading")
    if loads and max(loads) > protocol.LOAD_CEILING:
        blockers.append(
            f"1-min load {max(loads):.2f} above ceiling {protocol.LOAD_CEILING}"
        )
    return "", pairs, tuple(blockers)


def hypotheses_from_runs(
    runs: list[dict],
    gates: tuple[protocol.Gate, ...] = protocol.GATES,
    sizes: dict[str, int] = protocol.HEADLINE,
    *,
    settings: dict | None = None,
) -> list[Hypothesis]:
    """One time and one RSS hypothesis per gate (the preregistered family unless another is
    given), present or not."""
    by_key: dict[tuple[str, int], list[dict]] = {}
    for r in runs:
        by_key.setdefault((r["workload"], r["size"]), []).append(r)
    out: list[Hypothesis] = []
    for gate in gates:
        matches = by_key.get((gate.workload, sizes[gate.workload]), [])
        if len(matches) > 1:
            reason, blocks, blockers = "duplicate workload receipts", [], ()
        else:
            reason, blocks, blockers = _problems(
                matches[0] if matches else None, gate, sizes, settings
            )
        valid = not reason
        time_s = log_ratios(
            [_per_op(b["A"], "wall") for b in blocks],
            [_per_op(b["B"], "wall") for b in blocks],
        )
        out.append(
            Hypothesis(
                f"{gate.workload} time",
                "time",
                gate.speedup,
                time_s,
                valid,
                reason,
                blockers,
            )
        )
        if gate.rss:
            rss_s = log_ratios(
                [b["A"]["peak_rss"] for b in blocks],
                [b["B"]["peak_rss"] for b in blocks],
            )
            out.append(
                Hypothesis(
                    f"{gate.workload} rss", "rss", 1.0, rss_s, valid, reason, blockers
                )
            )
    return out


def _quantiles(x: list[float]) -> tuple[float, float]:
    if len(x) < 2:
        return x[0], x[0]
    q = statistics.quantiles(x, n=4, method="inclusive")
    return q[0], q[2]


def _is_void(block: dict) -> bool:
    return bool(block.get("void_reason")) or any(
        block.get(s, {}).get("started_above_ceiling") for s in "AB"
    )


def _summary_samples(rec: dict, side: str) -> list[dict]:
    return [
        b[side] for b in rec["blocks"] if not _is_void(b) and "wall" in b.get(side, {})
    ]


def summarize(rec: dict, side: str) -> Summary:
    samples = _summary_samples(rec, side)
    walls = [_per_op(s, "wall") for s in samples]
    q1, q3 = _quantiles(walls)
    outs = [s["output_bytes"] for s in samples if s.get("output_bytes") is not None]
    return Summary(
        blocks=len(samples),
        reps=samples[0]["reps"],
        per_op_wall=statistics.median(walls),
        q1=q1,
        q3=q3,
        per_op_cpu=statistics.median(
            _per_op(s, "cpu") for s in samples if s["cpu"] is not None
        )
        if any(s["cpu"] is not None for s in samples)
        else float("nan"),
        peak_rss=statistics.median(
            s["peak_rss"] for s in samples if s["peak_rss"] is not None
        )
        if any(s["peak_rss"] is not None for s in samples)
        else float("nan"),
        output_bytes=statistics.median(outs) if outs else None,
        truncated=rec.get("truncated", False),
    )


def _t(seconds: float) -> str:
    for unit, scale in (("s", 1.0), ("ms", 1e-3), ("µs", 1e-6), ("ns", 1e-9)):
        if seconds >= scale or unit == "ns":
            return f"{seconds / scale:.3g} {unit}"
    return str(seconds)


def _mb(n: float) -> str:
    return "–" if math.isnan(n) else f"{n / 1e6:.1f}"


def render_baseline(runs: list[dict], side: str = "A") -> str:
    lines = [
        (
            "| Workload | Size | Blocks | Reps/block | Median per op (wall) | IQR "
            "| Median per op (CPU) | Peak RSS (MB) | Output (bytes) | Max 1-min load "
            "| Timed ≥ 100 ms | Correct |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for rec in runs:
        if rec.get("error"):
            lines.append(
                f"| {rec['workload']} | {rec['size']} | 0 | – | – | – | – | – | – | – | – "
                f"| ERROR: {rec['error'][:80]} |"
            )
            continue
        if rec.get("skipped"):
            lines.append(
                f"| {rec['workload']} | {rec['size']} | 0 | – | – | – | – | – | – | – | – "
                f"| SKIPPED: {rec['skipped'][:80]} |"
            )
            continue
        samples = _summary_samples(rec, side)
        void = sum(_is_void(b) for b in rec["blocks"])
        if not samples:
            if void:
                lines.append(
                    f"| {rec['workload']} | {rec['size']} | 0, {void} void | – | – | – | – | – | – | – | – | – |"
                )
            continue
        s = summarize(rec, side)
        failed = sum("failed" in b.get(side, {}) for b in rec["blocks"])
        correct = all(b.get("correct", True) for b in rec["blocks"] if not _is_void(b))
        blocks = f"{s.blocks}{' (budget)' if s.truncated else ''}"
        blocks += f", {failed} failed" if failed else ""
        blocks += f", {void} void" if void else ""
        out = "–" if s.output_bytes is None else f"{s.output_bytes:,.0f}"
        cpu = "–" if math.isnan(s.per_op_cpu) else _t(s.per_op_cpu)
        loads = [s["load1"] for s in samples if s.get("load1") is not None]
        load = f"{max(loads):.2f}" if loads else "–"
        walls = [s["wall"] for s in samples]
        timed = (
            "yes"
            if min(walls) >= protocol.MIN_TIMED_SECONDS
            else f"NO ({_t(min(walls))})"
        )
        lines.append(
            f"| {rec['workload']} | {rec['size']} | {blocks} | {s.reps} | {_t(s.per_op_wall)} "
            f"| {_t(s.q1)}–{_t(s.q3)} | {cpu} | {_mb(s.peak_rss)} | {out} | {load} | {timed} "
            f"| {'yes' if correct else 'NO'} |"
        )
    return "\n".join(lines)


def render_comparison(
    runs: list[dict],
    alpha: float,
    resamples: int,
    seed: object,
    *,
    settings: dict | None = None,
) -> str:
    results = holm(
        hypotheses_from_runs(runs, settings=settings), alpha, resamples, seed
    )
    table = _render_hypotheses(results)
    if any(r["workload"] == "W2-lite" and "B" in r.get("libs", {}) for r in runs):
        lite = hypotheses_from_runs(runs, W2_LITE_GATE, W2_LITE_SIZE, settings=settings)
        table += "\n\n**W2-lite go/no-go**\n\n" + _render_hypotheses(
            holm(lite, alpha, resamples, seed)
        )
    return table


def _render_hypotheses(results: list[Result]) -> str:
    lines = [
        (
            "| Hypothesis | Threshold | Estimate | Bound at Holm level (bootstrap ∧ sign test) "
            "| Holm level | Status | Reason |"
        ),
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        if r.kind == "rss":
            thr, est, bnd = (
                f"ratio ≤ {r.threshold:g}",
                f"{r.estimate:.3f}",
                f"≤ {r.bound:.3f}",
            )
        else:
            thr, est, bnd = (
                f"speedup ≥ {r.threshold:g}",
                f"{r.estimate:.2f}×",
                f"≥ {r.bound:.2f}×",
            )
        lines.append(
            f"| {r.name} | {thr} | {est} | {bnd} | {r.level:.4f} | {r.status} | {r.reason} |"
        )
    return "\n".join(lines)


def replace_section(doc: str, name: str, body: str) -> str:
    begin, end = f"<!-- BEGIN {name} -->\n", f"<!-- END {name} -->"
    i, j = doc.find(begin), doc.find(end)
    if i < 0 or j < i:
        raise ValueError(f"markers for {name!r} not found")
    return doc[: i + len(begin)] + body + "\n" + doc[j:]


def render_meta(meta: dict) -> str:
    keys = (
        "timestamp",
        "git_commit",
        "cpu",
        "cpu_count",
        "memory_bytes",
        "os",
        "machine",
        "python",
        "python_build",
        "gil_enabled",
        "power",
        "governor",
        "loadavg",
        "packages",
        "uv_lock_sha256",
        "wheel_sha256",
    )
    rows = ["| Field | Value |", "|---|---|"]
    for k in keys:
        if k in meta:
            v = meta[k]
            if isinstance(v, dict):
                v = ", ".join(f"{a} {b}" for a, b in v.items())
            rows.append(f"| {k} | {str(v).replace('|', '/')} |")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="+", type=Path)
    ap.add_argument("--render", type=Path)
    ap.add_argument("--section", default="baseline")
    ap.add_argument(
        "--fail-on-invalid",
        action="store_true",
        help="exit 1 for any INVALID gated workload",
    )
    args = ap.parse_args(argv)
    runs: list[dict] = []
    meta: dict = {}
    settings: dict = {}
    seen = set()
    volatile = {"timestamp", "loadavg"}
    for index, p in enumerate(args.results):
        data = json.loads(p.read_text())
        if index == 0:
            meta, settings = data["meta"], data.get("protocol", {})
        else:
            different = sorted(
                k
                for k in (meta.keys() | data["meta"].keys()) - volatile
                if meta.get(k) != data["meta"].get(k)
            )
            if different or settings != data.get("protocol", {}):
                ap.error(
                    f"incompatible benchmark receipts: {args.results[0]} and {p} "
                    f"(differing metadata: {', '.join(different) or 'protocol'})"
                )
        for rec in data["runs"]:
            key = rec["workload"], rec["size"]
            if key in seen:
                ap.error(f"duplicate workload and size {key} in {p}")
            seen.add(key)
            runs.append(rec)
    paired = any("B" in r.get("libs", {}) for r in runs)
    body = render_meta(meta) + "\n\n" + render_baseline(runs)
    if paired:
        body += "\n\n**Candidate samples**\n\n" + render_baseline(runs, "B")
        body += "\n\n" + render_comparison(
            runs,
            protocol.ALPHA,
            protocol.BOOTSTRAP_RESAMPLES,
            protocol.BOOTSTRAP_SEED,
            settings=settings,
        )
    if args.render:
        doc = args.render.read_text()
        args.render.write_text(replace_section(doc, args.section, body))
    else:
        print(body)
    return int(
        args.fail_on_invalid
        and any(not h.valid for h in hypotheses_from_runs(runs, settings=settings))
    )


if __name__ == "__main__":
    sys.exit(main())
