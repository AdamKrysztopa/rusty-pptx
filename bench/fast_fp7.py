"""FAST chart export and effective-parse diagnostic, not release evidence (FP14 owns that).

    uv run python -m bench.fast_fp7 --charts auto --deck300 bench/fixtures/deck300.pptx \
        --pairs 10 --out SCRATCH/fp7.json

EXPORT: the installed wheel's `fast.chart_data(path)` plus `to_csv()` of every result, against
`pptx.Presentation(path)` plus the addressed cache walk of `tests/fast/oracle_fp7.py` and an
equivalent `csv.writer` projection, from before the deck is opened to after the last CSV string
exists. EFFECTIVE: `fast.parse(path, effective=True)` against `fast.parse(path)`, same wheel, on
`deck300` (no run takes a paragraph default: the floor) and on a deck derived from it in which
every run's size and Latin face live only in its paragraph's `a:defRPr`. A timing is credited
only when its deck has size and font-name fallbacks.

Every sample is one fresh `-I` child under `tests.child_watch` and its 2 GB ceiling, times itself
with `perf_counter_ns` and reports its peak RSS with the results alive. AB and BA alternate.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import platform
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

SELF = Path(__file__).resolve()
DECK300 = REPO / "bench" / "fixtures" / "deck300.pptx"
ORACLE_PY = REPO / ".venv-oracle" / "bin" / "python"
FRAMES_WANTED = 50
ROWS_WANTED = 10_000
CHART_PARTS = 80
SERIES_PER_CHART = 2
POINTS_PER_SERIES = 64
SAMPLE_TIMEOUT = 600
TARGETS = {
    "export speedup at least": 10.0,
    "export RSS ratio at most": 1.0,
    "effective cost at most": 1.30,
}


# ---- children


def peak_rss() -> int | None:
    from bench.run import peak_rss_bytes

    return peak_rss_bytes()


def digest(texts: list[str]) -> str:
    sha = hashlib.sha256()
    for text in texts:
        sha.update(text.encode("utf-8"))
        sha.update(b"\0")
    return sha.hexdigest()


def rows_of(texts: list[str]) -> int:
    """Data rows of CSV texts; a quoted line break inside a cell is not a row."""
    return sum(
        len(list(csv.reader(io.StringIO(text, newline="")))) - 1 for text in texts
    )


def logical_digest(path: Path) -> str:
    """The package's members and their bytes, not the zip container that holds them."""
    sha = hashlib.sha256()
    with zipfile.ZipFile(path) as package:
        for name in sorted(package.namelist()):
            sha.update(name.encode("utf-8") + b"\0")
            sha.update(package.read(name) + b"\0")
    return sha.hexdigest()


def child_export_fast(path: str) -> dict:
    from rusty_pptx import fast

    baseline = peak_rss()
    start = time.perf_counter_ns()
    charts = fast.chart_data(path)
    texts = [chart.to_csv() for chart in charts]
    wall = time.perf_counter_ns() - start
    return {
        "wall_ns": wall,
        "rss": peak_rss(),
        "baseline_rss": baseline,
        "charts": len(texts),
        "rows": rows_of(texts),
        "digest": digest(texts),
    }


def child_export_python(path: str) -> dict:
    sys.path.insert(0, str(REPO / "tests" / "fast"))
    import oracle_fp7
    from pptx import Presentation

    baseline = peak_rss()
    start = time.perf_counter_ns()
    prs = Presentation(path)
    records = oracle_fp7.walk(prs)
    texts = [oracle_fp7.projection(record) for record in records]
    wall = time.perf_counter_ns() - start
    return {
        "wall_ns": wall,
        "rss": peak_rss(),
        "baseline_rss": baseline,
        "charts": len(texts),
        "rows": rows_of(texts),
        "digest": digest(texts),
    }


def child_parse(path: str, effective: bool) -> dict:
    from rusty_pptx import fast

    baseline = peak_rss()
    start = time.perf_counter_ns()
    deck = fast.parse(path, effective=effective)
    wall = time.perf_counter_ns() - start
    return {
        "wall_ns": wall,
        "rss": peak_rss(),
        "baseline_rss": baseline,
        "slides": len(deck.slides),
    }


def child_phases(path: str, effective: bool) -> dict:
    from rusty_pptx import _native

    deck, (open_ns, extract_ns, materialise_ns) = _native._fast_parse_timed(
        path, effective=effective
    )
    return {
        "open_ns": open_ns,
        "extract_ns": extract_ns,
        "materialise_ns": materialise_ns,
        "slides": len(deck.slides),
    }


