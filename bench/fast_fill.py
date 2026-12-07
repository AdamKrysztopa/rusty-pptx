"""FP11 diagnostic: batch template fills with `fast.fill_template` and with python-pptx.

    uv run python -m bench.fast_fill [--pairs 4] [--fills 1000] [--slides 20] [--workers N]
        [--out receipt.json] [--scratch DIR] [--dry-run]

One sample is one fresh `-I` child under `tests.child_watch` that makes `--fills` outputs from one
generated template, each from its own record, and times the loop from the first open to the last
save. Variants: F1 is serial `fast.fill_template`; FN is the same call from a bounded thread pool;
O1 is serial python-pptx 1.0.2 (`Presentation`, the API reference of `tests.fast.template_reference`,
`save`). Each child reports its peak RSS right after the loop. A verifier child with python-pptx
then opens every output outside the timed interval and checks it against its record. The pairs
are FN and O1 in the order `bench.receipts.block_orders` gives; F1 runs once after each pair as
the serial control. A diagnostic, not evidence: the official numbers are FP14's.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ORACLE_PY = REPO / ".venv-oracle" / "bin" / "python"
CHILD_TIMEOUT = 3600
VERIFY_TIMEOUT = 1800
HIGH_LOAD = 2.0
TARGET_SPEEDUP = 10.0
TARGET_RSS_RATIO = 1.0
PER_FILL = {
    "replacements": 9,
    "row_templates_expanded": 1,
    "rows_inserted": 3,
    "charts_updated": 1,
}
ROWS = 3
CATEGORY_REF = "Sheet1!$A$2:$A$4"
REFS = {
    "sheets": ["Sheet1"],
    "series": [
        [f"Sheet1!${column}$1", CATEGORY_REF, f"Sheet1!${column}$2:${column}$4"]
        for column in "BC"
    ],
}


def record(i: int) -> dict:
    """The data of fill `i`: output-specific text, rows and chart values, and a sparse point."""
    return {
        "name": f"Name {i}",
        "company": f"Company {i % 7}",
        "items": [
            {"title": f"Item {i}-{k}", "qty": str(i * 3 + k)} for k in range(ROWS)
        ],
        "sales": {
            "categories": ["Q1", "Q2", "Q3"],
            "series": [
                {"name": f"North {i}", "values": [i + 0.5, None, i * 2]},
                {"name": "South", "values": [i, i + 1, i + 2]},
            ],
        },
    }


def number(value) -> str:
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def expected_facts(i: int) -> dict:
    """What the pinned python-pptx must read in output `i`."""
    r = record(i)
    series = r["sales"]["series"]
    return {
        "slide": [f"Hello {r['name']} from {r['company']}"],
        "notes": f"Notes for {r['name']}",
        "table": [
            ["Item", "Qty"],
            *[["\n" + x["title"], x["qty"]] for x in r["items"]],
            ["Footer", "end"],
        ],
        "categories": r["sales"]["categories"],
        "series": [
            {
                "name": s["name"],
                "values": [None if v is None else float(v) for v in s["values"]],
            }
            for s in series
        ],
        "refs": REFS,
        "cells": {
            "B1": series[0]["name"],
            "C1": series[1]["name"],
            "A2": "Q1",
            "A3": "Q2",
            "A4": "Q3",
            "B2": number(series[0]["values"][0]),
            "B4": number(series[0]["values"][2]),
            **{f"C{n + 2}": number(v) for n, v in enumerate(series[1]["values"])},
        },
    }


def build_template(path: Path, slides: int) -> Path:
    """The template: an edited text slide with notes, a header/prototype/footer table, a category
    chart with its workbook, and `slides - 3` untouched slides."""
    import rusty_pptx
    from rusty_pptx.chart.data import CategoryChartData
    from rusty_pptx.enum.chart import XL_CHART_TYPE
    from rusty_pptx.util import Inches

    prs = rusty_pptx.Presentation()
    blank = prs.slide_layouts[6]
    box = (Inches(1), Inches(1), Inches(6), Inches(1))
    first = prs.slides.add_slide(blank)
    first.shapes.add_textbox(*box).text_frame.text = "Hello {{name}} from {{company}}"
    first.notes_slide.notes_text_frame.text = "Notes for {{name}}"
    second = prs.slides.add_slide(blank)
    table = second.shapes.add_table(
        3, 2, Inches(1), Inches(1), Inches(6), Inches(2)
    ).table
    for r, (a, b) in enumerate(
        [("Item", "Qty"), ("{{#items}}\n{{title}}", "{{qty}}"), ("Footer", "end")]
    ):
        table.cell(r, 0).text = a
        table.cell(r, 1).text = b
    third = prs.slides.add_slide(blank)
    data = CategoryChartData()
    data.categories = ["a", "b", "c"]
    data.add_series("old", (1, 2, 3))
    data.add_series("older", (3, 2, 1))
    frame = third.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        Inches(1),
        Inches(1),
        Inches(6),
        Inches(4),
        data,
    )
    frame.name = "{{@sales}}"
    for n in range(max(0, slides - 3)):
        extra = prs.slides.add_slide(blank)
        extra.shapes.add_textbox(*box).text_frame.text = f"Untouched slide {n + 4}"
        extra.shapes.add_table(
            4, 3, Inches(1), Inches(2), Inches(6), Inches(2)
        ).table.cell(0, 0).text = "Kept"
    prs.save(str(path))
    return path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def totals(reports: list[dict]) -> dict:
    out = {k: 0 for k in PER_FILL}
    for r in reports:
        for k in out:
            out[k] += r[k]
    return out


def child(variant: str, src: str, out_dir: str, fills: int, workers: int) -> dict:
    sys.path.insert(0, str(REPO))
    from bench.run import peak_rss_bytes

    records = [record(i) for i in range(fills)]
    paths = [f"{out_dir}/out-{i}.pptx" for i in range(fills)]
    clock = time.perf_counter_ns
    reports: list[dict] = []
    if variant == "O1":
        import pptx

        from tests.fast.template_reference import fill_template

        started = clock()
        for data, dst in zip(records, paths):
            prs = pptx.Presentation(src)
            result = fill_template(prs, data)
            prs.save(dst)
            reports.append(result)
        wall = clock() - started
    else:
        from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

        from rusty_pptx import fast

        def one(i: int) -> dict:
            r = fast.fill_template(src, paths[i], records[i])
            return {
                "replacements": r.replacements,
                "row_templates_expanded": r.row_templates_expanded,
                "rows_inserted": r.rows_inserted,
                "charts_updated": r.charts_updated,
                "workbooks": sum(p.endswith(".xlsx") for p in r.changed_parts),
            }

        started = clock()
        if variant == "F1":
            reports = [one(i) for i in range(fills)]
        else:
            done: dict[int, dict] = {}
            flying: dict = {}
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for i in range(fills):
                    flying[pool.submit(one, i)] = i
                    while len(flying) >= workers:
                        finished, _ = wait(flying, return_when=FIRST_COMPLETED)
                        for f in finished:
                            done[flying.pop(f)] = f.result()
                for f in list(flying):
                    done[flying.pop(f)] = f.result()
            reports = [done[i] for i in range(fills)]
        wall = clock() - started
    rss = peak_rss_bytes()
    counts = totals(reports)
    counts["workbooks"] = (
        sum(r["workbooks"] for r in reports)
        if variant != "O1"
        else counts["charts_updated"]
    )
    return {"wall_ns": wall, "rss": rss, "fills": fills, "counts": counts}


def verify(out_dir: str, fills: int, slide_count: int) -> dict:
    """Runs under python-pptx: every output against its record."""
    sys.path.insert(0, str(REPO))
    import io
    import zipfile

    from lxml import etree
    from pptx import Presentation

    S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
    paths = (
        f"{C}tx/{C}strRef/{C}f",
        f"{C}cat/{C}strRef/{C}f",
        f"{C}val/{C}numRef/{C}f",
    )
    failures, digest = [], hashlib.sha256()
    for i in range(fills):
        path = f"{out_dir}/out-{i}.pptx"
        try:
            prs = Presentation(path)
            slides = list(prs.slides)
            got = {
                "slide": [
                    r.text for r in slides[0].shapes[0].text_frame.paragraphs[0].runs
                ],
                "notes": slides[0].notes_slide.notes_text_frame.text,
            }
            tbl = slides[1].shapes[0].table
            got["table"] = [[c.text_frame.text for c in row.cells] for row in tbl.rows]
            heights = sum(row.height for row in tbl.rows)
            chart = slides[2].shapes[0].chart
            plot = chart.plots[0]
            got["categories"] = list(plot.categories)
            got["series"] = [
                {"name": s.name, "values": list(s.values)} for s in plot.series
            ]
            blob = chart.part.chart_workbook.xlsx_part.blob
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                shared = [
                    "".join(si.itertext())
                    for si in etree.fromstring(z.read("xl/sharedStrings.xml")).iter(
                        f"{S}si"
                    )
                ]
                sheet = etree.fromstring(z.read("xl/worksheets/sheet1.xml"))
                book = etree.fromstring(z.read("xl/workbook.xml"))
            got["refs"] = {
                "sheets": [e.get("name") for e in book.iter(f"{S}sheet")],
                "series": [
                    [ser.findtext(path) for path in paths]
                    for ser in chart._chartSpace.iter(f"{C}ser")
                ],
            }
            cells = {}
            for c in sheet.iter(f"{S}c"):
                v = c.find(f"{S}v")
                if v is not None:
                    cells[c.get("r")] = (
                        shared[int(v.text)] if c.get("t") == "s" else v.text
                    )
            got["cells"] = cells
            want = expected_facts(i)
            got["slide"] = ["".join(got["slide"])]
            for key in ("slide", "notes", "table", "categories", "refs", "cells"):
                if got[key] != want[key]:
                    failures.append({"output": i, "field": key})
            if got["series"] != want["series"]:
                failures.append({"output": i, "field": "series"})
            if heights != tbl._graphic_frame.height:
                failures.append({"output": i, "field": "frame height"})
            if len(slides) != slide_count:
                failures.append({"output": i, "field": "slides"})
            digest.update(json.dumps(got, sort_keys=True).encode())
        except Exception as exc:  # noqa: BLE001 - a failed reopen is a verification failure
            failures.append({"output": i, "field": "reopen", "error": repr(exc)[:200]})
    return {
        "verified": fills - len({f["output"] for f in failures}),
        "failures": failures[:20],
        "failure_count": len(failures),
        "digest": digest.hexdigest(),
    }


def sample(
    variant: str,
    src: Path,
    scratch: Path,
    key: str,
    fills: int,
    workers: int,
    slides: int,
):
    from tests import child_watch

    out_dir = scratch / key
    out_dir.mkdir()
    load = os.getloadavg()[0]
    python = str(ORACLE_PY) if variant == "O1" else sys.executable
    me = str(Path(__file__).resolve())
    verdict = child_watch.run(
        [python, "-I", me, "--child", variant, str(src), str(out_dir), str(fills)]
        + [str(workers)],
        CHILD_TIMEOUT,
    )
    record_ = {
        "variant": variant,
        "load_before": load,
        "high_load": load >= HIGH_LOAD,
        "kind": verdict.kind,
        "seconds": verdict.seconds,
        "workers": workers if variant == "FN" else 1,
    }
    try:
        if verdict.kind != "ok":
            record_["stderr"] = verdict.stderr[-1500:]
            return record_
        record_.update(json.loads(verdict.stdout.strip().splitlines()[-1]))
        record_["output_bytes"] = sum(p.stat().st_size for p in out_dir.glob("*.pptx"))
        check = child_watch.run(
            [
                str(ORACLE_PY),
                "-I",
                me,
                "--verify",
                str(out_dir),
                str(fills),
                str(slides),
            ],
            VERIFY_TIMEOUT,
        )
        if check.kind != "ok":
            record_["verify_error"] = check.stderr[-1500:]
            record_["verify"] = {"verified": 0, "failure_count": fills}
        else:
            record_["verify"] = json.loads(check.stdout.strip().splitlines()[-1])
    finally:
        for left in out_dir.glob("*"):
            left.unlink()
        out_dir.rmdir()
    return record_


def geometric_mean(values: list[float]) -> float:
    return math.exp(sum(math.log(v) for v in values) / len(values))


def spread(values: list[float]) -> dict:
    return {"median": statistics.median(values), "min": min(values), "max": max(values)}


def did_the_work(rec: dict, fills: int) -> bool:
    if rec["kind"] != "ok" or not rec["rss"]:
        return False
    wanted = {k: v * fills for k, v in PER_FILL.items()}
    wanted["workbooks"] = fills
    return (
        rec["counts"] == wanted
        and rec["verify"]["verified"] == fills
        and rec["verify"]["failure_count"] == 0
    )


def summarise(pairs, controls, fills: int) -> dict:
    valid = [
        (n, o)
        for n, o in pairs
        if did_the_work(n, fills)
        and did_the_work(o, fills)
        and n["verify"]["digest"] == o["verify"]["digest"]
    ]
    out = {
        "pairs": len(pairs),
        "valid_pairs": len(valid),
        "controls_ok": sum(did_the_work(c, fills) for c in controls),
        "complete": False,
        "outputs_verified": sum(
            s["verify"]["verified"]
            for s in [x for p in pairs for x in p] + list(controls)
            if "verify" in s
        ),
    }
    out["complete"] = bool(pairs) and len(valid) == out["controls_ok"] == len(
        controls
    ) == len(pairs)
    if not valid:
        return out
    speed = [o["wall_ns"] / n["wall_ns"] for n, o in valid]
    rss = [n["rss"] / o["rss"] for n, o in valid]
    serial = [
        (c, o)
        for c, (n, o) in zip(controls, pairs)
        if did_the_work(c, fills) and did_the_work(o, fills)
    ]
    serial_speed = [o["wall_ns"] / c["wall_ns"] for c, o in serial]
    fills_per_s = {
        name: statistics.median(fills / (s["wall_ns"] / 1e9) for s in samples)
        for name, samples in (
            ("FN", [n for n, _ in valid]),
            ("O1", [o for _, o in valid]),
            ("F1", [c for c in controls if did_the_work(c, fills)]),
        )
        if samples
    }
    out.update(
        {
            "speedup_fn_vs_o1": {
                "geomean": geometric_mean(speed),
                "min": min(speed),
                "max": max(speed),
            },
            "speedup_f1_vs_o1": (
                {"geomean": geometric_mean(serial_speed), "min": min(serial_speed)}
                if serial_speed
                else None
            ),
            "fn_over_f1_throughput": (
                fills_per_s["FN"] / fills_per_s["F1"] if "F1" in fills_per_s else None
            ),
            "fills_per_second": fills_per_s,
            "rss_ratio_fn_over_o1": {
                "geomean": geometric_mean(rss),
                "max": max(rss),
                "min": min(rss),
            },
            "wall_ns": {
                "FN": spread([n["wall_ns"] for n, _ in valid]),
                "O1": spread([o["wall_ns"] for _, o in valid]),
            },
            "rss_mib": {
                "FN": statistics.median(n["rss"] for n, _ in valid) / 2**20,
                "O1": statistics.median(o["rss"] for _, o in valid) / 2**20,
            },
            "high_load_pairs": sum(n["high_load"] or o["high_load"] for n, o in valid),
            "target": {
                "speedup_min_at_least": TARGET_SPEEDUP,
                "speedup_met": out["complete"] and min(speed) >= TARGET_SPEEDUP,
                "rss_ratio_max_at_most": TARGET_RSS_RATIO,
                "rss_met": out["complete"] and max(rss) <= TARGET_RSS_RATIO,
            },
        }
    )
    return out


def plan(pairs: int, fills: int, slides: int, workers: int) -> dict:
    from bench import receipts

    return {
        "pairs": pairs,
        "fills": fills,
        "slides": slides,
        "workers": workers,
        "orders": receipts.block_orders(pairs, f"fp11:{slides}:{fills}"),
        "per_fill": PER_FILL,
        "expected_totals": {
            **{k: v * fills for k, v in PER_FILL.items()},
            "workbooks": fills,
        },
    }


def versions() -> dict:
    import rusty_pptx

    found = subprocess.run(
        [
            str(ORACLE_PY),
            "-I",
            "-c",
            "import pptx,sys; print(pptx.__version__, sys.version)",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split(None, 1)
    return {
        "python": sys.version,
        "oracle_python": found[1].strip(),
        "python_pptx": found[0],
        "rusty_pptx_source_hash": rusty_pptx._native.__source_hash__,
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
    }


def run(args: argparse.Namespace) -> int:
    workers = args.workers or min(4, os.cpu_count() or 1)
    rows = plan(args.pairs, args.fills, args.slides, workers)
    if args.dry_run:
        print(json.dumps({"dry_run": True, "plan": rows}, indent=2))
        return 0
    base = (
        Path(args.scratch) if args.scratch else Path(os.environ.get("TMPDIR", "/tmp"))
    )
    scratch = base / f"fp11-bench-{os.getpid()}"
    scratch.mkdir(parents=True)
    receipt = {
        "plan": rows,
        "versions": versions(),
        "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "load_at_start": os.getloadavg(),
    }
    try:
        src = build_template(scratch / "template.pptx", args.slides)
        receipt["template"] = {
            "sha256": sha256(src),
            "input_bytes": src.stat().st_size,
            "slides": args.slides,
        }
        pairs, controls = [], []
        for index, order in enumerate(rows["orders"]):
            done = {}
            for letter in order:
                variant = "FN" if letter == "A" else "O1"
                done[letter] = sample(
                    variant,
                    src,
                    scratch,
                    f"{variant}-{index}",
                    args.fills,
                    workers,
                    args.slides,
                )
            pairs.append((done["A"], done["B"]))
            controls.append(
                sample(
                    "F1", src, scratch, f"F1-{index}", args.fills, workers, args.slides
                )
            )
        receipt["summary"] = summarise(pairs, controls, args.fills)
        receipt["samples"] = [
            {"fn": n, "o1": o, "f1": c} for (n, o), c in zip(pairs, controls)
        ]
    finally:
        for left in sorted(scratch.rglob("*"), reverse=True):
            left.unlink() if left.is_file() else left.rmdir()
        scratch.rmdir()
    receipt["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    receipt["load_at_end"] = os.getloadavg()
    text = json.dumps(receipt, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if receipt["summary"]["complete"] else 1


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"expected at least 1, got {value}")
    return value


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "--child":
        print(json.dumps(child(argv[1], argv[2], argv[3], int(argv[4]), int(argv[5]))))
        return 0
    if argv and argv[0] == "--verify":
        print(json.dumps(verify(argv[1], int(argv[2]), int(argv[3]))))
        return 0
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pairs", type=positive, default=4)
    ap.add_argument("--fills", type=positive, default=1000)
    ap.add_argument("--slides", type=positive, default=20)
    ap.add_argument("--workers", type=positive, default=0)
    ap.add_argument("--out")
    ap.add_argument("--scratch")
    ap.add_argument("--dry-run", action="store_true")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
