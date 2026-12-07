"""FP12 diagnostic: select, split and merge slides with the FAST operations against a python-pptx
XML-copy baseline.

    uv run python -m bench.fast_slide_ops [--size full|smoke] [--workloads S10 P300 M10]
        [--pairs-select 6] [--pairs-split 4] [--pairs-merge 6] [--out receipt.json]
        [--scratch DIR] [--dry-run]

Workloads (`--size full`): S10 selects every thirtieth slide of deck300, P300 splits deck300 into
one deck per slide, M10 merges ten 30-slide decks from `bench.fixtures.build_deck`. Variant F is
`rusty_pptx.fast.select_slides`, `split` or `merge`. Variant O is python-pptx 1.0.2 in the oracle
environment, opening each source once: S10 and P300 drop the other slides' relationships and slide
ids and save; M10 opens the first deck and, for each later slide, adds a slide on the layout of the
same index, copies the shape elements, re-relates their pictures and copies the notes shapes. A run
is refused when an input holds a slide dependency O does not carry. Each sample is one fresh `-I`
child under `tests.child_watch`, F paired with O in the order `bench.receipts.block_orders` gives.
Both variants' outputs are checked outside the child against the layout, shapes, picture bytes and
notes read from the inputs; F's packages also pass the independent package check and repeat the
bytes of one untimed preflight run. A diagnostic, not evidence: the official numbers wait for the
T31 quiet window.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

REPO = Path(__file__).resolve().parent.parent
SPECS = {
    "full": {
        "S10": {"op": "select", "deck": "deck300", "indices": list(range(0, 300, 30))},
        "P300": {"op": "split", "deck": "deck300"},
        "M10": {"op": "merge", "decks": 10, "slides": 30, "seed": 101},
    },
    "smoke": {
        "S4": {"op": "select", "deck": "deck10", "indices": [0, 3, 6, 9]},
        "P10": {"op": "split", "deck": "deck10"},
        "M3": {"op": "merge", "decks": 3, "slides": 12, "seed": 101},
    },
}
DEFAULT_PAIRS = {"select": 6, "split": 4, "merge": 6}
CHILD_TIMEOUT = 1800
HIGH_LOAD = 2.0
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
RT = R[1:-1] + "/"
SHAPES = {P + n for n in ("sp", "grpSp", "graphicFrame", "pic", "cxnSp", "contentPart")}
CARRIED = {RT + "slideLayout", RT + "image", RT + "notesSlide"}
CARRIED_BY_NOTES = {RT + "slide", RT + "notesMaster"}


def fixture_path(name: str) -> Path:
    return REPO / "bench" / "fixtures" / f"{name}.pptx"


def keep_slides(prs, keep: set[int]) -> None:
    """python-pptx's usual way to drop slides: the relationship, then the slide id."""
    ids = prs.slides._sldIdLst
    for at, entry in reversed(list(enumerate(list(ids)))):
        if at not in keep:
            prs.part.drop_rel(entry.rId)
            ids.remove(entry)


def copy_shapes(source, target, rids: dict) -> None:
    for element in list(target):
        if element.tag in SHAPES:
            target.remove(element)
    for element in source:
        if element.tag not in SHAPES:
            continue
        clone = copy.deepcopy(element)
        for node in clone.iter():
            for key in (R + "embed", R + "link"):
                if node.get(key) in rids:
                    node.set(key, rids[node.get(key)])
        target.append(clone)


def baseline_split(src: str, out: str, pptx) -> None:
    """One open of the source; each slide in turn is the only one related and listed."""
    os.mkdir(out)
    prs = pptx.Presentation(src)
    ids = prs.slides._sldIdLst
    entries = list(ids)
    rels = prs.part.rels._rels
    held = {entry.rId: rels.pop(entry.rId) for entry in entries}
    for entry in entries:
        ids.remove(entry)
    for at, entry in enumerate(entries):
        rels[entry.rId] = held[entry.rId]
        ids.append(entry)
        prs.save(os.path.join(out, f"slide-{at + 1:04d}.pptx"))
        ids.remove(entry)
        del rels[entry.rId]