def child_fallbacks(path: str) -> dict:
    """How many runs and fields took a paragraph default in `path`."""
    from rusty_pptx import fast

    plain = fast.parse(path)
    effective = fast.parse(path, effective=True)
    out = {"runs": 0, "size": 0, "font_name": 0, "runs_with_a_fallback": 0}

    def runs(deck):
        for slide in deck.slides:
            stack = list(slide.shapes)
            frames = []
            while stack:
                shape = stack.pop(0)
                stack = [*shape.shapes, *stack]
                if shape.text_frame is not None:
                    frames.append(shape.text_frame)
                if shape.table is not None:
                    frames += [
                        c.text_frame
                        for r in shape.table.rows
                        for c in r.cells
                        if c.text_frame is not None
                    ]
            if slide.notes is not None and slide.notes.text_frame is not None:
                frames.append(slide.notes.text_frame)
            for frame in frames:
                for paragraph in frame.paragraphs:
                    yield from paragraph.runs

    plain_runs, effective_runs = list(runs(plain)), list(runs(effective))
    if len(plain_runs) != len(effective_runs):
        raise AssertionError("the two modes walk different runs")
    for before, after in zip(plain_runs, effective_runs):
        out["runs"] += 1
        sized = before.size != after.size
        named = before.font_name != after.font_name
        out["size"] += sized
        out["font_name"] += named
        out["runs_with_a_fallback"] += sized or named
    return out


CHILDREN = {
    "export-fast": child_export_fast,
    "export-python": child_export_python,
    "effective": lambda path: child_parse(path, True),
    "plain": lambda path: child_parse(path, False),
    "phases-effective": lambda path: child_phases(path, True),
    "phases-plain": lambda path: child_phases(path, False),
    "fallbacks": child_fallbacks,
}


# ---- the chart deck


