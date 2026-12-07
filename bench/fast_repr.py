"""FAST representation measurement: native eager (E), native lazy per slide (L), msgspec and
pydantic mirrors of the JSON writer's output (J-msgspec, J-pydantic) against python-pptx (O).

    uv run python -m bench.fast_repr --dry-run
    uv run python -m bench.fast_repr --decks deck300 --pairs 10 --out out.json
    uv run python -m bench.fast_repr --summarise out.json

Diagnostic, not evidence: official numbers wait for a quiet window. Every sample is one fresh
`-I` process under the 2 GB ceiling of `tests/child_watch.py`; a killed sample is a result.
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
import timeit
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIXTURES = REPO / "bench" / "fixtures"
DECKS = {
    "deck10": FIXTURES / "deck10.pptx",
    "deck300": FIXTURES / "deck300.pptx",
    "charts": REPO / "tests" / "fast" / "fixtures" / "charts.pptx",
    "deck1000": FIXTURES / "deck1000.pptx",
    "deck5000": FIXTURES / "deck5000.pptx",
}
PAIRS = {"deck10": 1, "deck300": 10, "charts": 10, "deck1000": 6, "deck5000": 4}
CANDIDATES = ("E", "L", "J-msgspec", "J-pydantic")
WORKLOADS = {
    "P": CANDIDATES,
    "PT-hold": (*CANDIDATES, "O"),
    "PT-stream": ("E", "L", "O"),
    "P1": ("E", "L", "O"),
    "RET": ("E", "L"),
    "GC": CANDIDATES,
    "ATTR": ("E", "J-msgspec", "J-pydantic"),
    "PHASE": ("E",),
}
ATTR_DECKS = ("deck10", "deck300", "charts")
LOAD_MARK = 4.0
SAMPLE_TIMEOUT = 1800
ATTR_LOOPS = 1_000_000
TRIGGERS = {"materialise share of parse wall": 0.5, "gc share of PT-hold": 0.2}

sys.path.insert(0, str(REPO))


# ---------------------------------------------------------------- the child: one sample


def _rss() -> int:
    from bench.run import peak_rss_bytes

    return peak_rss_bytes() or 0


def _footprint() -> int:
    from tests.oracle import memory_cap

    return memory_cap.footprint(os.getpid())


def _peak_footprint() -> int:
    from tests.oracle import memory_cap

    return memory_cap.peak_footprint(os.getpid())


def _objects() -> int:
    gc.collect()
    return len(gc.get_objects())


def _ns() -> int:
    return time.perf_counter_ns()


def _warm() -> None:
    """Import and run every helper a baseline is taken around, so none of their objects or
    pages are counted as the measured representation."""
    _footprint()
    _peak_footprint()
    _rss()
    _tree({})
    # one collection untracks one level of a nested tuple
    count = _objects()
    while (again := _objects()) != count:
        count = again


def _nodes(tree) -> int:
    """Dicts in a tree: a walk that reaches no field counts nothing."""
    found, stack = 0, [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            found += 1
            stack.extend(node.values())
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
    return found


def _mirror_classes(variant: str) -> dict:
    from bench import fast_models

    return (
        fast_models.msgspec_models()
        if variant == "J-msgspec"
        else fast_models.pydantic_models()
    )


class Native:
    """E, L and the J variants behind one interface: how a result is produced, what a slide of
    it is, and what the deck-level fields are."""

    def __init__(self, variant: str, path: str):
        from rusty_pptx import _native, fast

        self.variant, self.path = variant, path
        self._native, self._fast = _native, fast
        self.mirror = (
            _mirror_classes(variant)["Deck"] if variant.startswith("J") else None
        )
        self.timings: dict[str, int] = {}

    def produce(self):
        if self.variant == "E":
            return self._fast.parse(self.path)
        if self.variant == "L":
            return self._native._fast_open(self.path)
        start = _ns()
        blob = self._native._fast_parse_json(self.path)
        emitted = _ns()
        if self.variant == "J-msgspec":
            import msgspec

            deck = msgspec.json.decode(blob, type=self.mirror)
        else:
            deck = self.mirror.model_validate_json(blob)
        self.timings = {"emit_ns": emitted - start, "decode_ns": _ns() - emitted}
        return deck

    def count(self, result) -> int:
        return len(result) if self.variant == "L" else len(result.slides)

    def slide(self, result, index: int):
        return result.slide(index) if self.variant == "L" else result.slides[index]

    def header(self, result):
        return result.header() if self.variant == "L" else result


def _tree(obj):
    from tests.fast.tree import to_tree

    return to_tree(obj)


def _header_tree(deck) -> dict:
    from tests.fast.fields import FIELDS

    return {f: _tree(getattr(deck, f)) for f in FIELDS["Deck"] if f != "slides"}


def _hold_walk(n: Native, result, slides=None):
    """What PT-hold keeps alive, and the dict nodes it walked. `slides` are the slide objects
    L has already built."""
    if n.variant == "L":
        slides = slides or [result.slide(i) for i in range(len(result))]
        trees = [_tree(s) for s in slides]
        header = _header_tree(result.header())
        return (slides, trees, header), _nodes(header) + sum(map(_nodes, trees))
    tree = _tree(result)
    return tree, _nodes(tree)


def _stream_walk(n: Native, result) -> tuple[int, int]:
    """Slides walked and dict nodes."""
    nodes = _nodes(_header_tree(n.header(result)))
    count = n.count(result)
    for i in range(count):
        nodes += _nodes(_tree(n.slide(result, i)))
    return count, nodes


def _oracle_header(prs):
    """Parts, package relationships and core properties, read before `prs.slides` renames any
    slide part."""
    import oracle_tree

    parts, relationships = oracle_tree.package_tree(prs)
    return parts, relationships, oracle_tree.core_tree(prs)


def _oracle_slide_names(prs, indexes) -> dict:
    lst = prs.part._element.sldIdLst
    if lst is None:
        return {}
    return {
        i: str(prs.part.related_part(lst[i].rId).partname)
        for i in indexes
        if i < len(lst)
    }


def child_oracle(workload: str, path: str) -> dict:
    """The oracle's whole sample, open included, doing the work the candidate's sample does:
    P1 reads one slide and no header; PT-stream drops the header's tree before the first slide
    as the candidates do; PT-hold keeps both."""
    sys.path.insert(0, str(REPO / "tests" / "fast"))
    import oracle_tree
    from pptx import Presentation

    gc.collect()
    start = _ns()
    prs = Presentation(path)
    keep = []
    nodes = 0
    if workload == "P1":
        lst = prs.part._element.sldIdLst
        middle = 0 if lst is None else len(lst) // 2
        names = _oracle_slide_names(prs, [middle])
        walker = oracle_tree.Walker(prs, names)
        slides = prs.slides
        nodes = _nodes(walker.slide_tree(middle, slides[middle]))
    else:
        header = _oracle_header(prs)
        nodes = 1 + _nodes(header)
        lst = prs.part._element.sldIdLst
        names = _oracle_slide_names(prs, range(0 if lst is None else len(lst)))
        walker = oracle_tree.Walker(prs, names)
        if workload == "PT-hold":
            keep.append(header)
            trees = [walker.slide_tree(i, s) for i, s in enumerate(prs.slides)]
            keep.append(trees)
            nodes += sum(map(_nodes, trees))
        else:
            del header
            for i, s in enumerate(prs.slides):
                nodes += _nodes(walker.slide_tree(i, s))
    wall = _ns() - start
    del keep, oracle_tree
    return {"wall_ns": wall, "nodes": nodes}


def child_native(variant: str, workload: str, path: str) -> dict:
    n = Native(variant, path)
    gc.collect()
    out: dict = {}
    start = _ns()
    if workload == "P":
        keep = n.produce()
        out["wall_ns"] = _ns() - start
        out.update(n.timings)
    elif workload == "PT-hold":
        keep = n.produce()
        out["produce_ns"] = _ns() - start
        held, out["nodes"] = _hold_walk(n, keep)
        out["wall_ns"] = _ns() - start
        out.update(n.timings)
        del held
    elif workload == "PT-stream":
        keep = n.produce()
        out["slides"], out["nodes"] = _stream_walk(n, keep)
        out["wall_ns"] = _ns() - start
    elif workload == "P1":
        keep = n.produce()
        count = n.count(keep)
        out["nodes"] = _nodes(_tree(n.slide(keep, count // 2)))
        out["wall_ns"] = _ns() - start
    elif workload == "RET":
        out.update(_retained(n))
        return out
    elif workload == "GC":
        out.update(_gc_cost(n))
        return out
    elif workload == "ATTR":
        return _attr(n)
    elif workload == "PHASE":
        return _phase(path)
    else:
        raise SystemExit(f"no workload {workload}")
    del keep
    return out


def _first_shape(n: Native, result):
    for i in range(n.count(result)):
        shapes = n.slide(result, i).shapes
        if shapes:
            return shapes[0]
    return None


def _retained(n: Native) -> dict:
    _warm()
    objects0, fp0 = _objects(), _footprint()
    start = _ns()
    result = n.produce()
    wall = _ns() - start
    alive = _footprint()
    kept = _first_shape(n, result)
    del result
    start = _ns()
    gc.collect()
    collect_ns = _ns() - start
    out = {
        "wall_ns": wall,
        "collect_ns": collect_ns,
        "footprint_start": fp0,
        "footprint_alive": alive,
        "footprint_after": _footprint(),
        "objects_start": objects0,
        "objects_after": _objects() if kept is not None else -1,
    }
    del kept
    return out


def _gc_cost(n: Native) -> dict:
    """The representation is what a reader of the result holds: the deck, or for L the handle
    and the slide objects built from it. Its objects and footprint are read at the same point,
    and the drop is measured on it alone."""
    _warm()
    objects0, fp0 = _objects(), _footprint()
    start = _ns()
    result = n.produce()
    slides = [result.slide(i) for i in range(len(result))] if n.variant == "L" else None
    built = _ns()
    objects_rep = _objects() - objects0
    fp_rep = _footprint()
    held, nodes = _hold_walk(n, result, slides)
    start_gc = _ns()
    gc.collect()
    gc_ns = _ns() - start_gc
    fp_all = _footprint()
    del held
    gc.collect()
    fp_mid = _footprint()
    del slides, result
    gc.collect()
    return {
        "produce_ns": built - start,
        "gc_ns": gc_ns,
        "nodes": nodes,
        "objects_rep": objects_rep,
        "footprint_start": fp0,
        "footprint_rep": fp_rep,
        "footprint_all": fp_all,
        "footprint_mid": fp_mid,
        "footprint_after": _footprint(),
    }


def _attr(n: Native) -> dict:
    result = n.produce()
    run = shape = paragraph = None
    for i in range(n.count(result)):
        for candidate in n.slide(result, i).shapes:
            frame = candidate.text_frame
            if frame and frame.paragraphs and frame.paragraphs[0].runs:
                shape, paragraph = candidate, frame.paragraphs[0]
                run = paragraph.runs[0]
                break
        if run is not None:
            break
    if run is None:
        return {"error": "no run in this deck"}
    reads = {
        "run.text": "run.text",
        "shape.left": "shape.left",
        "shape.path": "shape.path",
        "paragraph.runs": "paragraph.runs",
    }
    scope = {"run": run, "shape": shape, "paragraph": paragraph}
    floor = min(timeit.Timer("pass").repeat(5, ATTR_LOOPS)) / ATTR_LOOPS * 1e9
    return {
        "ns_per_read": {
            name: min(timeit.Timer(code, globals=scope).repeat(5, ATTR_LOOPS))
            / ATTR_LOOPS
            * 1e9
            - floor
            for name, code in reads.items()
        },
        "loop_floor_ns": floor,
    }


def _phase(path: str) -> dict:
    from rusty_pptx import _native

    gc.collect()
    before = len(gc.get_objects())
    start = _ns()
    deck, (open_ns, extract_ns, materialise_ns) = _native._fast_parse_timed(path)
    wall = _ns() - start
    after = len(gc.get_objects())
    start = _ns()
    gc.collect()
    keep = deck
    return {
        "wall_ns": wall,
        "open_ns": open_ns,
        "extract_ns": extract_ns,
        "materialise_ns": materialise_ns,
        "gc_ns": _ns() - start,
        "objects": after - before,
        "slides": len(keep.slides),
    }


def child(variant: str, workload: str, path: str) -> dict:
    if variant == "O":
        result = child_oracle(workload, path)
    else:
        result = child_native(variant, workload, path)
    result["rss"] = _rss()
    result["footprint_peak"] = _peak_footprint()
    result["python"] = platform.python_version()
    return result


# ---------------------------------------------------------------- the parent: the plan


def plan(decks: list[str], variants: set[str], pairs: int | None, workloads: list[str]):
    """Every sample as (deck, workload, pair, variant), in the order they run: within a pair the
    variants alternate A B B A."""
    out = []
    for deck in decks:
        count = pairs or PAIRS[deck]
        for workload in workloads:
            if workload == "ATTR" and deck not in ATTR_DECKS:
                continue
            names = [v for v in WORKLOADS[workload] if v in variants]
            for pair in range(count):
                ordered = names if pair % 2 == 0 else names[::-1]
                out.extend((deck, workload, pair, v) for v in ordered)
    return out


def sample(python: str, oracle_python: str, spec: tuple) -> dict:
    from tests import child_watch

    deck, workload, pair, variant = spec
    interpreter = oracle_python if variant == "O" else python
    load = os.getloadavg()[0]
    argv = [
        interpreter,
        "-I",
        str(Path(__file__).resolve()),
        "--child",
        variant,
        workload,
        str(DECKS[deck]),
    ]
    verdict = child_watch.run(argv, SAMPLE_TIMEOUT)
    record = {
        "deck": deck,
        "workload": workload,
        "pair": pair,
        "variant": variant,
        "load_1m": load,
        "loaded": load > LOAD_MARK,
        "status": verdict.kind,
        "seconds": verdict.seconds,
    }
    if verdict.kind == "ok":
        record["result"] = json.loads(verdict.stdout.strip().splitlines()[-1])
    else:
        record["why"] = verdict.why or verdict.stderr[-500:]
    return record


def environment(python: str, oracle_python: str, specs: list[tuple]) -> dict:
    def version(interpreter):
        return subprocess.run(
            [
                interpreter,
                "-I",
                "-c",
                "import platform;print(platform.python_version())",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    return {
        "candidate_python": version(python),
        "oracle_python": version(oracle_python),
        "machine": platform.machine(),
        "system": platform.platform(),
        "cpus": os.cpu_count(),
        "load_1m_start": os.getloadavg()[0],
        "triggers": TRIGGERS,
        "load_mark": LOAD_MARK,
        "planned": planned_counts(specs),
    }


# ---------------------------------------------------------------- the numbers


def _geomean(values: list[float]) -> float:
    return math.exp(statistics.fmean(math.log(v) for v in values))


def _by(samples: list[dict]) -> dict:
    table: dict = {}
    for s in samples:
        table.setdefault((s["deck"], s["workload"], s["variant"]), {})[s["pair"]] = s
    return table


def _ratios(table, deck, workload, top, bottom, field, source="result"):
    """`top[field] / bottom[field]` over the pairs where both samples finished."""
    a = table.get((deck, workload, top), {})
    b = table.get((deck, workload, bottom), {})
    out = []
    for pair in sorted(a.keys() & b.keys()):
        if a[pair]["status"] == b[pair]["status"] == "ok":
            x, y = a[pair][source].get(field), b[pair][source].get(field)
            if x and y:
                out.append(x / y)
    return out


def _stat(values: list[float], worst: str) -> dict | None:
    if not values:
        return None
    return {
        "geomean": _geomean(values),
        "min": min(values),
        "max": max(values),
        "worst": min(values) if worst == "min" else max(values),
        "n": len(values),
    }


def _median(table, deck, workload, variant, field):
    values = [
        s["result"][field]
        for s in table.get((deck, workload, variant), {}).values()
        if s["status"] == "ok" and field in s["result"]
    ]
    return statistics.median(values) if values else None


def _attr_medians(table, deck, variant) -> dict | None:
    reads = [
        s["result"]["ns_per_read"]
        for s in table.get((deck, "ATTR", variant), {}).values()
        if s["status"] == "ok" and "ns_per_read" in s["result"]
    ]
    if not reads:
        return None
    return {k: statistics.median(r[k] for r in reads) for k in reads[0]}


def pool(files: list[str]) -> dict:
    """The result files as one report: each file's pairs count after the pairs of the files
    before it, so a repeat run adds pairs to the same samples. Files of different interpreters
    do not pool."""
    reports = [json.loads(Path(f).read_text()) for f in files]
    first = reports[0]["environment"]
    for f, report in zip(files, reports):
        env = report["environment"]
        for key in ("candidate_python", "oracle_python"):
            if env.get(key) != first.get(key):
                raise ValueError(
                    f"{f}: {key} {env.get(key)} differs from {first.get(key)}; "
                    "files of different interpreters do not pool"
                )
    planned: dict = {}
    for report in reports:
        for key, count in report["environment"].get("planned", {}).items():
            planned[key] = planned.get(key, 0) + count
    merged = {"environment": dict(first), "samples": []}
    if planned:
        merged["environment"]["planned"] = planned
    for number, report in enumerate(reports):
        for s in report["samples"]:
            merged["samples"].append({**s, "pair": s["pair"] + 1000 * number})
    return merged


LAZY_WORKLOADS = ("PT-hold", "PT-stream", "P1")
LAZY_VARIANTS = ("E", "L", "O")


def planned_counts(specs: list[tuple]) -> dict:
    """How many samples each (deck, workload, variant) of the plan holds."""
    counts: dict = {}
    for deck, workload, _pair, variant in specs:
        key = f"{deck}|{workload}|{variant}"
        counts[key] = counts.get(key, 0) + 1
    return counts


def missing_samples(report: dict, deck: str) -> list[str]:
    """The E, L and O samples of the three paired workloads that did not finish or never ran.
    A report that carries its plan is held to it; one without is held to the pairs it has."""
    planned = report["environment"].get("planned")
    table = _by(report["samples"])
    out = []
    for workload in LAZY_WORKLOADS:
        seen = {
            pair for v in LAZY_VARIANTS for pair in table.get((deck, workload, v), {})
        }
        for v in LAZY_VARIANTS:
            done = sum(
                1
                for s in table.get((deck, workload, v), {}).values()
                if s["status"] == "ok"
            )
            if planned is not None:
                need = planned.get(f"{deck}|{workload}|{v}", 0)
            else:
                need = len(seen)
            if done < need:
                out.append(f"{workload} {v}: {done} of {need}")
    return out


def summarise(report: dict) -> dict:
    """The numbers of the plan's section 5 from a result file, per deck."""
    table = _by(report["samples"])
    decks = sorted({s["deck"] for s in report["samples"]})
    out: dict = {"environment": report["environment"], "decks": {}}
    for deck in decks:
        entry: dict = {}
        entry["failed"] = [
            {
                k: s[k]
                for k in ("workload", "variant", "pair", "status", "why")
                if k in s
            }
            for s in report["samples"]
            if s["deck"] == deck and s["status"] != "ok"
        ]
        entry["missing"] = missing_samples(report, deck)
        entry["loaded_samples"] = sum(
            1 for s in report["samples"] if s["deck"] == deck and s["loaded"]
        )
        speed, rss, versus = {}, {}, {}
        for workload in ("PT-hold", "PT-stream", "P1"):
            for v in ("E", "L", "J-msgspec", "J-pydantic"):
                if v not in WORKLOADS[workload]:
                    continue
                speed[f"{workload} {v}"] = _stat(
                    _ratios(table, deck, workload, "O", v, "wall_ns"), "min"
                )
                rss[f"{workload} {v}"] = _stat(
                    _ratios(table, deck, workload, v, "O", "rss"), "max"
                )
            versus[f"{workload} wall E/L"] = _stat(
                _ratios(table, deck, workload, "E", "L", "wall_ns"), "min"
            )
            versus[f"{workload} rss L/E"] = _stat(
                _ratios(table, deck, workload, "L", "E", "rss"), "max"
            )
        entry["speedup_vs_python_pptx"] = speed
        entry["rss_ratio_vs_python_pptx"] = rss
        entry["lazy_vs_eager"] = versus
        j = {}
        for workload in ("P", "PT-hold"):
            for v in ("J-msgspec", "J-pydantic"):
                j[f"{workload} {v} wall/E"] = _stat(
                    _ratios(table, deck, workload, v, "E", "wall_ns"), "max"
                )
                j[f"{workload} {v} rss/E"] = _stat(
                    _ratios(table, deck, workload, v, "E", "rss"), "max"
                )
        for v in ("J-msgspec", "J-pydantic"):
            j[f"{v} emit_ns median"] = _median(table, deck, "P", v, "emit_ns")
            j[f"{v} decode_ns median"] = _median(table, deck, "P", v, "decode_ns")
        entry["json_vs_eager"] = j
        phase = {
            f: _median(table, deck, "PHASE", "E", f)
            for f in (
                "wall_ns",
                "open_ns",
                "extract_ns",
                "materialise_ns",
                "gc_ns",
                "objects",
            )
        }
        if phase["wall_ns"]:
            phase["materialise_share"] = phase["materialise_ns"] / phase["wall_ns"]
        entry["eager_phases"] = phase
        cost = {}
        for v in CANDIDATES:
            gc_ns = _median(table, deck, "GC", v, "gc_ns")
            wall = _median(table, deck, "PT-hold", v, "wall_ns")
            objects = _median(table, deck, "GC", v, "objects_rep")
            alive = _median(table, deck, "GC", v, "footprint_rep")
            start = _median(table, deck, "GC", v, "footprint_start")
            mid = _median(table, deck, "GC", v, "footprint_mid")
            after = _median(table, deck, "GC", v, "footprint_after")
            dropped = mid - after if mid and after else None
            cost[v] = {
                "gc_ns": gc_ns,
                "pt_hold_ns": wall,
                "gc_share_of_pt_hold": gc_ns / wall if gc_ns and wall else None,
                "objects": objects,
                "bytes_per_object": dropped / objects if dropped and objects else None,
                "released_by_drop": dropped,
                "footprint_alive_over_start": alive - start
                if alive and start
                else None,
            }
        entry["gc_and_objects"] = cost
        kept = {}
        for v in ("E", "L"):
            kept[v] = {
                f: _median(table, deck, "RET", v, f)
                for f in (
                    "footprint_start",
                    "footprint_alive",
                    "footprint_after",
                    "objects_start",
                    "objects_after",
                )
            }
        for v, row in kept.items():
            if row["objects_after"] and row["objects_start"]:
                row["retained_objects"] = row["objects_after"] - row["objects_start"]
            if row["footprint_after"] and row["footprint_start"]:
                row["retained_footprint"] = (
                    row["footprint_after"] - row["footprint_start"]
                )
        entry["retention"] = kept
        entry["attr_ns"] = {v: _attr_medians(table, deck, v) for v in WORKLOADS["ATTR"]}
        out["decks"][deck] = entry
    out["decisions"] = decide(out)
    return out


