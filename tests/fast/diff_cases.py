"""Edit scripts for the FAST diff tests.

A deck is described by a spec (slides, boxes, runs, cells) with a handle on every slide and box. The
spec is built with the compatible `rusty_pptx.Presentation`, saved, reopened, edited by a script of
operations and saved again. The same script is applied to a copy of the spec, and the changes the
diff must report are derived from the two specs by handle, never by address.
"""

from __future__ import annotations

import collections
import copy
import dataclasses
import io
from typing import Any

from rusty_pptx import Presentation

FIELD_ORDER = ("name", "kind", "left", "top", "width", "height", "rotation")


@dataclasses.dataclass
class Box:
    handle: str
    name: str
    kind: str
    left: int
    top: int
    width: int
    height: int
    rotation: float = 0.0
    paras: list[list[str]] | None = None
    cells: list[list[str]] | None = None
    kids: list[Box] = dataclasses.field(default_factory=list)
    shape_id: int = 0


@dataclasses.dataclass
class SlideSpec:
    handle: str
    boxes: list[Box]
    slide_id: int = 0


Deck = list[SlideSpec]


def textbox(handle, paras, left=100, top=200, width=3000, height=400, name=None) -> Box:
    return Box(
        handle, name or handle, "TEXT_BOX", left, top, width, height, paras=paras
    )


def group(handle, kids: list[Box]) -> Box:
    left = min(k.left for k in kids)
    top = min(k.top for k in kids)
    right = max(k.left + k.width for k in kids)
    bottom = max(k.top + k.height for k in kids)
    return Box(
        handle,
        handle,
        "GROUP",
        left,
        top,
        right - left,
        bottom - top,
        kids=kids,
    )


def table(handle, cells: list[list[str]]) -> Box:
    return Box(handle, handle, "TABLE", 500, 5000, 6000, 900, cells=cells)


LONG = "".join(chr(ord("a") + (i * 7) % 26) for i in range(300))
LONG_OTHER = "".join(chr(ord("a") + (i * 11 + 3) % 26) for i in range(300))


def fixture() -> Deck:
    return [
        SlideSpec(
            "S0",
            [
                textbox("A", [["Alpha ", "beta ", "gamma"]]),
                textbox("B", [["Second para"], ["Third"]], top=700),
                group(
                    "G",
                    [
                        textbox("C", [["inside"]], 10, 20, 300, 40),
                        textbox("D", [["deep text"]], 400, 20, 300, 40),
                    ],
                ),
                table("T", [["a", "b", "c"], ["d", "e", "f"]]),
            ],
        ),
        SlideSpec(
            "S1",
            [textbox("E", [["one"]]), textbox("F", [["two ", "runs"]], top=700)],
        ),
        SlideSpec("S2", [textbox("H", [["h"]]), textbox("LONG", [[LONG]], top=700)]),
        SlideSpec(
            "S3",
            [
                textbox("U", [["żółw 🐢 x"]]),
                textbox("BR", [["line one\x0bline two"]], top=700),
            ],
        ),
        SlideSpec(
            "S4",
            [
                textbox("J", [["j"]]),
                textbox("EM", [[]], top=700),
                textbox("NF", None, top=1400),
            ],
        ),
    ]