def make_charts(out: str) -> None:
    """The scratch chart deck: 80 chart parts, two series of 64 points each, category and XY
    charts alternating, four to a slide. Values come from the position alone."""
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData, XyChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    prs = Presentation()
    slide = None
    for n in range(CHART_PARTS):
        if n % 4 == 0:
            slide = prs.slides.add_slide(prs.slide_layouts[6])
        left, top = Inches(0.2 + 4.8 * (n % 2)), Inches(0.2 + 3.6 * ((n // 2) % 2))
        if n % 2 == 0:
            data = CategoryChartData()
            data.categories = [f"c{n}-{i}" for i in range(POINTS_PER_SERIES)]
            for s in range(SERIES_PER_CHART):
                data.add_series(
                    f"s{s}",
                    [
                        ((n + 1) * (s + 2) * (i + 1)) % 97 / 4
                        for i in range(POINTS_PER_SERIES)
                    ],
                )
            kind = XL_CHART_TYPE.COLUMN_CLUSTERED
        else:
            data = XyChartData()
            for s in range(SERIES_PER_CHART):
                series = data.add_series(f"s{s}")
                for i in range(POINTS_PER_SERIES):
                    series.add_data_point(i * 1.5 + s, ((n + 1) * (i + 3 + s)) % 89 / 3)
            kind = XL_CHART_TYPE.XY_SCATTER
        slide.shapes.add_chart(kind, left, top, Inches(4.6), Inches(3.4), data)
    prs.save(out)


def make_inheriting(source: str, out: str) -> None:
    """`source` with every run's size and Latin face moved to its paragraph's `a:defRPr`: the
    paragraph keeps the run's own value, or 18 pt Calibri where the run had none. Slide shapes
    and table cells are rewritten; notes are left alone."""
    from pptx import Presentation
    from pptx.oxml.ns import qn

    def lift(paragraph):
        runs = list(paragraph._p.iterchildren(qn("a:r")))
        size, face = None, None
        for run in runs:
            r_pr = run.find(qn("a:rPr"))
            if r_pr is None:
                continue
            if size is None and r_pr.get("sz") is not None:
                size = r_pr.get("sz")
            latin = r_pr.find(qn("a:latin"))
            if face is None and latin is not None:
                face = latin.get("typeface")
        if not runs:
            return
        default = paragraph._p.get_or_add_pPr().get_or_add_defRPr()
        default.set("sz", size or "1800")
        latin = default.get_or_add_latin()
        latin.set("typeface", face or "Calibri")
        for run in runs:
            r_pr = run.find(qn("a:rPr"))
            if r_pr is None:
                continue
            r_pr.attrib.pop("sz", None)
            own = r_pr.find(qn("a:latin"))
            if own is not None:
                r_pr.remove(own)

    def frames(shapes):
        for shape in shapes:
            tag = shape._element.tag
            if tag == qn("p:grpSp"):
                yield from frames(shape.shapes)
            elif tag == qn("p:sp") and shape._element.txBody is not None:
                yield shape.text_frame
            elif tag == qn("p:graphicFrame") and shape._element.xpath(
                "./a:graphic/a:graphicData/a:tbl"
            ):
                for row in shape.table.rows:
                    for cell in row.cells:
                        if cell._tc.txBody is not None:
                            yield cell.text_frame

    prs = Presentation(source)
    for slide in prs.slides:
        for frame in frames(slide.shapes):
            for paragraph in frame.paragraphs:
                lift(paragraph)
    prs.save(out)


def richest_corpus_deck() -> tuple[Path | None, int, int]:
    """The corpus deck with the most chart frames, with its frame and row counts."""
    from rusty_pptx import fast

    from tests.fast import support

    best = (None, 0, 0)
    for path in support.inputs():
        charts = fast.chart_data(path)
        rows = rows_of([c.to_csv() for c in charts])
        if len(charts) > best[1]:
            best = (path, len(charts), rows)
    return best


def choose_charts(scratch: Path) -> tuple[Path, dict]:
    path, frames, rows = richest_corpus_deck()
    note = {"best corpus deck frames": frames, "best corpus deck rows": rows}
    if path is not None and frames >= FRAMES_WANTED and rows >= ROWS_WANTED:
        return path, {**note, "source": "corpus", "name": path.name}
    target = scratch / "fp7-charts.pptx"
    subprocess.run(
        [str(ORACLE_PY), "-I", str(SELF), "--make-charts", str(target)], check=True
    )
    return target, {**note, "source": "generated", "name": target.name}


def choose_inheriting(deck300: Path, scratch: Path, given: str) -> tuple[Path, dict]:
    if given != "auto":
        return Path(given), {"source": "given", "name": Path(given).name}
    target = scratch / "fp7-inheriting.pptx"
    subprocess.run(
        [
            str(ORACLE_PY),
            "-I",
            str(SELF),
            "--make-inherit",
            str(target),
            "--deck300",
            str(deck300),
        ],
        check=True,
    )
    return target, {"source": "generated from deck300", "name": target.name}


# ---- the parent


def sample(python: str, mode: str, path: Path) -> dict:
    from tests import child_watch

    verdict = child_watch.run(
        [python, "-I", str(SELF), "--child", mode, str(path)], SAMPLE_TIMEOUT
    )
    if verdict.kind != "ok":
        return {"failed": f"{mode}: {verdict.kind} {verdict.stderr[-600:]}"}
    return json.loads(verdict.stdout)


def geometric_mean(values: list[float]) -> float:
    return math.exp(sum(math.log(v) for v in values) / len(values))


def spread(values: list[float]) -> dict:
    ordered = sorted(values)
    middle = len(ordered) // 2
    median = (
        ordered[middle]
        if len(ordered) % 2
        else (ordered[middle - 1] + ordered[middle]) / 2
    )
    return {"median": median, "min": ordered[0], "max": ordered[-1]}


def ratios(first: list[dict], second: list[dict], key: str) -> dict:
    """Second over first, pair by pair, and its geometric mean and observed range."""
    if len(first) != len(second):
        raise AssertionError("ratio sides differ in length")
    pairs = [b[key] / a[key] for a, b in zip(first, second)]
    return {
        "geomean": geometric_mean(pairs),
        "min": min(pairs),
        "max": max(pairs),
        "pairs": pairs,
    }


def paired(
    python_a: str, mode_a: str, python_b: str, mode_b: str, path: Path, pairs: int
):
    a, b, failed = [], [], []
    for pair in range(pairs):
        order = [("a", python_a, mode_a), ("b", python_b, mode_b)]
        if pair % 2:
            order.reverse()
        got = {}
        for label, python, mode in order:
            got[label] = sample(python, mode, path)
        if "failed" in got["a"] or "failed" in got["b"]:
            failed += [g["failed"] for g in got.values() if "failed" in g]
            continue
        a.append(got["a"])
        b.append(got["b"])
    return a, b, failed


def summarise_export(
    fast_runs: list[dict], python_runs: list[dict], failed: list[str]
) -> dict:
    """Wall and RSS of both sides, the paired ratios and what the output equivalence found."""
    problems = list(failed)
    for label, runs in (("fast", fast_runs), ("python", python_runs)):
        for key in ("charts", "rows", "digest"):
            if len({r[key] for r in runs}) > 1:
                problems.append(f"{label} samples disagree on {key}")
    for key in ("charts", "rows", "digest"):
        if fast_runs and python_runs and fast_runs[0][key] != python_runs[0][key]:
            problems.append(f"fast and python output differ in {key}")
    if not fast_runs:
        return {"problems": [*problems, "no pair finished"]}
    wall = ratios(fast_runs, python_runs, "wall_ns")
    rss = ratios(python_runs, fast_runs, "rss")
    return {
        "charts": fast_runs[0]["charts"],
        "rows": fast_runs[0]["rows"],
        "digest": fast_runs[0]["digest"],
        "wall_ms": {
            "fast": spread([r["wall_ns"] / 1e6 for r in fast_runs]),
            "python": spread([r["wall_ns"] / 1e6 for r in python_runs]),
        },
        "peak_rss_mb": {
            "fast": spread([r["rss"] / 1e6 for r in fast_runs]),
            "python": spread([r["rss"] / 1e6 for r in python_runs]),
        },
        "baseline_rss_mb": {
            "fast": fast_runs[0]["baseline_rss"] / 1e6,
            "python": python_runs[0]["baseline_rss"] / 1e6,
        },
        "speedup": wall,
        "rss_ratio": rss,
        "meets_speedup": wall["geomean"] >= TARGETS["export speedup at least"],
        "meets_rss": rss["geomean"] <= TARGETS["export RSS ratio at most"],
        "problems": problems,
    }


def inheritance_problems(fallbacks: dict) -> list[str]:
    if "failed" in fallbacks:
        return [fallbacks["failed"]]
    return [
        f"the workload has no {field} fallbacks"
        for field in ("size", "font_name")
        if not fallbacks.get(field)
    ]


def summarise_effective(
    plain: list[dict],
    effective: list[dict],
    failed: list[str],
    fallbacks: dict | None = None,
) -> dict:
    """The effective-over-plain cost. With `fallbacks`, the timing is credited only when the
    deck has runs that took a size and a typeface from their paragraph."""
    if not plain:
        return {"problems": [*failed, "no pair finished"]}
    cost = ratios(plain, effective, "wall_ns")
    rss = ratios(plain, effective, "rss")
    problems = list(failed)
    if fallbacks is not None:
        problems += inheritance_problems(fallbacks)
    credited = fallbacks is None or not inheritance_problems(fallbacks)
    return {
        "wall_ms": {
            "plain": spread([r["wall_ns"] / 1e6 for r in plain]),
            "effective": spread([r["wall_ns"] / 1e6 for r in effective]),
        },
        "peak_rss_mb": {
            "plain": spread([r["rss"] / 1e6 for r in plain]),
            "effective": spread([r["rss"] / 1e6 for r in effective]),
        },
        "cost": cost,
        "rss_ratio": rss,
        "meets_cost": credited and cost["geomean"] <= TARGETS["effective cost at most"],
        "problems": problems,
    }


def structured_equal(path: Path) -> dict:
    """Outside the timed interval: the candidate's chart records equal the oracle's."""
    import json as _json

    from rusty_pptx import fast

    from tests.fast import support
    from tests.fast.tree import to_tree

    oracle = support.run_oracle(
        path, REPO / "tests" / "fast" / "oracle_fp7.py", mode="charts"
    )
    expected = oracle["charts"]
    for chart in expected:
        chart.pop("errors")
        chart.pop("string_x")
    candidate = _json.loads(_json.dumps([to_tree(c) for c in fast.chart_data(path)]))
    for chart in candidate:
        chart.pop("diagnostics")
    found = support.first_difference(candidate, expected, "charts")
    return {"equal": found is None, "first_difference": found}


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_head() -> str:
    done = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip()


def environment(pairs: int) -> dict:
    version = subprocess.run(
        [str(ORACLE_PY), "-I", "-c", "import pptx; print(pptx.__version__)"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    from importlib import metadata

    return {
        "python": platform.python_version(),
        "oracle_python": subprocess.run(
            [
                str(ORACLE_PY),
                "-I",
                "-c",
                "import platform; print(platform.python_version())",
            ],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip(),
        "python_pptx": version,
        "rusty_pptx": metadata.version("rusty-pptx"),
        "machine": platform.machine(),
        "system": platform.platform(),
        "commit": git_head(),
        "cpus": os.cpu_count(),
        "load_1m_before": os.getloadavg()[0],
        "pairs": pairs,
        "targets": TARGETS,
    }


def measure_effective(here: str, deck: Path, pairs: int, gate: bool) -> dict:
    plain, effective, failed = paired(here, "plain", here, "effective", deck, pairs)
    fallbacks = sample(here, "fallbacks", deck)
    summary = summarise_effective(plain, effective, failed, fallbacks if gate else None)
    summary["fallbacks"] = fallbacks
    if (
        summary.get("cost")
        and summary["cost"]["geomean"] > TARGETS["effective cost at most"]
    ):
        summary["phases_ms"] = {
            mode: {
                key: spread([r[key] / 1e6 for r in runs])
                for key in ("open_ns", "extract_ns", "materialise_ns")
            }
            for mode, runs in (
                ("plain", [sample(here, "phases-plain", deck) for _ in range(pairs)]),
                (
                    "effective",
                    [sample(here, "phases-effective", deck) for _ in range(pairs)],
                ),
            )
        }
    return summary


def run(
    charts_arg: str, deck300: Path, pairs: int, scratch: Path, inherit_arg: str = "auto"
) -> dict:
    here = sys.executable
    report = {"environment": environment(pairs)}
    if charts_arg == "auto":
        charts, chosen = choose_charts(scratch)
    else:
        charts, chosen = (
            Path(charts_arg),
            {"source": "given", "name": Path(charts_arg).name},
        )
    report["charts_deck"] = {**chosen, "sha256": file_hash(charts)}
    report["deck300"] = {"sha256": file_hash(deck300)}
    report["structured_equality"] = structured_equal(charts)

    fast_runs, python_runs, failed = paired(
        here, "export-fast", str(ORACLE_PY), "export-python", charts, pairs
    )
    report["export"] = summarise_export(fast_runs, python_runs, failed)

    report["effective"] = measure_effective(here, deck300, pairs, gate=False)
    inheriting, chosen = choose_inheriting(deck300, scratch, inherit_arg)
    report["inheritance_deck"] = {
        **chosen,
        "sha256": file_hash(inheriting),
        "members_sha256": logical_digest(inheriting),
    }
    report["effective_inheriting"] = measure_effective(
        here, inheriting, pairs, gate=True
    )
    report["environment"]["load_1m_after"] = os.getloadavg()[0]
    return report


def headline(report: dict) -> list[str]:
    lines = []
    export = report["export"]
    if "speedup" in export:
        lines.append(
            f"EXPORT {export['charts']} charts {export['rows']} rows: "
            f"speedup {export['speedup']['geomean']:.1f}x "
            f"({export['speedup']['min']:.1f}-{export['speedup']['max']:.1f}), "
            f"RSS fast/python {export['rss_ratio']['geomean']:.2f}"
        )
    for label, key in (
        ("EFFECTIVE floor (no inheritance)", "effective"),
        ("EFFECTIVE inheriting", "effective_inheriting"),
    ):
        effective = report[key]
        if "cost" in effective:
            seen = effective["fallbacks"]
            lines.append(
                f"{label} cost {effective['cost']['geomean']:.3f}x "
                f"({effective['cost']['min']:.3f}-{effective['cost']['max']:.3f}), "
                f"RSS {effective['rss_ratio']['geomean']:.3f}, "
                f"{seen.get('size')} size and {seen.get('font_name')} name fallbacks "
                f"in {seen.get('runs')} runs"
            )
    problems = [
        *export.get("problems", []),
        *report["effective"].get("problems", []),
        *report["effective_inheriting"].get("problems", []),
    ]
    lines += [f"PROBLEM {p}" for p in problems]
    if not report["structured_equality"]["equal"]:
        lines.append(f"PROBLEM structured equality: {report['structured_equality']}")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--charts", default="auto")
    parser.add_argument("--deck300", default=str(DECK300))
    parser.add_argument("--pairs", type=int, default=10)
    parser.add_argument("--out")
    parser.add_argument("--child", nargs=2, metavar=("MODE", "PATH"))
    parser.add_argument("--inherit", default="auto")
    parser.add_argument("--make-charts", metavar="OUT")
    parser.add_argument("--make-inherit", metavar="OUT")
    args = parser.parse_args()
    if args.make_charts:
        make_charts(args.make_charts)
        return
    if args.make_inherit:
        make_inheriting(args.deck300, args.make_inherit)
        return
    if args.child:
        mode, path = args.child
        json.dump(CHILDREN[mode](path), sys.stdout)
        return
    with tempfile.TemporaryDirectory() as scratch:
        report = run(
            args.charts, Path(args.deck300), args.pairs, Path(scratch), args.inherit
        )
    text = json.dumps(report, indent=1)
    if args.out:
        Path(args.out).write_text(text)
    print("\n".join(headline(report)))


if __name__ == "__main__":
    main()