def decide(summary: dict) -> dict:
    """The rule of the plan on the numbers at hand (one interpreter's file at a time). A
    positive answer needs every planned E, L and O pair; a violation among the surviving pairs
    is a rejection whether or not the rest finished."""
    verdict: dict = {"per_deck": {}}
    for deck, entry in summary["decks"].items():
        hold = entry["lazy_vs_eager"].get("PT-hold wall E/L")
        rss = entry["rss_ratio_vs_python_pptx"]
        e_rss, l_rss = rss.get("PT-hold E"), rss.get("PT-hold L")
        phase = entry["eager_phases"]
        eager_gc = entry["gc_and_objects"]["E"]["gc_share_of_pt_hold"]
        have = bool(hold and e_rss and l_rss)
        violated = have and (hold["min"] < 1.10 or l_rss["max"] > e_rss["max"])
        complete = have and not entry["missing"]
        verdict["per_deck"][deck] = {
            "min E/L on PT-hold": hold and hold["min"],
            "L max RSS ratio vs python-pptx": l_rss and l_rss["max"],
            "E max RSS ratio vs python-pptx": e_rss and e_rss["max"],
            "complete": complete,
            "missing samples": entry["missing"],
            "lazy rule violated on the surviving pairs": bool(violated),
            "lazy rule met on this interpreter": bool(complete and not violated),
            "E RSS ratio above 1.0 on PT-hold or PT-stream": any(
                (rss.get(k) or {}).get("geomean", 0) > 1.0
                for k in ("PT-hold E", "PT-stream E")
            ),
            "trigger materialise over 50% of parse wall": bool(
                phase.get("materialise_share") and phase["materialise_share"] > 0.5
            ),
            "trigger gc over 20% of PT-hold": bool(eager_gc and eager_gc > 0.2),
            "a J variant beats E by 1.5x on PT-hold": any(
                (entry["json_vs_eager"].get(f"PT-hold {v} wall/E") or {}).get(
                    "geomean", 9
                )
                <= 1 / 1.5
                for v in ("J-msgspec", "J-pydantic")
            ),
        }
    return verdict