def copy_merge(paths: list[str], dst: str, pptx) -> None:
    dest = pptx.Presentation(paths[0])
    for path in paths[1:]:
        source = pptx.Presentation(path)
        for slide in source.slides:
            layout = dest.slide_layouts[source.slide_layouts.index(slide.slide_layout)]
            made = dest.slides.add_slide(layout)
            rids = {}
            for rel in slide.part.rels.values():
                if rel.reltype == RT + "image":
                    _, rid = made.part.get_or_add_image_part(
                        io.BytesIO(rel.target_part.blob)
                    )
                    rids[rel.rId] = rid
            copy_shapes(slide.shapes._spTree, made.shapes._spTree, rids)
            if slide.has_notes_slide:
                copy_shapes(
                    slide.notes_slide.shapes._spTree,
                    made.notes_slide.shapes._spTree,
                    {},
                )
    dest.save(dst)


def child(variant: str, out: str, spec_json: str) -> dict:
    sys.path.insert(0, str(REPO))
    from bench.run import peak_rss_bytes

    spec = json.loads(spec_json)
    clock = time.perf_counter_ns
    if variant == "F":
        from rusty_pptx import fast
    else:
        import pptx
    inputs = spec["inputs"]
    started = clock()
    if variant == "F":
        if spec["op"] == "select":
            fast.select_slides(inputs[0], out, spec["indices"])
        elif spec["op"] == "split":
            fast.split(inputs[0], out)
        else:
            fast.merge(inputs, out)
    elif spec["op"] == "select":
        prs = pptx.Presentation(inputs[0])
        keep_slides(prs, set(spec["indices"]))
        prs.save(out)
    elif spec["op"] == "split":
        baseline_split(inputs[0], out, pptx)
    else:
        copy_merge(inputs, out, pptx)
    return {"wall_ns": clock() - started, "rss": peak_rss_bytes()}


def shapes_of(package, part: str) -> list[str]:
    """The shapes of a slide or notes part in canonical form, each relationship reference
    replaced by the hash of the bytes it names."""
    targets = {rid: t for rid, _, t, external in package.rels(part) if not external}
    out = []
    for shape in package.xml(part).find(P + "cSld").find(P + "spTree"):
        if shape.tag not in SHAPES:
            continue
        for node in shape.iter():
            for key, value in list(node.attrib.items()):
                if key.startswith(R) and value in targets:
                    blob = package.members[targets[value][1:]]
                    node.set(key, hashlib.sha256(blob).hexdigest())
        text = ET.tostring(shape, encoding="unicode")
        out.append(ET.canonicalize(text, rewrite_prefixes=True))
    return out


def slide_records(package) -> list[dict]:
    """What each slide holds, in slide order, read from the ZIP alone."""
    out = []
    for slide in package.slides():
        (layout,) = package.related(slide, RT + "slideLayout")
        notes = package.related(slide, RT + "notesSlide")
        out.append(
            {
                "layout": package.xml(layout).find(P + "cSld").get("name"),
                "shapes": shapes_of(package, slide),
                "notes": shapes_of(package, notes[0]) if notes else None,
                "images": sorted(
                    hashlib.sha256(package.members[t[1:]]).hexdigest()
                    for t in set(package.related(slide, RT + "image"))
                ),
            }
        )
    return out


def records(path: Path) -> list[dict]:
    from tests.fast import slide_support as ss

    return slide_records(ss.Pkg(path))


def expected_outputs(spec: dict, inputs: list[Path]) -> list[list[dict]]:
    if spec["op"] == "select":
        source = records(inputs[0])
        return [[source[i] for i in spec["indices"]]]
    if spec["op"] == "split":
        return [[record] for record in records(inputs[0])]
    return [[record for path in inputs for record in records(path)]]


