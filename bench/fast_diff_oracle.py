"""python-pptx side of the FAST diff benchmark: the same comparison written with python-pptx and
the standard library, so the two can be timed against each other and their reports compared.

Runs as `.venv-oracle/bin/python -I bench/fast_diff_oracle.py MODE A B [OUT]`. `MODE` is `time`
(one timed run, JSON on stdout), `report` (the normalised report in OUT) or `check` (untimed:
whether reading the two decks changed any part).

The comparison has the semantics of `rusty_pptx.fast.diff`: slides pair by stored id (occurrences
of a repeated id in order); the matched slides outside one longest increasing run of positions are
moves; shapes pair by a stored id occurring once on each side, then by equal (id, name, kind) at the
same index; text frames flatten with "\\n" between paragraphs and compare by code point.
"""

from __future__ import annotations

import bisect
import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "fast"))

import oracle_tree
from pptx import Presentation
from pptx.oxml.ns import qn
from pptx.table import Table

from bench.fast_diff_report import counts, digest
from bench.run import peak_rss_bytes

FRAME_CELL_CAP = 65_536
CALL_CELL_CAP = 1_048_576
FIELDS = ("name", "kind", "left", "top", "width", "height", "rotation")


def read_shape(shape, kind_of, effective, table_of, qn):
    el = shape._element
    frame = None
    if el.tag == qn("p:sp") and el.txBody is not None:
        frame = "\n".join(p.text for p in shape.text_frame.paragraphs)
    cells = None
    kids = []
    if el.tag == qn("p:graphicFrame"):
        tbl = el.xpath("./a:graphic/a:graphicData/a:tbl")
        if tbl:
            cells = []
            for row in table_of(tbl[0], shape).rows:
                cells.append(
                    [
                        "\n".join(p.text for p in cell.text_frame.paragraphs)
                        if cell._tc.txBody is not None
                        else None
                        for cell in row.cells
                    ]
                )
    elif el.tag == qn("p:grpSp"):
        kids = [read_shape(k, kind_of, effective, table_of, qn) for k in shape.shapes]
    return {
        "id": shape.shape_id,
        "name": shape.name,
        "kind": kind_of(shape),
        "left": effective(shape, "left"),
        "top": effective(shape, "top"),
        "width": effective(shape, "width"),
        "height": effective(shape, "height"),
        "rotation": shape.rotation,
        "frame": frame,
        "cells": cells,
        "kids": kids,
    }


def stored_slides(prs):
    """Stored slide ids and part names in list order. Read before `prs.slides`, which renames slide
    parts, and instead of `slide.slide_id`, which searches the whole list for every slide."""
    entries = prs.part._element.sldIdLst
    if entries is None:
        return []
    return [
        (int(entry.id), str(prs.part.related_part(entry.rId).partname))
        for entry in entries
    ]


def read_slides(prs):
    kind_of = oracle_tree.Walker(prs, []).kind
    ids = [slide_id for slide_id, _ in stored_slides(prs)]
    return [
        {
            "index": index,
            "id": ids[index],
            "shapes": [
                read_shape(s, kind_of, oracle_tree.effective, Table, qn)
                for s in slide.shapes
            ],
        }
        for index, slide in enumerate(prs.slides)
    ]


def match_slides(a, b):
    queues: dict[int, list] = {}
    for at, slide in enumerate(a):
        queues.setdefault(slide["id"], [[], 0])[0].append(at)
    out = []
    for slide in b:
        entry = queues.get(slide["id"])
        if entry is None or entry[1] >= len(entry[0]):
            out.append(None)
            continue
        out.append(entry[0][entry[1]])
        entry[1] += 1
    return out


def moves(a, b, b_to_a):
    matched = [(bi, ai) for bi, ai in enumerate(b_to_a) if ai is not None]
    tails: list[int] = []
    tail_values: list[int] = []
    previous = [-1] * len(matched)
    for k, (_, ai) in enumerate(matched):
        at = bisect.bisect_left(tail_values, ai)
        if at > 0:
            previous[k] = tails[at - 1]
        if at == len(tails):
            tails.append(k)
            tail_values.append(ai)
        else:
            tails[at] = k
            tail_values[at] = ai
    kept = set()
    at = tails[-1] if tails else -1
    while at != -1:
        kept.add(at)
        at = previous[at]
    return [
        [a[ai]["index"], a[ai]["id"], b[bi]["index"], b[bi]["id"]]
        for k, (bi, ai) in enumerate(matched)
        if k not in kept
    ]