def recommend(summaries: list[dict]) -> dict:
    """Lazy per slide is recommended only when every deck of every summary meets the rule with
    all its planned pairs and at least two interpreters were measured; one violation rejects it."""
    reasons: list[str] = []
    minors = {
        ".".join(s["environment"].get("candidate_python", "?").split(".")[:2])
        for s in summaries
    }
    rejected = undetermined = False
    for summary in summaries:
        python = summary["environment"].get("candidate_python", "?")
        for deck, got in summary["decisions"]["per_deck"].items():
            if got["lazy rule violated on the surviving pairs"]:
                rejected = True
                reasons.append(f"{python} {deck}: rule violated")
            elif not got["complete"]:
                undetermined = True
                reasons.append(
                    f"{python} {deck}: incomplete ({'; '.join(got['missing samples']) or 'no PT-hold pair'})"
                )
    if len(minors) < 2:
        undetermined = True
        reasons.append(f"one interpreter measured ({', '.join(sorted(minors))})")
    lazy = "rejected" if rejected else "undetermined" if undetermined else "recommended"
    return {"lazy": lazy, "reasons": reasons}


# ---------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--decks", nargs="*", default=["deck300", "charts"], choices=DECKS
    )
    parser.add_argument(
        "--pairs", type=int, help="pairs per deck, replacing the plan's"
    )
    parser.add_argument(
        "--workloads", nargs="*", default=list(WORKLOADS), choices=WORKLOADS
    )
    parser.add_argument(
        "--variants",
        default=",".join((*CANDIDATES, "O")),
        help="comma separated subset of E,L,J-msgspec,J-pydantic,O",
    )
    parser.add_argument(
        "--python", default=sys.executable, help="candidate interpreter"
    )
    parser.add_argument(
        "--oracle-python", default=str(REPO / ".venv-oracle" / "bin" / "python")
    )
    parser.add_argument("--out")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--summarise",
        nargs="+",
        metavar="FILE",
        help="result files of one interpreter; several are pooled as further pairs",
    )
    parser.add_argument(
        "--recommend",
        nargs="+",
        metavar="FILES",
        help="one group per interpreter, each group's result files joined by commas",
    )
    parser.add_argument("--child", nargs=3, metavar=("VARIANT", "WORKLOAD", "PATH"))
    args = parser.parse_args(argv)
    if args.child:
        json.dump(child(*args.child), sys.stdout, allow_nan=False)
        return 0
    if args.summarise:
        print(json.dumps(summarise(pool(args.summarise)), indent=1, default=str))
        return 0
    if args.recommend:
        summaries = [summarise(pool(group.split(","))) for group in args.recommend]
        print(json.dumps(recommend(summaries), indent=1))
        return 0
    variants = set(args.variants.split(","))
    specs = plan(args.decks, variants, args.pairs, args.workloads)
    if args.dry_run:
        for deck, workload, pair, variant in specs:
            print(f"{deck}\t{workload}\tpair {pair}\t{variant}")
        print(f"{len(specs)} samples", file=sys.stderr)
        return 0
    for deck in args.decks:
        if not DECKS[deck].exists():
            raise SystemExit(
                f"{deck}: {DECKS[deck]} is absent; build it with bench.fixtures"
            )
    report = {
        "environment": environment(args.python, args.oracle_python, specs),
        "samples": [],
    }
    for number, spec in enumerate(specs, 1):
        record = sample(args.python, args.oracle_python, spec)
        report["samples"].append(record)
        print(
            f"[{number}/{len(specs)}] {spec} {record['status']}",
            file=sys.stderr,
            flush=True,
        )
        if args.out:
            Path(args.out).write_text(json.dumps(report))
    report["environment"]["load_1m_end"] = os.getloadavg()[0]
    if args.out:
        Path(args.out).write_text(json.dumps(report))
    else:
        print(json.dumps(summarise(report), indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