def uncarried(path: Path) -> set[str]:
    """The relationship types of the slides and notes of `path` that variant O would lose."""
    from tests.fast import slide_support as ss

    package = ss.Pkg(path)
    found = set()
    for slide in package.slides():
        found |= {rel[1] for rel in package.rels(slide)} - CARRIED
        for notes in package.related(slide, RT + "notesSlide"):
            found |= {rel[1] for rel in package.rels(notes)} - CARRIED_BY_NOTES
    return found


def output_files(spec: dict, out: Path) -> list[Path]:
    return sorted(out.glob("slide-*.pptx")) if spec["op"] == "split" else [out]


def output_hashes(spec: dict, out: Path) -> list[str]:
    return [hashlib.sha256(f.read_bytes()).hexdigest() for f in output_files(spec, out)]


def check_output(
    spec: dict, expected: list[list[dict]], out: Path, variant: str
) -> dict:
    """Run outside the child: every output holds the slides taken from the inputs and no other
    slide or notes part, and for F every package is whole."""
    from tests.fast import slide_support as ss

    files = output_files(spec, out)
    named = spec["op"] != "split" or [f.name for f in files] == [
        f"slide-{at + 1:04d}.pptx" for at in range(len(expected))
    ]
    found, only_these, whole = [], True, True
    for one in files:
        try:
            package = ss.Pkg(one)
            slides = slide_records(package)
            kinds = [package.ctype(part) or "" for part in package.parts()]
        except (
            KeyError,
            ValueError,
            AttributeError,
            ET.ParseError,
            zipfile.BadZipFile,
        ):
            found.append(None)
            only_these = whole = False
            continue
        found.append(slides)
        only_these &= sum(k.endswith(".slide+xml") for k in kinds) == len(slides)
        only_these &= sum(k.endswith(".notesSlide+xml") for k in kinds) == sum(
            slide["notes"] is not None for slide in slides
        )
        if variant == "F":
            try:
                ss.check_package(package)
            except AssertionError:
                whole = False
    held = [slide for one in found if one is not None for slide in one]
    return {
        "content_ok": bool(named and only_these and found == expected),
        "package_ok": whole,
        "outputs": len(files),
        "slides": len(held),
        "notes": sum(slide["notes"] is not None for slide in held),
        "images": sum(len(slide["images"]) for slide in held),
        "output_bytes": sum(f.stat().st_size for f in files),
        "variant": variant,
    }


def python_for(variant: str) -> str:
    from bench.fast_zip_write import oracle_python

    return str(oracle_python()) if variant == "O" else sys.executable


def produce(variant: str, spec: dict, out: Path):
    from tests import child_watch

    return child_watch.run(
        [python_for(variant), "-I", str(Path(__file__).resolve()), "--child", variant]
        + [str(out), json.dumps(spec)],
        CHILD_TIMEOUT,
    )


def discard(out: Path) -> None:
    if out.is_dir():
        shutil.rmtree(out)
    elif out.exists():
        out.unlink()


def out_path(spec: dict, folder: Path, label: str) -> Path:
    return folder / (label if spec["op"] == "split" else f"{label}.pptx")


def preflight(spec: dict, folder: Path) -> Path:
    """One untimed F run; its outputs are what every F sample must repeat."""
    out = out_path(spec, folder, "preflight")
    verdict = produce("F", spec, out)
    if verdict.kind != "ok":
        raise RuntimeError(f"preflight {verdict.kind}: {verdict.stderr[-1500:]}")
    return out


def sample(
    variant: str,
    spec: dict,
    expected: list[list[dict]],
    first: list[str],
    scratch: Path,
    index: int,
) -> dict:
    out = out_path(spec, scratch, f"out-{variant}-{index}")
    load = os.getloadavg()[0]
    verdict = produce(variant, spec, out)
    record = {
        "variant": variant,
        "load_before": load,
        "high_load": load >= HIGH_LOAD,
        "kind": verdict.kind,
        "seconds": verdict.seconds,
    }
    if verdict.kind != "ok":
        record["stderr"] = verdict.stderr[-1500:]
    else:
        record.update(json.loads(verdict.stdout.strip().splitlines()[-1]))
        record["check"] = check_output(spec, expected, out, variant)
        if variant == "F":
            record["check"]["as_preflight"] = output_hashes(spec, out) == first
    discard(out)
    return record


