"""FAST inventory diagnostic: `inventory`, `metadata`, `thumbnail` and `extract_media` against python-pptx.

    uv run python -m bench.fast_inventory \
        --candidate-python .venv/bin/python --oracle-python .venv-oracle/bin/python \
        [--pairs 10] [--out receipt.json] [--dry-run] [--keep-decks]

Jobs run on deck300 and on two generated media decks: `large` (six 16 MiB movies) and `small`
(the same members, XML, methods and poster with 1 MiB movies). Each sample is one fresh
`python -I` process under the lanes' memory ceiling and a timeout. The candidate child times the
FAST call and a walk of every field it returns; the oracle child times python-pptx and `zipfile`
doing the same work. Extraction writes into a fresh directory made before the clock starts; the
clock stops when the output files are closed. A tile diagnostic, not evidence: FP14 owns the
official numbers.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import math
import os
import platform
import random
import shutil
import statistics
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from bench import receipts

DECK300 = REPO / "bench" / "fixtures" / "deck300.pptx"
JOBS = ("inventory", "metadata", "thumbnail", "extract")
SPEEDUP_MIN = 50.0
SPEEDUP_JOBS = ("inventory", "metadata")
RSS_GROWTH_MAX = 4 << 20
RSS_RATIO_MAX = 0.5
SMALL_MOVIE = 1 << 20
TIMEOUT = 600
SCRIPT = Path(__file__).resolve()
CANDIDATE_DEFAULT = REPO / ".venv" / "bin" / "python"
ORACLE_DEFAULT = REPO / ".venv-oracle" / "bin" / "python"
OFFICE_DOCUMENT = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
FIELDS = (
    "title",
    "subject",
    "author",
    "keywords",
    "comments",
    "category",
    "last_modified_by",
    "content_status",
    "identifier",
    "language",
    "version",
    "revision",
    "created",
    "modified",
    "last_printed",
)


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def media_plain(item) -> dict:
    return {
        "partname": item.partname,
        "content_type": item.content_type,
        "compressed_size": item.compressed_size,
        "stored_size": item.stored_size,
        "output_name": item.output_name,
    }


def inventory_plain(inv) -> dict:
    return {
        "slide_count": inv.slide_count,
        "slide_width": inv.slide_width,
        "slide_height": inv.slide_height,
        "layouts_used": [list(pair) for pair in inv.layouts_used],
        "fonts_used": list(inv.fonts_used),
        "shape_counts": [list(pair) for pair in inv.shape_counts],
        "media": [media_plain(m) for m in inv.media],
        "external_links": list(inv.external_links),
        "has_notes_count": inv.has_notes_count,
    }


def properties_plain(props) -> dict:
    out = {}
    for field in FIELDS:
        value = getattr(props, field)
        out[field] = value.isoformat() if hasattr(value, "isoformat") else value
    return out


def natural_name(partname: str) -> str:
    out = []
    for char in partname.rsplit("/", 1)[-1]:
        if char.isascii() and (char.isalnum() or char in "._-"):
            out.append(char)
        else:
            out.extend(f"%{b:02X}" for b in char.encode("utf-8"))
    return "".join(out)


def with_suffix(name: str, n: int) -> str:
    dot = name.rfind(".")
    if dot > 0:
        return f"{name[:dot]}~{n}{name[dot:]}"
    return f"{name}~{n}"


def output_names(partnames: list[str]) -> list[str]:
    natural = [natural_name(p) for p in partnames]
    taken = {n.lower() for n in natural}
    claimed: set[str] = set()
    out = []
    for name in natural:
        if name.lower() not in claimed:
            claimed.add(name.lower())
            out.append(name)
            continue
        n = 2
        while with_suffix(name, n).lower() in taken:
            n += 1
        chosen = with_suffix(name, n)
        taken.add(chosen.lower())
        claimed.add(chosen.lower())
        out.append(chosen)
    return out


def candidate_job(job: str, path: str, dest: str | None):
    from rusty_pptx import fast

    if job == "inventory":
        return lambda: inventory_plain(fast.inventory(path))
    if job == "metadata":
        return lambda: properties_plain(fast.metadata(path))
    if job == "thumbnail":
        return lambda: fast.thumbnail(path)
    return lambda: [media_plain(m) for m in fast.extract_media(path, dest, workers=1)]


def oracle_job(job: str, path: str, dest: str | None):
    from pptx import Presentation

    support = load_module("bench_oracle_fp6", REPO / "tests" / "fast" / "oracle_fp6.py")

    def inventory():
        return support.inventory_of(path, Presentation(path))

    def metadata():
        return support.metadata_of(Presentation(path))

    def thumbnail():
        from lxml import etree

        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "[Content_Types].xml" not in names or "_rels/.rels" not in names:
                raise RuntimeError("not a package")
            main = [
                rel
                for rel in etree.fromstring(z.read("_rels/.rels"))
                if rel.get("Type") == OFFICE_DOCUMENT
            ]
            if len(main) != 1 or main[0].get("TargetMode") == "External":
                raise RuntimeError("no single internal officeDocument relationship")
            if main[0].get("Target").lstrip("/") not in names:
                raise RuntimeError("the officeDocument relationship has no member")
            found = [n for n in names if support.is_thumbnail_name("/" + n)]
            if not found:
                return None
            if len(found) != 1:
                raise RuntimeError("more than one thumbnail")
            return z.read(found[0])

    def extract():
        parts = support.media_parts(Presentation(path).part.package)
        names = output_names([str(p.partname) for p in parts])
        items = []
        with zipfile.ZipFile(path) as z:
            for part, name in zip(parts, names):
                info = z.getinfo(str(part.partname).lstrip("/"))
                with (
                    z.open(info) as src,
                    open(Path(dest) / name, "xb") as sink,
                ):
                    shutil.copyfileobj(src, sink, 1 << 20)
                items.append(
                    {
                        "partname": str(part.partname),
                        "content_type": part.content_type,
                        "compressed_size": info.compress_size,
                        "stored_size": info.file_size,
                        "output_name": name,
                    }
                )
        return items

    return {
        "inventory": inventory,
        "metadata": metadata,
        "thumbnail": thumbnail,
        "extract": extract,
    }[job]


def output_size(job: str, result, dest: str | None) -> dict:
    if job == "thumbnail":
        return {"bytes": None if result is None else len(result)}
    if job == "extract":
        sizes = [(Path(dest) / m["output_name"]).stat().st_size for m in result]
        return {"files": len(result), "bytes": sum(sizes)}
    if job == "inventory":
        return {
            "slides": result["slide_count"],
            "media": len(result["media"]),
            "fonts": len(result["fonts_used"]),
        }
    return {"fields": len(result)}


def verified(job: str, result, dest: str | None):
    if job == "thumbnail":
        return None if result is None else base64.b64encode(result).decode("ascii")
    if job == "extract":
        out = []
        for item in result:
            digest = hashlib.sha256()
            with open(Path(dest) / item["output_name"], "rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
            out.append({**item, "sha256": digest.hexdigest()})
        return out
    return result


def child_info() -> dict:
    info = {
        "python": platform.python_version(),
        "minor": list(sys.version_info[:2]),
        "executable": sys.executable,
    }
    try:
        from importlib import metadata

        for name in ("rusty-pptx", "python-pptx"):
            try:
                info[name] = metadata.version(name)
            except metadata.PackageNotFoundError:
                pass
        from rusty_pptx import _native

        info["native"] = getattr(_native, "__file__", None)
        info["native_bytes"] = os.path.getsize(_native.__file__)
    except (ImportError, AttributeError, OSError):
        pass
    return info


def child(side: str, job: str, path: str, scratch: str, verify: str | None) -> dict:
    from bench.run import peak_rss_bytes

    dest = tempfile.mkdtemp(dir=scratch) if job == "extract" else None
    try:
        call = (candidate_job if side == "candidate" else oracle_job)(job, path, dest)
        if verify:
            result = call()
            Path(verify).write_text(
                json.dumps(verified(job, result, dest)), encoding="utf-8"
            )
            return {"verified": True}
        start = time.perf_counter_ns()
        result = call()
        wall = time.perf_counter_ns() - start
        rss = peak_rss_bytes()
        out = {"wall_ns": wall, "rss": rss, **output_size(job, result, dest)}
        del result
        return out
    finally:
        if dest:
            shutil.rmtree(dest, ignore_errors=True)


class SampleFailed(RuntimeError):
    def __init__(self, kind: str, detail: str):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind


def run_child(python: Path, *args: str) -> dict:
    from tests import child_watch

    verdict = child_watch.run(
        [str(python), "-I", str(SCRIPT), "--child", *args], TIMEOUT
    )
    if verdict.kind != "ok":
        raise SampleFailed(verdict.kind, f"{' '.join(args)} {verdict.stderr[-1500:]}")
    return json.loads(verdict.stdout)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def geomean(values: list[float]) -> float:
    return math.exp(statistics.fmean(math.log(v) for v in values))


def spread(values: list[float]) -> dict:
    ordered = sorted(values)
    return {"median": statistics.median(ordered), "min": ordered[0], "max": ordered[-1]}


def summarise(pairs: list[dict]) -> dict:
    speed = [p["oracle"]["wall_ns"] / p["candidate"]["wall_ns"] for p in pairs]
    rss = [p["candidate"]["rss"] / p["oracle"]["rss"] for p in pairs]
    skip = ("wall_ns", "rss")
    return {
        "wall_ms": {
            "candidate": spread([p["candidate"]["wall_ns"] / 1e6 for p in pairs]),
            "oracle": spread([p["oracle"]["wall_ns"] / 1e6 for p in pairs]),
        },
        "rss_mb": {
            "candidate": spread([p["candidate"]["rss"] / 1e6 for p in pairs]),
            "oracle": spread([p["oracle"]["rss"] / 1e6 for p in pairs]),
        },
        "speedup": {"geomean": geomean(speed), "min": min(speed)},
        "rss_ratio": {"geomean": geomean(rss), "max": max(rss)},
        "output": {k: v for k, v in pairs[0]["candidate"].items() if k not in skip},
        "oracle_output": {k: v for k, v in pairs[0]["oracle"].items() if k not in skip},
    }


def whole(row: dict | None) -> bool:
    """A row counts when it has its summary and every pair it planned."""
    if row is None or "speedup" not in row:
        return False
    return row.get("planned_pairs") in (None, row.get("pairs"))


def verdicts(results: list[dict]) -> dict:
    """The tile's pass/fail questions, answered from the per-deck results. A verdict whose rows
    lost a planned pair is incomplete and never met: the survivors are kept in the rows but do not
    stand in for the pairs that failed."""
    by = {(r["deck"], r["job"]): r for r in results}
    out = {"speedup_50x": {}, "rss_growth": {}}
    for job in SPEEDUP_JOBS:
        row = by.get(("large", job))
        if row:
            done = whole(row)
            out["speedup_50x"][job] = {
                "min": row["speedup"]["min"] if done else None,
                "geomean": row["speedup"]["geomean"] if done else None,
                "complete": done,
                "met": done and row["speedup"]["min"] >= SPEEDUP_MIN,
            }
    for job in JOBS:
        small, large = by.get(("small", job)), by.get(("large", job))
        if small and large:
            done = whole(small) and whole(large)
            entry = {"complete": done, "met": False}
            if done:
                low = small["rss_mb"]["candidate"]["median"] * 1e6
                high = large["rss_mb"]["candidate"]["median"] * 1e6
                entry.update(
                    small_bytes=low,
                    large_bytes=high,
                    delta_bytes=high - low,
                    met=high - low <= RSS_GROWTH_MAX,
                )
            out["rss_growth"][job] = entry
    out["complete"] = all(
        entry["complete"]
        for group in ("speedup_50x", "rss_growth")
        for entry in out[group].values()
    )
    return out


def prepare_decks(directory: Path) -> dict:
    """Builds `large` and `small` in `directory`; run with the oracle interpreter."""
    from bench.workloads import MEDIA_COUNT, MOVIE_BYTES, build_media_deck

    directory.mkdir(parents=True, exist_ok=True)
    large, small = directory / "large.pptx", directory / "small.pptx"
    build_media_deck(large)
    rng = random.Random(1)
    with zipfile.ZipFile(large) as src, zipfile.ZipFile(small, "w") as dst:
        for info in src.infolist():
            body = src.read(info)
            if info.filename.startswith("ppt/media/") and len(body) == MOVIE_BYTES:
                body = rng.randbytes(SMALL_MOVIE)
            dst.writestr(info, body, compress_type=info.compress_type)
    delta = 0
    with zipfile.ZipFile(large) as a, zipfile.ZipFile(small) as b:
        if a.namelist() != b.namelist():
            raise RuntimeError("the decks differ in members")
        for x, y in zip(a.infolist(), b.infolist()):
            if x.compress_type != y.compress_type:
                raise RuntimeError(f"{x.filename}: compression methods differ")
            delta += x.file_size - y.file_size
    if delta != MEDIA_COUNT * (MOVIE_BYTES - SMALL_MOVIE):
        raise RuntimeError(f"payload delta {delta}")
    return {
        "large": str(large),
        "small": str(small),
        "payload_delta_bytes": delta,
        "large_bytes": large.stat().st_size,
        "small_bytes": small.stat().st_size,
    }


def differences(candidate, oracle) -> str | None:
    from tests.fast import support

    return support.first_difference(candidate, oracle)


def preflight(
    candidate_python: Path, oracle_python: Path, deck: Path, scratch: Path
) -> None:
    with tempfile.TemporaryDirectory(dir=scratch) as folder:
        for job in JOBS:
            files = {
                side: str(Path(folder) / f"{side}-{job}.json")
                for side in ("candidate", "oracle")
            }
            run_child(
                candidate_python,
                "candidate",
                job,
                str(deck),
                str(scratch),
                files["candidate"],
            )
            run_child(
                oracle_python, "oracle", job, str(deck), str(scratch), files["oracle"]
            )
            got = json.loads(Path(files["candidate"]).read_text("utf-8"))
            want = json.loads(Path(files["oracle"]).read_text("utf-8"))
            found = differences(got, want)
            if found:
                raise RuntimeError(f"{deck.name} {job}: {found}")


def plan(pairs: int, decks: dict[str, Path]) -> list[dict]:
    return [
        {
            "deck": name,
            "job": job,
            "orders": receipts.block_orders(pairs, f"{name}:{job}"),
        }
        for name in decks
        for job in JOBS
    ]


def environment() -> dict:
    return {
        "python": platform.python_version(),
        "machine": platform.machine(),
        "system": platform.platform(),
        "cpus": os.cpu_count(),
        "load_1m": os.getloadavg()[0],
    }


def measure(
    candidate_python: Path,
    oracle_python: Path,
    pairs: int,
    decks: dict[str, Path],
    scratch: Path,
    same_minor: bool,
) -> dict:
    infos = {
        "candidate": run_child(candidate_python, "info"),
        "oracle": run_child(oracle_python, "info"),
    }
    if same_minor and infos["candidate"]["minor"] != infos["oracle"]["minor"]:
        raise RuntimeError(f"interpreter minors differ: {infos}")
    report = {
        "environment": environment(),
        "interpreters": infos,
        "same_minor_required": same_minor,
        "results": [],
        "killed": [],
    }
    for name, deck in decks.items():
        preflight(candidate_python, oracle_python, deck, scratch)
        for job in JOBS:
            samples = []
            for order in receipts.block_orders(pairs, f"{name}:{job}"):
                pair = {}
                try:
                    for side in order:
                        who, python = (
                            ("candidate", candidate_python)
                            if side == "A"
                            else ("oracle", oracle_python)
                        )
                        pair[who] = run_child(python, who, job, str(deck), str(scratch))
                except SampleFailed as failed:
                    report["killed"].append(
                        {"deck": name, "job": job, "kind": failed.kind, "order": order}
                    )
                    continue
                samples.append(pair)
            row = {
                "deck": name,
                "job": job,
                "deck_sha256": sha256(deck),
                "deck_bytes": deck.stat().st_size,
                "planned_pairs": pairs,
                "pairs": len(samples),
                "load_1m_after": os.getloadavg()[0],
            }
            if samples:
                row.update(summarise(samples))
            row["raw"] = samples
            report["results"].append(row)
    report["verdicts"] = verdicts(report["results"])
    report["environment"]["load_1m_after"] = os.getloadavg()[0]
    return report


def print_table(report: dict) -> None:
    for r in report["results"]:
        if "speedup" not in r:
            print(f"{r['deck']:>8} {r['job']:>10}  every sample was killed")
            continue
        print(
            f"{r['deck']:>8} {r['job']:>10}"
            f"  oracle/FAST wall {r['speedup']['geomean']:.1f}x (min {r['speedup']['min']:.1f}x)"
            f"  FAST {r['wall_ms']['candidate']['median']:.1f} ms {r['rss_mb']['candidate']['median']:.0f} MB"
            f"  oracle {r['wall_ms']['oracle']['median']:.0f} ms {r['rss_mb']['oracle']['median']:.0f} MB"
            f"  RSS ratio {r['rss_ratio']['geomean']:.2f} (max {r['rss_ratio']['max']:.2f})"
        )
    print(json.dumps(report["verdicts"], indent=1))
    if report["killed"]:
        print(
            f"killed samples: {len(report['killed'])}; the verdicts above are incomplete"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-python", type=Path, default=CANDIDATE_DEFAULT)
    parser.add_argument("--oracle-python", type=Path, default=ORACLE_DEFAULT)
    parser.add_argument("--pairs", type=int, default=10)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--keep-decks", action="store_true")
    parser.add_argument(
        "--deck",
        action="append",
        type=Path,
        help="measure these decks (as name=path or path) instead of the three required ones",
    )
    parser.add_argument(
        "--allow-different-minors",
        action="store_true",
        help="plumbing checks only: the numbers of such a run mean nothing",
    )
    parser.add_argument("--child", nargs="+", metavar="ARG")
    parser.add_argument("--prepare", type=Path, metavar="DIR")
    args = parser.parse_args()
    if args.prepare:
        json.dump(prepare_decks(args.prepare), sys.stdout)
        return
    if args.child:
        side, *rest = args.child
        if side == "info":
            json.dump(child_info(), sys.stdout)
            return
        job, path, scratch, *verify = rest
        json.dump(
            child(side, job, path, scratch, verify[0] if verify else None), sys.stdout
        )
        return
    if args.pairs < 1:
        parser.error("--pairs must be at least 1")
    if args.deck:
        decks = {p.stem: p for p in args.deck}
    else:
        decks = {"deck300": DECK300, "small": None, "large": None}
    if args.dry_run:
        print(
            json.dumps(
                {
                    "candidate_python": str(args.candidate_python),
                    "oracle_python": str(args.oracle_python),
                    "pairs": args.pairs,
                    "decks": list(decks),
                    "plan": plan(args.pairs, decks),
                    "speedup_min": SPEEDUP_MIN,
                    "speedup_jobs": SPEEDUP_JOBS,
                    "rss_growth_max_bytes": RSS_GROWTH_MAX,
                    "timeout_s": TIMEOUT,
                },
                indent=1,
            )
        )
        return
    generated = None
    scratch = Path(tempfile.mkdtemp(prefix="fp6-"))
    try:
        if not args.deck:
            from tests import child_watch

            made = child_watch.run(
                [str(args.oracle_python), "-I", str(SCRIPT), "--prepare", str(scratch)],
                TIMEOUT,
            )
            if made.kind != "ok":
                raise SystemExit(f"deck generation {made.kind}: {made.stderr[-1500:]}")
            generated = json.loads(made.stdout)
            decks["small"] = scratch / "small.pptx"
            decks["large"] = scratch / "large.pptx"
        report = measure(
            args.candidate_python,
            args.oracle_python,
            args.pairs,
            decks,
            scratch,
            not args.allow_different_minors,
        )
        report["generated_decks"] = generated
        if args.out:
            args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
        print_table(report)
    finally:
        if generated and args.keep_decks:
            print(f"decks kept in {scratch}", file=sys.stderr)
        else:
            shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
