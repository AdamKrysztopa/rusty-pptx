"""FP8 diagnostic: open, assign the core title, save, with and without the ZIP passthrough writer.

    uv run python -m bench.fast_zip_write [--decks deck300 media] [--pairs-deck 10]
        [--pairs-media 6] [--out receipt.json] [--scratch DIR] [--dry-run]

Variants: F is `_native._fast_zip_rewrite(src, dst, core_title=...)`; C is
`rusty_pptx.Presentation(src)`, a title assignment and `save(dst)`; O is the same script body on
python-pptx. Each sample is one fresh `-I` child under `tests.child_watch`, with a fresh output
path; F is paired with C and with O, in the order `bench.receipts.block_orders` gives. The
output is checked outside the child. A diagnostic, not evidence: the official numbers wait for
the T31 quiet window.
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
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TITLE = "FP8 measurement title Δ"
CORE = "docProps/core.xml"
BASELINES = ("C", "O")
VARIANT_NAMES = {
    "F": "fast zip rewrite",
    "C": "rusty_pptx Presentation",
    "O": "python-pptx 1.0.2",
}
CHILD_TIMEOUT = 600
DECKS = {
    "deck10": REPO / "bench" / "fixtures" / "deck10.pptx",
    "deck300": REPO / "bench" / "fixtures" / "deck300.pptx",
    "media": None,
}
HIGH_LOAD = 2.0
ORACLE_PROBE = (
    "import json, pptx, sys; print(json.dumps({'python_pptx': pptx.__version__, "
    "'python': sys.version, 'python_minor': list(sys.version_info[:2])}))"
)


def oracle_python() -> Path:
    sys.path.insert(0, str(REPO / "scripts"))
    import oracle_envs

    return oracle_envs.venv_python(oracle_envs.ORACLE_VENV)


def child(variant: str, src: str, dst: str, title: str) -> dict:
    sys.path.insert(0, str(REPO))
    from bench.run import peak_rss_bytes

    if variant == "F":
        from rusty_pptx import _native
    elif variant == "C":
        import rusty_pptx as library
    else:
        import pptx as library
    clock = time.perf_counter_ns
    started = clock()
    if variant == "F":
        open_ns, edit_ns, save_ns = _native._fast_zip_rewrite(
            src, dst, core_title=title
        )
    else:
        t0 = clock()
        prs = library.Presentation(src)
        t1 = clock()
        prs.core_properties.title = title
        t2 = clock()
        prs.save(dst)
        t3 = clock()
        open_ns, edit_ns, save_ns = t1 - t0, t2 - t1, t3 - t2
    wall = clock() - started
    return {
        "wall_ns": wall,
        "open_ns": open_ns,
        "edit_ns": edit_ns,
        "save_ns": save_ns,
        "rss": peak_rss_bytes(),
    }


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def inventory(path: Path) -> dict:
    """The members a raw copy takes as they are, and the ones the fallback decodes."""
    raw = fallback = raw_bytes = fallback_bytes = 0
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if info.flag_bits & 0x0008 or info.compress_type not in (0, 8):
                fallback += 1
                fallback_bytes += info.compress_size
            else:
                raw += 1
                raw_bytes += info.compress_size
        return {
            "members": len(z.infolist()),
            "archive_bytes": path.stat().st_size,
            "compressed_bytes": sum(i.compress_size for i in z.infolist()),
            "uncompressed_bytes": sum(i.file_size for i in z.infolist()),
            "raw_members": raw,
            "raw_member_bytes": raw_bytes,
            "fallback_members": fallback,
            "fallback_member_bytes": fallback_bytes,
        }


def title_of(path: Path) -> str | None:
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read(CORE))
    found = root.find("{http://purl.org/dc/elements/1.1/}title")
    return None if found is None else found.text


def member_digests(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as z:
        return {i.filename: hashlib.sha256(z.read(i)).hexdigest() for i in z.infolist()}


def check_output(src: Path, dst: Path, variant: str, reference: dict[str, str]) -> dict:
    """Run outside the child: the title is set, which members equal the source's, and whether the
    members are the expected ones: the source's with a new core part for F, `reference` (an
    untimed python-pptx save) for a baseline."""
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst) as b:
        before = {i.filename: a.read(i) for i in a.infolist()}
        after = {i.filename: b.read(i) for i in b.infolist()}
        order_kept = a.namelist() == b.namelist()
    changed = sorted(
        k for k in set(before) | set(after) if before.get(k) != after.get(k)
    )
    title_ok = title_of(dst) == TITLE
    if variant == "F":
        content_ok = changed == [CORE] and order_kept and title_ok
    else:
        content_ok = member_digests(dst) == reference
    return {
        "title_ok": title_ok,
        "content_ok": content_ok,
        "changed_members": changed,
        "only_core_changed": changed == [CORE],
        "source_order_kept": order_kept,
        "output_bytes": dst.stat().st_size,
        "variant": variant,
    }


def python_for(variant: str) -> str:
    return str(oracle_python()) if variant == "O" else sys.executable


def sample(
    variant: str, src: Path, scratch: Path, index: int, reference: dict[str, str]
) -> dict:
    from tests import child_watch

    dst = scratch / f"out-{variant}-{index}.pptx"
    load = os.getloadavg()[0]
    verdict = child_watch.run(
        [python_for(variant), "-I", str(Path(__file__).resolve()), "--child", variant]
        + [str(src), str(dst), TITLE],
        CHILD_TIMEOUT,
    )
    record = {
        "variant": variant,
        "load_before": load,
        "high_load": load >= HIGH_LOAD,
        "kind": verdict.kind,
        "seconds": verdict.seconds,
    }
    if verdict.kind != "ok":
        record["stderr"] = verdict.stderr[-1500:]
        return record
    record.update(json.loads(verdict.stdout.strip().splitlines()[-1]))
    record["check"] = check_output(src, dst, variant, reference)
    dst.unlink()
    return record


def geometric_mean(values: list[float]) -> float:
    return math.exp(sum(math.log(v) for v in values) / len(values))


def spread(values: list[float]) -> dict:
    return {
        "median": statistics.median(values),
        "min": min(values),
        "max": max(values),
    }


def summarise(pairs: list[tuple[dict, dict]]) -> dict:
    valid = [
        (f, b)
        for f, b in pairs
        if f["kind"] == b["kind"] == "ok"
        and f["check"]["title_ok"]
        and b["check"]["title_ok"]
        and f["check"]["content_ok"]
        and b["check"]["content_ok"]
    ]
    if not valid:
        return {"valid_pairs": 0, "pairs": len(pairs)}
    speed = [b["wall_ns"] / f["wall_ns"] for f, b in valid]
    rss = [f["rss"] / b["rss"] for f, b in valid]
    return {
        "pairs": len(pairs),
        "valid_pairs": len(valid),
        "speedup": {
            "geomean": geometric_mean(speed),
            "min": min(speed),
            "max": max(speed),
        },
        "rss_ratio": {"geomean": geometric_mean(rss), "max": max(rss), "min": min(rss)},
        "wall_ns": {
            "fast": spread([f["wall_ns"] for f, _ in valid]),
            "baseline": spread([b["wall_ns"] for _, b in valid]),
        },
        "phases_ns": {
            phase: {
                "fast": statistics.median(f[phase] for f, _ in valid),
                "baseline": statistics.median(b[phase] for _, b in valid),
            }
            for phase in ("open_ns", "edit_ns", "save_ns")
        },
        "rss_bytes": {
            "fast": statistics.median(f["rss"] for f, _ in valid),
            "baseline": statistics.median(b["rss"] for _, b in valid),
        },
        "high_load_pairs": sum(f["high_load"] or b["high_load"] for f, b in valid),
        "per_pair_speedup": speed,
    }


def media_deck(scratch: Path) -> Path:
    path = scratch / "media.pptx"
    code = (
        "import sys; sys.path.insert(0, sys.argv[2]); "
        "from pathlib import Path; from bench.workloads import build_media_deck; "
        "build_media_deck(Path(sys.argv[1]))"
    )
    subprocess.run(
        [str(oracle_python()), "-I", "-c", code, str(path), str(REPO)],
        check=True,
        timeout=1800,
    )
    return path


def reference_members(src: Path, scratch: Path) -> dict[str, str]:
    """The members of an untimed python-pptx save of `src` with the title set."""
    dst = scratch / "reference.pptx"
    done = subprocess.run(
        [str(oracle_python()), "-I", str(Path(__file__).resolve()), "--child", "O"]
        + [str(src), str(dst), TITLE],
        capture_output=True,
        text=True,
        check=False,
        timeout=CHILD_TIMEOUT,
    )
    if done.returncode != 0:
        raise RuntimeError(f"the reference save failed: {done.stderr[-1500:]}")
    digests = member_digests(dst)
    dst.unlink()
    return digests


def receipt_failures(decks: dict) -> list[str]:
    """Why a receipt cannot stand: a fast output that is not the source with a new core part, or a
    baseline whose pairs are not all valid."""
    reasons = []
    for name, deck in decks.items():
        if deck["fast_failures"]:
            reasons.append(f"{name}: {deck['fast_failures']} fast output(s) are wrong")
        for baseline, block in deck["baselines"].items():
            summary = block["summary"]
            if summary["valid_pairs"] != summary["pairs"]:
                reasons.append(
                    f"{name} baseline {baseline}: {summary['valid_pairs']} of "
                    f"{summary['pairs']} pairs are valid"
                )
    return reasons


def plan(decks: list[str], pairs_deck: int, pairs_media: int) -> list[dict]:
    from bench import receipts

    rows = []
    for name in decks:
        n = pairs_media if name == "media" else pairs_deck
        for baseline in BASELINES:
            rows.append(
                {
                    "deck": name,
                    "baseline": baseline,
                    "pairs": n,
                    "orders": receipts.block_orders(n, f"fp8:{name}:{baseline}"),
                }
            )
    return rows


def collect_environment() -> tuple[dict, dict, str]:
    """What the candidate wheel and the oracle interpreter are, and the hash of this checkout."""
    import rusty_pptx

    from tests.oracle.harness import source_hash

    native = rusty_pptx._native
    candidate = {
        "source_hash": native.__source_hash__,
        "profile": native.__build_profile__,
        "opt_level": native.__build_opt_level__,
        "test_hooks": native.__test_hooks__,
        "entry_point": hasattr(native, "_fast_zip_rewrite"),
        "python": sys.version,
        "python_minor": list(sys.version_info[:2]),
    }
    found = json.loads(
        subprocess.run(
            [
                str(oracle_python()),
                "-I",
                "-c",
                ORACLE_PROBE,
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    return candidate, found, source_hash(REPO, timeout=30)


def environment_problems(
    candidate: dict, oracle: dict, expected_hash: str
) -> list[str]:
    problems = []
    if candidate["source_hash"] != expected_hash:
        problems.append(
            f"the wheel's source hash {candidate['source_hash'][:12]} is not this "
            f"checkout's {expected_hash[:12]}: rebuild and reinstall it"
        )
    if candidate["profile"] != "release" or candidate["opt_level"] != "3":
        problems.append(
            f"the wheel is not a release build "
            f"({candidate['profile']}, opt-level {candidate['opt_level']})"
        )
    if candidate["test_hooks"]:
        problems.append("the wheel was built with test hooks")
    if not candidate["entry_point"]:
        problems.append("the wheel has no _fast_zip_rewrite")
    if oracle["python_pptx"] != "1.0.2":
        problems.append(
            f"the oracle has python-pptx {oracle['python_pptx']}, not 1.0.2"
        )
    if candidate["python_minor"] != oracle["python_minor"]:
        problems.append(
            f"CPython {candidate['python_minor']} measures the candidate but "
            f"{oracle['python_minor']} the oracle"
        )
    return problems


def versions(candidate: dict, oracle: dict) -> dict:
    return {
        "python": candidate["python"],
        "oracle_python": oracle["python"],
        "python_pptx": oracle["python_pptx"],
        "rusty_pptx_source_hash": candidate["source_hash"],
        "build_profile": candidate["profile"],
        "build_opt_level": candidate["opt_level"],
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
    }


def run(args: argparse.Namespace) -> int:
    rows = plan(args.decks, args.pairs_deck, args.pairs_media)
    if args.dry_run:
        print(json.dumps({"dry_run": True, "plan": rows}, indent=2))
        return 0
    candidate, oracle, expected_hash = collect_environment()
    problems = environment_problems(candidate, oracle, expected_hash)
    if problems:
        for problem in problems:
            print(f"REFUSED: {problem}", file=sys.stderr)
        return 2
    scratch = (
        Path(args.scratch) if args.scratch else Path(os.environ.get("TMPDIR", "/tmp"))
    )
    scratch = scratch / f"fp8-bench-{os.getpid()}"
    scratch.mkdir(parents=True)
    receipt = {
        "title": TITLE,
        "versions": versions(candidate, oracle),
        "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "load_at_start": os.getloadavg(),
        "decks": {},
    }
    try:
        for name in args.decks:
            src = media_deck(scratch) if name == "media" else DECKS[name]
            reference = reference_members(src, scratch)
            deck = {
                "sha256": sha256(src),
                "inventory": inventory(src),
                "baselines": {},
            }
            for row in (r for r in rows if r["deck"] == name):
                pairs = []
                for index, order in enumerate(row["orders"]):
                    done = {}
                    for letter in order:
                        variant = "F" if letter == "A" else row["baseline"]
                        done[letter] = sample(variant, src, scratch, index, reference)
                    pairs.append((done["A"], done["B"]))
                deck["baselines"][row["baseline"]] = {
                    "orders": row["orders"],
                    "summary": summarise(pairs),
                    "samples": [{"fast": f, "baseline": b} for f, b in pairs],
                }
            fast_failures = [
                s["fast"]
                for b in deck["baselines"].values()
                for s in b["samples"]
                if s["fast"]["kind"] != "ok"
                or not s["fast"]["check"]["only_core_changed"]
                or not s["fast"]["check"]["source_order_kept"]
            ]
            deck["fast_failures"] = len(fast_failures)
            receipt["decks"][name] = deck
            if name == "media":
                src.unlink()
    finally:
        for left in scratch.glob("*"):
            left.unlink()
        scratch.rmdir()
    receipt["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    receipt["load_at_end"] = os.getloadavg()
    receipt["five_x_versus_c"] = {
        name: (
            deck["baselines"]["C"]["summary"].get("speedup", {}).get("min", 0.0) >= 5.0
            if "C" in deck["baselines"]
            else None
        )
        for name, deck in receipt["decks"].items()
    }
    text = json.dumps(receipt, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    reasons = receipt_failures(receipt["decks"])
    for reason in reasons:
        print(f"FAILED: {reason}", file=sys.stderr)
    return 1 if reasons else 0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "--child":
        print(json.dumps(child(*argv[1:5])))
        return 0
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--decks", nargs="+", default=["deck300", "media"], choices=sorted(DECKS)
    )
    ap.add_argument("--pairs-deck", type=int, default=10)
    ap.add_argument("--pairs-media", type=int, default=6)
    ap.add_argument("--out")
    ap.add_argument("--scratch")
    ap.add_argument("--dry-run", action="store_true")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