def valid(sample_: dict) -> bool:
    return (
        sample_["kind"] == "ok"
        and sample_["check"]["content_ok"]
        and (
            sample_["variant"] != "F"
            or (sample_["check"]["package_ok"] and sample_["check"]["as_preflight"])
        )
    )


def summarise(pairs: list[tuple[dict, dict]]) -> dict:
    import statistics

    from bench.fast_zip_write import geometric_mean, spread

    good = [(f, b) for f, b in pairs if valid(f) and valid(b)]
    if not good:
        return {"valid_pairs": 0, "pairs": len(pairs)}
    speed = [b["wall_ns"] / f["wall_ns"] for f, b in good]
    rss = [f["rss"] / b["rss"] for f, b in good]
    return {
        "pairs": len(pairs),
        "valid_pairs": len(good),
        "speedup": {
            "geomean": geometric_mean(speed),
            "min": min(speed),
            "max": max(speed),
        },
        "rss_ratio": {"geomean": geometric_mean(rss), "max": max(rss), "min": min(rss)},
        "wall_ns": {
            "fast": spread([f["wall_ns"] for f, _ in good]),
            "baseline": spread([b["wall_ns"] for _, b in good]),
        },
        "rss_bytes": {
            "fast": statistics.median(f["rss"] for f, _ in good),
            "baseline": statistics.median(b["rss"] for _, b in good),
        },
        "high_load_pairs": sum(f["high_load"] or b["high_load"] for f, b in good),
        "per_pair_speedup": speed,
    }


def plan(size: str, workloads: list[str], pairs: dict[str, int]) -> list[dict]:
    from bench import receipts

    rows = []
    for name in workloads:
        spec = SPECS[size][name]
        n = pairs[spec["op"]]
        rows.append(
            {
                "workload": name,
                "op": spec["op"],
                "pairs": n,
                "orders": receipts.block_orders(n, f"fp12:{size}:{name}"),
            }
        )
    return rows


def build_merge_inputs(spec: dict, scratch: Path) -> list[Path]:
    from bench.fast_zip_write import oracle_python

    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; "
        "from bench.fixtures import build_deck; "
        "[Path(sys.argv[2], f'part{i:02d}.pptx').write_bytes("
        "build_deck(int(sys.argv[3]), int(sys.argv[4]) + i)) for i in range(int(sys.argv[5]))]"
    )
    subprocess.run(
        [
            str(oracle_python()),
            "-I",
            "-c",
            code,
            str(REPO),
            str(scratch),
            str(spec["slides"]),
            str(spec["seed"]),
            str(spec["decks"]),
        ],
        check=True,
        timeout=1800,
    )
    return sorted(scratch.glob("part*.pptx"))


def workload_inputs(spec: dict, scratch: Path) -> list[Path]:
    if spec["op"] == "merge":
        folder = scratch / "inputs"
        folder.mkdir()
        return build_merge_inputs(spec, folder)
    return [fixture_path(spec["deck"])]


def collect_environment() -> tuple[dict, dict, str]:
    from bench import fast_zip_write as zip_write

    candidate, oracle, expected_hash = zip_write.collect_environment()
    from rusty_pptx import _native

    candidate["entry_point"] = all(
        hasattr(_native, name)
        for name in ("_fast_select_slides", "_fast_split", "_fast_merge")
    )
    return candidate, oracle, expected_hash


def environment_problems(
    candidate: dict, oracle: dict, expected_hash: str
) -> list[str]:
    from bench import fast_zip_write as zip_write

    shared = [
        p
        for p in zip_write.environment_problems(
            {**candidate, "entry_point": True}, oracle, expected_hash
        )
    ]
    if not candidate["entry_point"]:
        shared.append("the wheel lacks _fast_select_slides, _fast_split or _fast_merge")
    return shared