def pair_siblings(a, b):
    in_a: dict[int, list] = {}
    for i, shape in enumerate(a):
        if shape["id"] > 0:
            entry = in_a.setdefault(shape["id"], [i, 0])
            entry[1] += 1
    in_b: dict[int, int] = {}
    for shape in b:
        if shape["id"] > 0:
            in_b[shape["id"]] = in_b.get(shape["id"], 0) + 1
    taken = [False] * len(a)
    pairs: list[int | None] = []
    for shape in b:
        entry = in_a.get(shape["id"])
        if entry and shape["id"] > 0 and entry[1] == 1 and in_b[shape["id"]] == 1:
            taken[entry[0]] = True
            pairs.append(entry[0])
        else:
            pairs.append(None)
    for j, shape in enumerate(b):
        if pairs[j] is not None or j >= len(a) or taken[j]:
            continue
        other = a[j]
        if (other["id"], other["name"], other["kind"]) == (
            shape["id"],
            shape["name"],
            shape["kind"],
        ):
            taken[j] = True
            pairs[j] = j
    return pairs, taken


def align(a, b, base):
    m, n = len(a), len(b)
    table = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        row, below = table[i], table[i + 1]
        for j in range(n - 1, -1, -1):
            row[j] = below[j + 1] + 1 if a[i] == b[j] else max(below[j], row[j + 1])
    spans = []
    i = j = 0
    start = None

    def close(i, j):
        nonlocal start
        if start is not None:
            si, sj = start
            spans.append([base + si, base + i, base + sj, base + j, a[si:i], b[sj:j]])
            start = None

    while i < m and j < n:
        if a[i] == b[j]:
            close(i, j)
            i += 1
            j += 1
            continue
        if start is None:
            start = (i, j)
        if table[i + 1][j] >= table[i][j + 1]:
            i += 1
        else:
            j += 1
    if (i < m or j < n) and start is None:
        start = (i, j)
    close(m, n)
    return spans


class Walk:
    def __init__(self):
        self.budget = CALL_CELL_CAP
        self.changes = []

    def spans(self, before, after):
        if before == after:
            return [], False
        limit = min(len(before), len(after))
        prefix = 0
        while prefix < limit and before[prefix] == after[prefix]:
            prefix += 1
        rest_a, rest_b = before[prefix:], after[prefix:]
        limit = min(len(rest_a), len(rest_b))
        suffix = 0
        while suffix < limit and rest_a[-1 - suffix] == rest_b[-1 - suffix]:
            suffix += 1
        mid_a = rest_a[: len(rest_a) - suffix]
        mid_b = rest_b[: len(rest_b) - suffix]
        m, n = len(mid_a), len(mid_b)

        def whole(coarse):
            return [[prefix, prefix + m, prefix, prefix + n, mid_a, mid_b]], coarse

        if m == 0 or n == 0:
            return whole(False)
        cells = (m + 1) * (n + 1)
        if cells > FRAME_CELL_CAP or cells > self.budget:
            return whole(True)
        self.budget -= cells
        return align(mid_a, mid_b, prefix), False

    def frame(self, cell, a, b):
        if a is not None and b is not None and a == b:
            return None
        if (a is None) == (b is None) and (a or "") == (b or ""):
            return None
        spans, coarse = self.spans(a or "", b or "")
        return [cell, a is not None, b is not None, coarse, spans]

    def shape(self, before, after, addr_a, addr_b):
        fields = []
        for name in FIELDS:
            if before[name] != after[name]:
                fields.append([name, before[name], after[name]])
        texts = []
        change = self.frame(None, before["frame"], after["frame"])
        if change:
            texts.append(change)
        rows_a, rows_b = before["cells"] or [], after["cells"] or []
        for r in range(max(len(rows_a), len(rows_b))):
            row_a = rows_a[r] if r < len(rows_a) else []
            row_b = rows_b[r] if r < len(rows_b) else []
            for c in range(max(len(row_a), len(row_b))):
                change = self.frame(
                    [r, c],
                    row_a[c] if c < len(row_a) else None,
                    row_b[c] if c < len(row_b) else None,
                )
                if change:
                    texts.append(change)
        if fields or texts:
            self.changes.append(
                [
                    addr_a,
                    addr_b,
                    "modified",
                    before["id"],
                    after["id"],
                    before["name"],
                    after["name"],
                    fields,
                    texts,
                ]
            )

    def siblings(self, a, b, slide_a, slide_b, path_a, path_b):
        pairs, taken = pair_siblings(a, b)
        for j, shape in enumerate(b):
            here_b = [*path_b, j]
            i = pairs[j]
            if i is None:
                self.changes.append(
                    [
                        None,
                        [*slide_b, here_b],
                        "added",
                        None,
                        shape["id"],
                        None,
                        shape["name"],
                        [],
                        [],
                    ]
                )
                continue
            here_a = [*path_a, i]
            self.shape(a[i], shape, [*slide_a, here_a], [*slide_b, here_b])
            self.siblings(a[i]["kids"], shape["kids"], slide_a, slide_b, here_a, here_b)
        for i, shape in enumerate(a):
            if not taken[i]:
                self.changes.append(
                    [
                        [*slide_a, [*path_a, i]],
                        None,
                        "removed",
                        shape["id"],
                        None,
                        shape["name"],
                        None,
                        [],
                        [],
                    ]
                )


