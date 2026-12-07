"""Whole-deck XML parse: the native parser (fast path and exact T09 parser) on 1..N workers
against python-pptx's lxml parse of the same parts, plus fallback counts, retained-tree heap
and peak RSS. A secondary, reported measurement (ruling R34), not a release gate.

    uv run python -m bench.xml_parse --out bench/results/xml-parse-<date>.json
    RUSTY_PPTX_PRIVATE_CORPUS=<dir> uv run python -m bench.xml_parse ...   # adds owner decks

Owner decks are reported as owner-1..N only; their names and contents never leave the run.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import platform
import statistics
import subprocess
import sys
import time
import zipfile

from bench import fixtures

REPO = pathlib.Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "target" / "release" / "examples" / "xml_open"
XML_PART_TYPES = {
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
    "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow.main+xml",
    "application/vnd.openxmlformats-package.core-properties+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slide+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml",
    "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
}
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"


def sysctl(name: str) -> str:
    try:
        return subprocess.run(
            ["sysctl", "-n", name], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def machine() -> dict:
    return {
        "cpu": sysctl("machdep.cpu.brand_string") or platform.processor(),
        "performance_cores": int(sysctl("hw.perflevel0.physicalcpu") or 0),
        "efficiency_cores": int(sysctl("hw.perflevel1.physicalcpu") or 0),
        "logical_cpus": os.cpu_count(),
        "memory_bytes": int(sysctl("hw.memsize") or 0),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
    }


def registered_parts(path: pathlib.Path) -> list[bytes]:
    """The members python-pptx parses at open (see benches/support/deck.rs)."""
    from lxml import etree

    with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as z:
        names = z.namelist()
        types = etree.fromstring(z.read("[Content_Types].xml"))
        defaults = {
            e.get("Extension", "").lower(): e.get("ContentType")
            for e in types.iter(CT + "Default")
        }
        overrides = {
            e.get("PartName", "").lower(): e.get("ContentType")
            for e in types.iter(CT + "Override")
        }

        def wanted(n: str) -> bool:
            if n == "[Content_Types].xml" or n.endswith(".rels"):
                return True
            ct = overrides.get("/" + n.lower()) or defaults.get(
                n.rsplit(".", 1)[-1].lower()
            )
            return ct in XML_PART_TYPES

        return [z.read(n) for n in names if wanted(n)]


def read_times(path: pathlib.Path, repeat: int) -> dict:
    data = path.read_bytes()
    samples = []
    for _ in range(repeat):
        t = time.perf_counter()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for n in z.namelist():
                if n.endswith((".xml", ".rels")):
                    z.read(n)
        samples.append((time.perf_counter() - t) * 1e3)
    samples.sort()
    return {"min": samples[0], "median": statistics.median(samples)}


def lxml_times(parts: list[bytes], repeat: int) -> dict:
    from lxml import etree

    parser = etree.XMLParser(remove_blank_text=True, resolve_entities=False)
    for _ in range(3):
        trees = [etree.fromstring(p, parser) for p in parts]
    samples = []
    for _ in range(repeat):
        t = time.perf_counter()
        trees = [etree.fromstring(p, parser) for p in parts]
        samples.append((time.perf_counter() - t) * 1e3)
        del trees
    samples.sort()
    return {"min": samples[0], "median": statistics.median(samples), "samples": samples}


def child_rss(argv: list[str]) -> int:
    """Peak RSS in bytes of one child process."""
    proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL)
    _, status, usage = os.wait4(proc.pid, 0)
    if status != 0:
        raise SystemExit(f"{argv[:3]} exited with {status}")
    scale = 1 if sys.platform == "darwin" else 1024
    return usage.ru_maxrss * scale


PY_LXML = """
import sys, pathlib
sys.path.insert(0, {repo!r})
from bench.xml_parse import registered_parts
parts = registered_parts(pathlib.Path({deck!r}))
if {parse}:
    from lxml import etree
    parser = etree.XMLParser(remove_blank_text=True, resolve_entities=False)
    trees = [etree.fromstring(p, parser) for p in parts]
"""

PY_PPTX = """
import pptx
if {parse}:
    prs = pptx.Presentation({deck!r})
"""


def rss(deck: pathlib.Path, workers: int) -> dict:
    py = sys.executable
    native = [str(EXAMPLE), "--workers", str(workers), "--once", str(deck)]
    base = [str(EXAMPLE), "--workers", str(workers), "--no-parse", str(deck)]
    out = {
        "native_trees": child_rss(native) - child_rss(base),
        "lxml_trees": child_rss(
            [py, "-c", PY_LXML.format(repo=str(REPO), deck=str(deck), parse=True)]
        )
        - child_rss(
            [py, "-c", PY_LXML.format(repo=str(REPO), deck=str(deck), parse=False)]
        ),
        "python_pptx_open": child_rss(
            [py, "-c", PY_PPTX.format(deck=str(deck), parse=True)]
        )
        - child_rss([py, "-c", PY_PPTX.format(deck=str(deck), parse=False)]),
    }
    return out


def decks(private: bool) -> list[tuple[str, pathlib.Path]]:
    out = [(n, fixtures.ensure(n)) for n in ("deck300", "deck1000", "deck5000")]
    root = os.environ.get("RUSTY_PPTX_PRIVATE_CORPUS")
    if private and root:
        owned = sorted(
            p for p in pathlib.Path(root).iterdir() if p.suffix.lower() == ".pptx"
        )
        out += [(f"owner-{i + 1}", p) for i, p in enumerate(owned)]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", default="")
    ap.add_argument("--repeat", type=int, default=30)
    ap.add_argument("--no-private", action="store_true")
    ap.add_argument("--no-rss", action="store_true")
    ap.add_argument("--out", type=pathlib.Path)
    args = ap.parse_args(argv)
    subprocess.run(
        [
            "cargo",
            "build",
            "--release",
            "--locked",
            "-p",
            "rusty-pptx-core",
            "--example",
            "xml_open",
        ],
        cwd=REPO,
        check=True,
    )
    info = machine()
    pcores = info["performance_cores"] or os.cpu_count() or 1
    workers = args.workers or ",".join(
        str(w) for w in sorted({1, 2, 4, 8, pcores, os.cpu_count() or 1})
    )
    result = {"machine": info, "load_before": os.getloadavg(), "decks": []}
    for label, path in decks(not args.no_private):
        line = subprocess.run(
            [
                str(EXAMPLE),
                "--workers",
                workers,
                "--repeat",
                str(args.repeat),
                "--label",
                label,
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        row = json.loads(line)
        parts = registered_parts(path)
        assert len(parts) == row["parts"], (label, len(parts), row["parts"])
        row["lxml_ms"] = lxml_times(parts, args.repeat)
        row["zipfile_read_xml_ms"] = read_times(path, args.repeat)
        if not args.no_rss:
            row["rss_bytes"] = rss(path, 4)
        row["load_after"] = os.getloadavg()
        result["decks"].append(row)
        fast = {w: v["min"] for w, v in row["fast_ms"].items()}
        print(
            f"{label}: {row['parts']} parts, {row['xml_bytes'] / 1e6:.2f} MB, "
            f"{row['fallbacks']} fallbacks, heap {row['heap_bytes'] / 1e6:.2f} MB; "
            f"fast {fast} ms; exact 1w {row['exact_ms']['1']['min']:.2f} ms; "
            f"lxml {row['lxml_ms']['min']:.2f} ms; load {row['load_after'][0]:.1f}",
            flush=True,
        )
    result["load_after"] = os.getloadavg()
    if args.out:
        args.out.write_text(json.dumps(result, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