def receipt_failures(workloads: dict) -> list[str]:
    if not workloads:
        return ["no workload was measured"]
    reasons = []
    for name, block in workloads.items():
        planned, summary = block["planned_pairs"], block["summary"]
        if planned < 1 or not (summary["pairs"] == summary["valid_pairs"] == planned):
            reasons.append(
                f"{name}: {planned} pairs planned, {summary['pairs']} attempted, "
                f"{summary['valid_pairs']} valid"
            )
    return reasons


def run(args: argparse.Namespace) -> int:
    pairs = {
        "select": args.pairs_select,
        "split": args.pairs_split,
        "merge": args.pairs_merge,
    }
    names = args.workloads or list(SPECS[args.size])
    rows = plan(args.size, names, pairs)
    if args.dry_run:
        print(json.dumps({"dry_run": True, "size": args.size, "plan": rows}, indent=2))
        return 0
    from bench import fast_zip_write as zip_write

    candidate, oracle, expected_hash = collect_environment()
    problems = environment_problems(candidate, oracle, expected_hash)
    if problems:
        for problem in problems:
            print(f"REFUSED: {problem}", file=sys.stderr)
        return 2
    scratch = (
        Path(args.scratch) if args.scratch else Path(os.environ.get("TMPDIR", "/tmp"))
    )
    scratch = scratch / f"fp12-bench-{os.getpid()}"
    scratch.mkdir(parents=True)
    receipt = {
        "size": args.size,
        "versions": zip_write.versions(candidate, oracle),
        "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "load_at_start": os.getloadavg(),
        "workloads": {},
    }
    try:
        for row in rows:
            name = row["workload"]
            spec = dict(SPECS[args.size][name])
            folder = scratch / name
            folder.mkdir()
            inputs = workload_inputs(spec, folder)
            lost = set().union(*(uncarried(p) for p in inputs))
            if lost:
                print(
                    f"REFUSED: {name}: O does not carry {sorted(lost)}", file=sys.stderr
                )
                return 2
            expected = expected_outputs(spec, inputs)
            spec["inputs"] = [str(p) for p in inputs]
            reference = preflight(spec, folder)
            checked = check_output(spec, expected, reference, "F")
            if not (checked["content_ok"] and checked["package_ok"]):
                print(
                    f"REFUSED: {name}: the preflight output is wrong", file=sys.stderr
                )
                return 2
            first = output_hashes(spec, reference)
            discard(reference)
            held = [slide for output in expected for slide in output]
            done = []
            for index, order in enumerate(row["orders"]):
                taken = {}
                for letter in order:
                    variant = "F" if letter == "A" else "O"
                    taken[letter] = sample(
                        variant, spec, expected, first, folder, index
                    )
                done.append((taken["A"], taken["B"]))
            receipt["workloads"][name] = {
                "op": spec["op"],
                "inputs": [
                    {"name": p.name, "sha256": zip_write.sha256(p)} for p in inputs
                ],
                "expected_slides": len(held),
                "expected_notes": sum(s["notes"] is not None for s in held),
                "expected_images": sum(len(s["images"]) for s in held),
                "preflight_sha256": first,
                "planned_pairs": row["pairs"],
                "orders": row["orders"],
                "summary": summarise(done),
                "samples": [{"fast": f, "baseline": b} for f, b in done],
            }
            shutil.rmtree(folder)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    receipt["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    receipt["load_at_end"] = os.getloadavg()
    text = json.dumps(receipt, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    reasons = receipt_failures(receipt["workloads"])
    for reason in reasons:
        print(f"FAILED: {reason}", file=sys.stderr)
    return 1 if reasons else 0


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "--child":
        print(json.dumps(child(*argv[1:4])))
        return 0
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--size", choices=sorted(SPECS), default="full")
    ap.add_argument("--workloads", nargs="+")
    for op, default in DEFAULT_PAIRS.items():
        ap.add_argument(f"--pairs-{op}", type=positive, default=default)
    ap.add_argument("--out")
    ap.add_argument("--scratch")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    unknown = [w for w in args.workloads or [] if w not in SPECS[args.size]]
    if unknown:
        ap.error(f"unknown workload(s) for --size {args.size}: {unknown}")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