def compare(a, b):
    b_to_a = match_slides(a, b)
    matched_a = {ai for ai in b_to_a if ai is not None}
    walk = Walk()
    for slide_b, ai in zip(b, b_to_a):
        if ai is not None:
            slide_a = a[ai]
            walk.siblings(
                slide_a["shapes"],
                slide_b["shapes"],
                [slide_a["index"], slide_a["id"]],
                [slide_b["index"], slide_b["id"]],
                [],
                [],
            )
    return {
        "added": [[s["index"], s["id"]] for s, ai in zip(b, b_to_a) if ai is None],
        "removed": [
            [s["index"], s["id"]] for i, s in enumerate(a) if i not in matched_a
        ],
        "moved": moves(a, b, b_to_a),
        "changes": walk.changes,
    }


def run(path_a, path_b):
    return compare(read_slides(Presentation(path_a)), read_slides(Presentation(path_b)))


def rename_pairs(before, after):
    old, new = before["parts"], after["parts"]
    return sorted(
        [old[k][0], new[k][0]]
        for k in old.keys() & new.keys()
        if old[k][0] != new[k][0]
    )


def untimed_check(path_a, path_b) -> dict:
    """What reading a deck did to its package, by the FP1 snapshot: parts added, removed or changed,
    the stored slide part names, and every rename as an (old, new) pair."""
    verdict = {}
    for label, path in (("a", path_a), ("b", path_b)):
        prs = Presentation(path)
        before = oracle_tree.snapshot(prs)
        stored = [name for _, name in stored_slides(prs)]
        read_slides(prs)
        after = oracle_tree.snapshot(prs)
        verdict[label] = {
            "changed": sorted(oracle_tree.changes(before, after)),
            "stored": stored,
            "renamed": rename_pairs(before, after),
        }
    return verdict


def main() -> None:
    mode, path_a, path_b = sys.argv[1:4]
    if mode == "check":
        json.dump(untimed_check(path_a, path_b), sys.stdout)
        return
    started = time.perf_counter_ns()
    report = run(path_a, path_b)
    elapsed = time.perf_counter_ns() - started
    if mode == "report":
        Path(sys.argv[4]).write_text(json.dumps(report, sort_keys=True))
    json.dump(
        {
            "wall_ns": elapsed,
            "rss": peak_rss_bytes(),
            "digest": digest(report),
            "counts": counts(report),
        },
        sys.stdout,
    )


if __name__ == "__main__":
    main()
