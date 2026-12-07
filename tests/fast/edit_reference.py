"""The API-based reference of `fast.replace_text`: the edit written against the python-pptx API,
so the same code runs on python-pptx, on the compatible `rusty_pptx.Presentation` and in the
benchmark. It reads a paragraph's run order from the raw children, which the API does not expose,
and touches nothing that is absent."""

from __future__ import annotations

import re

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
RUN = f"{{{A}}}r"
TX_BODY = f"{{{P}}}txBody"
A_TX_BODY = f"{{{A}}}txBody"
SHAPE_TAGS = tuple(
    f"{{{P}}}{name}"
    for name in ("sp", "grpSp", "graphicFrame", "cxnSp", "pic", "contentPart")
)


def lowered(text: str) -> str:
    return "".join(c.lower() for c in text)


class Finder:
    def __init__(self, mapping, regex: bool, match_case: bool):
        self.keys = list(mapping)
        self.values = [mapping[k] for k in self.keys]
        self.regex = regex
        self.match_case = match_case
        flags = 0 if match_case else re.IGNORECASE
        self.patterns = [re.compile(k, flags) for k in self.keys] if regex else None
        self.folded: dict[str, tuple[str, list[int | None]]] = {}

    def fold(self, text: str):
        found = self.folded.get(text)
        if found is None:
            pieces: list[str] = []
            starts: list[int | None] = []
            for index, c in enumerate(text):
                piece = c.lower()
                pieces.append(piece)
                starts.append(index)
                starts.extend([None] * (len(piece) - 1))
            starts.append(len(text))
            found = ("".join(pieces), starts)
            self.folded[text] = found
        return found

    def find(self, text: str, key: int, start: int):
        if self.regex:
            m = self.patterns[key].search(text, start)
            return None if m is None else (m.start(), m.end())
        if self.match_case:
            at = text.find(self.keys[key], start)
            return None if at < 0 else (at, at + len(self.keys[key]))
        folded, starts = self.fold(text)
        want = lowered(self.keys[key])
        from_ = starts.index(start)
        at = folded.find(want, from_)
        while at >= 0:
            s, e = starts[at], starts[at + len(want)]
            if s is not None and e is not None:
                return (s, e)
            at = folded.find(want, at + 1)
        return None

    def matches(self, text: str):
        out, cursor = [], 0
        while True:
            best = None
            for key in range(len(self.keys)):
                got = self.find(text, key, cursor)
                if got is not None and (best is None or got[0] < best[0]):
                    best = (got[0], got[1], key)
            if best is None:
                return out
            s, e, key = best
            if s == e:
                raise ValueError("zero-width match")
            if text[s:e] != self.values[key]:
                out.append(best)
            cursor = e


def escaped(text: str) -> str:
    return "".join(
        f"_x{ord(c):04X}_" if (ord(c) < 32 and c not in "\t\n") else c for c in text
    )


def edit_segment(runs, finder: Finder) -> int:
    if not runs:
        return 0
    texts = [r.text for r in runs]
    joined = "".join(texts)
    found = finder.matches(joined)
    if not found:
        return 0
    ends, at = [], 0
    for t in texts:
        at += len(t)
        ends.append(at)
    finals = [""] * len(runs)
    run = 0

    def copy(a, b):
        nonlocal run
        pos = a
        while pos < b:
            while ends[run] <= pos:
                run += 1
            take = min(b, ends[run])
            finals[run] += joined[pos:take]
            pos = take

    def put(pos, text):
        nonlocal run
        while ends[run] <= pos:
            run += 1
        finals[run] += text

    cursor = 0
    for s, e, key in found:
        copy(cursor, s)
        put(s, escaped(finder.values[key]))
        cursor = e
    copy(cursor, len(joined))
    changed = [(r, new) for r, old, new in zip(runs, texts, finals) if new != old]
    for r, new in changed:
        r.text = new
    return len(found) if changed else 0


def edit_paragraph(paragraph, finder: Finder) -> int:
    runs = list(paragraph.runs)
    total, segment, index = 0, [], 0
    for child in paragraph._p:
        if child.tag == RUN:
            segment.append(runs[index])
            index += 1
        elif isinstance(child.tag, str):
            total += edit_segment(segment, finder)
            segment = []
    return total + edit_segment(segment, finder)


def frame_paragraphs(text_frame):
    return list(text_frame.paragraphs)


def shape_paragraphs(shapes, path):
    """(path, paragraph) of every paragraph below `shapes`, in the order of the read API."""
    for index, shape in enumerate(shapes):
        here = [*path, index]
        element = shape._element
        tag = element.tag
        if tag == f"{{{P}}}sp":
            if element.find(TX_BODY) is not None:
                for p, paragraph in enumerate(shape.text_frame.paragraphs):
                    yield [*here, p], paragraph
        elif tag == f"{{{P}}}grpSp":
            yield from shape_paragraphs(shape.shapes, here)
        elif tag == f"{{{P}}}graphicFrame" and shape.has_table:
            for r, row in enumerate(shape.table.rows):
                for c, cell in enumerate(row.cells):
                    if cell.is_spanned or cell._tc.find(A_TX_BODY) is None:
                        continue
                    for p, paragraph in enumerate(cell.text_frame.paragraphs):
                        yield [*here, r, c, p], paragraph


def notes_paragraphs(slide):
    """The paragraphs of the first body placeholder of the notes slide."""
    notes = slide.notes_slide
    for index, shape in enumerate(notes.shapes):
        element = shape._element
        if not shape.is_placeholder:
            continue
        ph = element.xpath("./*[1]/p:nvPr/p:ph")
        if not ph or ph[0].get("type") != "body":
            continue
        if element.tag == f"{{{P}}}sp" and element.find(TX_BODY) is not None:
            for p, paragraph in enumerate(shape.text_frame.paragraphs):
                yield [index, p], paragraph
        return


def listed_slides(prs):
    """The slides in `p:sldIdLst` order, read from the list and its relationships. `prs.slides`
    renames the slide parts as a side effect, which an edit that must keep stored names cannot."""
    return [
        prs.part.related_part(entry.rId).slide for entry in prs.part._element.sldIdLst
    ]


def replace_text(prs, mapping, *, regex=False, match_case=True, scope="all"):
    """The edit and its report as a dict: replacements, per_slide_counts, addresses."""
    finder = Finder(mapping, regex, match_case)
    counts, addresses = [], []
    for index, slide in enumerate(listed_slides(prs)):
        count = 0
        parts = []
        if scope in ("all", "slides"):
            parts.append(
                (
                    str(slide.part.partname),
                    list(shape_paragraphs(slide.shapes, [])),
                )
            )
        if scope in ("all", "notes") and slide.has_notes_slide:
            parts.append(
                (
                    str(slide.notes_slide.part.partname),
                    list(notes_paragraphs(slide)),
                )
            )
        for partname, paragraphs in parts:
            for path, paragraph in paragraphs:
                n = edit_paragraph(paragraph, finder)
                if n:
                    count += n
                    addresses.append((index, slide.slide_id, partname, tuple(path)))
        counts.append(count)
    return {
        "replacements": sum(counts),
        "per_slide_counts": tuple(counts),
        "addresses": tuple(addresses),
    }