def save(prs) -> bytes:
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def blank(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def build_box(shapes, box: Box):
    if box.kind == "GROUP":
        made = shapes.add_group_shape()
        for kid in box.kids:
            build_box(made.shapes, kid)
        made.name = box.name
        return made
    if box.kind == "TABLE":
        rows, cols = len(box.cells), len(box.cells[0])
        made = shapes.add_table(rows, cols, box.left, box.top, box.width, box.height)
        for r, row in enumerate(box.cells):
            for c, text in enumerate(row):
                made.table.cell(r, c).text = text
    else:
        made = shapes.add_textbox(box.left, box.top, box.width, box.height)
        if box.paras is None:
            element = made._element
            element.remove(element.txBody)
        else:
            frame = made.text_frame
            for p, runs in enumerate(box.paras):
                paragraph = frame.paragraphs[0] if p == 0 else frame.add_paragraph()
                if any("\x0b" in run for run in runs):
                    paragraph.text = "".join(runs)
                    continue
                for run in runs:
                    paragraph.add_run().text = run
    made.name = box.name
    return made


def build(deck: Deck) -> bytes:
    prs = Presentation()
    for slide_spec in deck:
        slide = blank(prs)
        for box in slide_spec.boxes:
            build_box(slide.shapes, box)
    data = save(prs)
    read_ids(deck, data)
    return data


def read_ids(deck: Deck, data: bytes) -> None:
    prs = Presentation(io.BytesIO(data))
    assert len(prs.slides) == len(deck)
    for slide_spec, slide in zip(deck, prs.slides):
        slide_spec.slide_id = slide.slide_id
        read_box_ids(slide_spec.boxes, slide.shapes)


def read_box_ids(boxes: list[Box], shapes) -> None:
    assert len(boxes) == len(shapes), [b.handle for b in boxes]
    for box, shape in zip(boxes, shapes):
        assert shape.name == box.name, (shape.name, box.name)
        box.shape_id = shape.shape_id
        if box.kind == "GROUP":
            read_box_ids(box.kids, shape.shapes)


def walk(boxes: list[Box]):
    for box in boxes:
        yield box
        yield from walk(box.kids)


def find(deck: Deck, handle: str):
    """`(slide, siblings, box)` of a box, or `None` when the script removed it."""
    for slide in deck:
        found = find_in(slide.boxes, handle)
        if found is not None:
            return slide, found[0], found[1]
    return None


def find_in(boxes: list[Box], handle: str):
    for box in boxes:
        if box.handle == handle:
            return boxes, box
        found = find_in(box.kids, handle)
        if found is not None:
            return found
    return None


def slide_of(deck: Deck, handle: str) -> SlideSpec | None:
    return next((s for s in deck if s.handle == handle), None)


def flat_frame(box: Box) -> str | None:
    if box.paras is None:
        return None
    return "\n".join("".join(runs) for runs in box.paras)


class Script:
    """Applies operations to a reopened deck and to the spec of that deck, in step."""

    def __init__(self, data: bytes, deck: Deck, suppressed: frozenset = frozenset()):
        self.suppressed = suppressed
        self.effective: collections.Counter[str] = collections.Counter()
        self.edited_runs: dict[tuple[str, int], set[int]] = {}
        self.prs = Presentation(io.BytesIO(data))
        self.deck = copy.deepcopy(deck)
        self.slides = {
            spec.handle: slide for spec, slide in zip(self.deck, self.prs.slides)
        }
        self.shapes: dict[str, Any] = {}
        for spec, slide in zip(self.deck, self.prs.slides):
            self.collect(spec.boxes, slide.shapes)
        self.applied = 0

    def collect(self, boxes, shapes):
        for box, shape in zip(boxes, shapes):
            self.shapes[box.handle] = shape
            if box.kind == "GROUP":
                self.collect(box.kids, shape.shapes)

    def run(self, ops) -> bytes:
        for op in ops:
            if op[0] not in self.suppressed:
                getattr(self, "op_" + op[0])(*op[1:])
        return save(self.prs)

    def target(self, handle):
        found = find(self.deck, handle)
        if found is None:
            return None
        return self.shapes[handle], found[2]

    def op_add_slide(self, handle, text):
        if slide_of(self.deck, handle) is not None or find(self.deck, handle + "-box"):
            return
        slide = blank(self.prs)
        box = textbox(handle + "-box", [[text]])
        shape = build_box(slide.shapes, box)
        box.shape_id = shape.shape_id
        spec = SlideSpec(handle, [box], slide.slide_id)
        self.deck.append(spec)
        self.slides[handle] = slide
        self.shapes[box.handle] = shape
        self.applied += 1
        self.effective["slide add"] += 1

    def op_add_box(self, slide_handle, box: Box):
        spec = slide_of(self.deck, slide_handle)
        if spec is None or find(self.deck, box.handle) is not None:
            return
        box = copy.deepcopy(box)
        shape = build_box(self.slides[slide_handle].shapes, box)
        box.shape_id = shape.shape_id
        spec.boxes.append(box)
        self.shapes[box.handle] = shape
        self.applied += 1
        self.effective["shape add"] += 1

    def op_move(self, handle, left, top):
        if (found := self.target(handle)) is None:
            return
        shape, box = found
        changed = (box.left, box.top) != (left, top)
        shape.left, shape.top = left, top
        box.left, box.top = left, top
        self.applied += 1
        self.effective["shape move"] += changed

    def op_resize(self, handle, width, height):
        if (found := self.target(handle)) is None:
            return
        shape, box = found
        changed = (box.width, box.height) != (width, height)
        shape.width, shape.height = width, height
        box.width, box.height = width, height
        self.applied += 1
        self.effective["shape resize"] += changed

    def op_rename(self, handle, name):
        if (found := self.target(handle)) is None:
            return
        shape, box = found
        changed = box.name != name
        shape.name = name
        box.name = name
        self.applied += 1
        self.effective["shape rename"] += changed

    def op_rotate(self, handle, degrees):
        if (found := self.target(handle)) is None:
            return
        shape, box = found
        shape.rotation = degrees
        box.rotation = degrees
        self.applied += 1

    def op_set_run(self, handle, p, r, text):
        if (found := self.target(handle)) is None:
            return
        shape, box = found
        if box.paras is None or p >= len(box.paras) or r >= len(box.paras[p]):
            return
        changed = box.paras[p][r] != text
        shape.text_frame.paragraphs[p].runs[r].text = text
        box.paras[p][r] = text
        self.applied += 1
        if changed:
            self.effective["single-run edit"] += 1
            runs = self.edited_runs.setdefault((handle, p), set())
            if runs - {r}:
                self.effective["cross-run edit"] += 1
            runs.add(r)

    def op_set_para(self, handle, p, text):
        if (found := self.target(handle)) is None:
            return
        shape, box = found
        if box.paras is None or p >= len(box.paras):
            return
        changed = "".join(box.paras[p]) != text
        shape.text_frame.paragraphs[p].text = text
        box.paras[p] = [text] if text else []
        self.applied += 1
        self.edited_runs.pop((handle, p), None)
        self.effective["paragraph edit"] += changed

    def op_set_cell(self, handle, r, c, text):
        if (found := self.target(handle)) is None:
            return
        shape, box = found
        if box.cells is None or r >= len(box.cells) or c >= len(box.cells[r]):
            return
        changed = box.cells[r][c] != text
        shape.table.cell(r, c).text = text
        box.cells[r][c] = text
        self.applied += 1
        self.effective["cell edit"] += changed

    def op_drop_frame(self, handle):
        if (found := self.target(handle)) is None:
            return
        shape, box = found
        if box.kind != "TEXT_BOX" or box.paras is None:
            return
        element = shape._element
        element.remove(element.txBody)
        box.paras = None
        self.applied += 1

    def op_add_frame(self, handle):
        if (found := self.target(handle)) is None:
            return
        shape, box = found
        if box.kind != "TEXT_BOX" or box.paras is not None:
            return
        assert shape.text_frame is not None
        box.paras = [[]]
        self.applied += 1

    def op_delete_box(self, handle):
        found = find(self.deck, handle)
        if found is None:
            return
        _, siblings, box = found
        element = self.shapes[handle]._element
        element.getparent().remove(element)
        siblings.remove(box)
        self.applied += 1
        self.effective["shape delete"] += 1

    def op_delete_slide(self, handle):
        spec = slide_of(self.deck, handle)
        if spec is None:
            return
        ids = self.prs.slides._sldIdLst
        entry = next(e for e in ids if e.id == spec.slide_id)
        self.prs.part.drop_rel(entry.rId)
        ids.remove(entry)
        self.deck.remove(spec)
        self.applied += 1
        self.effective["slide delete"] += 1

    def op_move_slide(self, handle, to):
        spec = slide_of(self.deck, handle)
        if spec is None:
            return
        ids = self.prs.slides._sldIdLst
        entry = next(e for e in ids if e.id == spec.slide_id)
        ids.remove(entry)
        to = min(to, len(self.deck) - 1)
        ids.insert(to, entry)
        at = self.deck.index(spec)
        self.deck.remove(spec)
        self.deck.insert(to, spec)
        self.applied += 1
        self.effective["slide move"] += at != to


def observable(deck: Deck):
    """What a compat reading of the saved deck must show; the check that a script did its job."""

    def of(box: Box):
        return (
            box.shape_id,
            box.name,
            box.kind,
            box.left,
            box.top,
            box.width,
            box.height,
            box.rotation,
            None if box.paras is None else ["".join(r) for r in box.paras],
            box.cells,
            [of(k) for k in box.kids],
        )

    return [(s.slide_id, [of(b) for b in s.boxes]) for s in deck]


def snapshot(data: bytes):
    prs = Presentation(io.BytesIO(data))

    def of(shape):
        kind = shape.shape_type.name
        paras = None
        if shape.has_text_frame:
            frame = shape._element.txBody
            paras = (
                None if frame is None else [p.text for p in shape.text_frame.paragraphs]
            )
        cells = None
        if kind == "TABLE":
            cells = [[c.text for c in row.cells] for row in shape.table.rows]
        kids = [of(k) for k in shape.shapes] if kind == "GROUP" else []
        return (
            shape.shape_id,
            shape.name,
            kind,
            shape.left,
            shape.top,
            shape.width,
            shape.height,
            float(shape.rotation),
            paras,
            cells,
            kids,
        )

    return [(s.slide_id, [of(sh) for sh in s.shapes]) for s in prs.slides]


# ---------------------------------------------------------------------------------------------
# The changes the diff must report, derived from the two specs by handle.


def ref(index, slide_id):
    return {"_": "SlideRef", "index": index, "slide_id": slide_id}


def addr(index, slide_id, path):
    return [index, slide_id, list(path)]


def values(box: Box):
    return {
        "name": box.name,
        "kind": box.kind,
        "left": box.left,
        "top": box.top,
        "width": box.width,
        "height": box.height,
        "rotation": float(box.rotation),
    }


def text_changes(a: Box, b: Box, texts, spans):
    out = []

    def one(cell, before, after):
        if before == after and (before is None) == (after is None):
            return
        key = (b.handle, cell)
        change = {
            "_": "TextChange",
            "cell": None if cell is None else list(cell),
            "before_present": before is not None,
            "after_present": after is not None,
            "coarse": key in spans and spans[key][1],
            "spans": "SPANS",
        }
        texts.append((before or "", after or "", spans.get(key, (None,))[0]))
        out.append(change)

    one(None, flat_frame(a), flat_frame(b))
    rows_a, rows_b = a.cells or [], b.cells or []
    for r in range(max(len(rows_a), len(rows_b))):
        row_a = rows_a[r] if r < len(rows_a) else []
        row_b = rows_b[r] if r < len(rows_b) else []
        for c in range(max(len(row_a), len(row_b))):
            one(
                (r, c),
                row_a[c] if c < len(row_a) else None,
                row_b[c] if c < len(row_b) else None,
            )
    return out


class Expected:
    """The expected `DeckDiff` as a tree, with the text each text change must turn into the other."""

    def __init__(self, a: Deck, b: Deck, spans=None, moves=None):
        self.a, self.b = a, b
        self.spans = spans or {}
        self.texts: list[tuple[str, str, Any]] = []
        self.moves_given = moves
        self.entries: list[list] = []
        self.build()

    def build(self):
        ids_a = {s.slide_id: i for i, s in enumerate(self.a)}
        ids_b = {s.slide_id: i for i, s in enumerate(self.b)}
        self.added = [
            ref(i, s.slide_id) for i, s in enumerate(self.b) if s.slide_id not in ids_a
        ]
        self.removed = [
            ref(i, s.slide_id) for i, s in enumerate(self.a) if s.slide_id not in ids_b
        ]
        self.survivors = [
            (ids_a[s.slide_id], i) for i, s in enumerate(self.b) if s.slide_id in ids_a
        ]
        for i_b, slide_b in enumerate(self.b):
            if slide_b.slide_id in ids_a:
                i_a = ids_a[slide_b.slide_id]
                self.siblings(
                    self.a[i_a].boxes,
                    slide_b.boxes,
                    (i_a, slide_b.slide_id),
                    (i_b, slide_b.slide_id),
                    [],
                    [],
                )

    def siblings(self, boxes_a, boxes_b, slide_a, slide_b, path_a, path_b):
        by_handle = {box.handle: i for i, box in enumerate(boxes_a)}
        used = set()
        for j, box_b in enumerate(boxes_b):
            here_b = [*path_b, j]
            i = by_handle.get(box_b.handle)
            if i is None:
                self.entries.append(
                    [
                        [None, addr(*slide_b, here_b)],
                        {
                            "_": "ShapeChange",
                            "kind": "added",
                            "before_shape_id": None,
                            "after_shape_id": box_b.shape_id,
                            "before_name": None,
                            "after_name": box_b.name,
                            "fields": [],
                            "text_changes": [],
                        },
                    ]
                )
                continue
            used.add(i)
            box_a = boxes_a[i]
            here_a = [*path_a, i]
            fields = []
            va, vb = values(box_a), values(box_b)
            for name in FIELD_ORDER:
                if va[name] != vb[name]:
                    fields.append([name, va[name], vb[name]])
            texts = []
            changes = text_changes(box_a, box_b, texts, self.spans)
            if fields or changes:
                self.entries.append(
                    [
                        [addr(*slide_a, here_a), addr(*slide_b, here_b)],
                        {
                            "_": "ShapeChange",
                            "kind": "modified",
                            "before_shape_id": box_a.shape_id,
                            "after_shape_id": box_b.shape_id,
                            "before_name": box_a.name,
                            "after_name": box_b.name,
                            "fields": fields,
                            "text_changes": changes,
                        },
                    ]
                )
                self.texts.append((len(self.entries) - 1, texts))
            self.siblings(box_a.kids, box_b.kids, slide_a, slide_b, here_a, here_b)
        for i, box_a in enumerate(boxes_a):
            if i in used:
                continue
            self.entries.append(
                [
                    [addr(*slide_a, [*path_a, i]), None],
                    {
                        "_": "ShapeChange",
                        "kind": "removed",
                        "before_shape_id": box_a.shape_id,
                        "after_shape_id": None,
                        "before_name": box_a.name,
                        "after_name": None,
                        "fields": [],
                        "text_changes": [],
                    },
                ]
            )

    def derived_moves(self) -> list[dict]:
        """The `SlideMove` records, in `b` order, of the survivors outside the kept increasing run:
        patience sorting with a lower-bound tail replacement and predecessor links, as the plan
        fixes the tie rule."""
        kept = kept_run(self.survivors)
        return [
            {
                "_": "SlideMove",
                "before": ref(a_at, self.b[b_at].slide_id),
                "after": ref(b_at, self.b[b_at].slide_id),
            }
            for a_at, b_at in self.survivors
            if (a_at, b_at) not in kept
        ]

    def tree(self, moved=None):
        return {
            "_": "DeckDiff",
            "added_slides": self.added,
            "removed_slides": self.removed,
            "moved_slides": moved if moved is not None else self.moves_given,
            "shape_changes": self.entries,
        }


def kept_run(pairs: list[tuple[int, int]]) -> set[tuple[int, int]]:
    """The pairs (in `b` order, with `a` indices) patience sorting keeps as the increasing run."""
    tails: list[int] = []
    previous: list[int | None] = []
    for k, (a_at, _) in enumerate(pairs):
        low = 0
        while low < len(tails) and pairs[tails[low]][0] < a_at:
            low += 1
        previous.append(tails[low - 1] if low else None)
        if low == len(tails):
            tails.append(k)
        else:
            tails[low] = k
    kept = set()
    at = tails[-1] if tails else None
    while at is not None:
        kept.add(pairs[at])
        at = previous[at]
    return kept


def longest_increasing(values: list[int]) -> int:
    best = [1] * len(values)
    for i in range(len(values)):
        for j in range(i):
            if values[j] < values[i]:
                best[i] = max(best[i], best[j] + 1)
    return max(best, default=0)


def spans_apply(before: str, after: str, spans: list[dict]) -> bool:
    """The spans' unchanged gaps and replacement slices rebuild `after` from `before`, and each
    slice is the text at its own range."""
    chars_b, chars_a = list(before), list(after)
    out, at, to = [], 0, 0
    for span in spans:
        if not 0 <= span["before_start"] <= span["before_end"] <= len(chars_b):
            return False
        if not 0 <= span["after_start"] <= span["after_end"] <= len(chars_a):
            return False
        if span["before_text"] == span["after_text"]:
            return False
        if span["before_start"] < at or span["after_start"] < to:
            return False
        if span["before_start"] - at != span["after_start"] - to:
            return False
        if (
            "".join(chars_b[span["before_start"] : span["before_end"]])
            != span["before_text"]
        ):
            return False
        if (
            "".join(chars_a[span["after_start"] : span["after_end"]])
            != span["after_text"]
        ):
            return False
        out += chars_b[at : span["before_start"]]
        out += list(span["after_text"])
        at, to = span["before_end"], span["after_end"]
    out += chars_b[at:]
    return "".join(out) == after and (len(chars_b) - at) == (len(chars_a) - to)
