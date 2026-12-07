"""The search `fast.search` is checked against, in plain Python over the FP1 tree.

`paragraphs(tree, notes)` walks `to_tree(fast.parse(src))` the way the plan's address rules say:
slides in order, shapes depth first (a shape's own frame, its table cells row by row with
spanned cells skipped, then its children), then the notes body. `matches` finds leftmost,
non-overlapping code-point ranges inside one paragraph. Case folding is stated differently from
the Rust code on purpose: for each start scalar it lowercases forward scalar by scalar until the
needle's length is reached, so a match always begins and ends between original scalars.
"""

from __future__ import annotations

import re


def frame_paragraphs(frame):
    return [] if frame is None else frame["paragraphs"]


def shape_paragraphs(shape, kind="shape"):
    for paragraph in frame_paragraphs(shape["text_frame"]):
        yield kind, paragraph
    table = shape["table"]
    if table is not None:
        for row in table["rows"]:
            for cell in row["cells"]:
                if cell["is_spanned"]:
                    continue
                for paragraph in frame_paragraphs(cell["text_frame"]):
                    yield "table", paragraph
    for child in shape["shapes"]:
        yield from shape_paragraphs(child, "group")


def paragraphs(tree, notes=True):
    """`(kind, slide_index, slide_id, path, text)` for every paragraph, in search order."""
    for slide in tree["slides"]:
        for shape in slide["shapes"]:
            for kind, p in shape_paragraphs(shape):
                yield kind, p["slide_index"], p["slide_id"], tuple(p["path"]), p["text"]
        body = None if slide["notes"] is None else slide["notes"]["text_frame"]
        if notes:
            for p in frame_paragraphs(body):
                path = (-1, *p["path"])
                yield "notes", p["slide_index"], p["slide_id"], path, p["text"]


# Scalars whose lowercase mapping differs somewhere between Unicode 13 (CPython 3.9) and 17 (the
# Rust core's tables, pinned by `fast::search`'s tests).
CASE_TABLES_DIFFER = frozenset(
    code
    for first, last in (
        (0x1C89, 0x1C89),
        (0x2C2F, 0x2C2F),
        (0xA7C0, 0xA7C0),
        (0xA7CB, 0xA7CC),
        (0xA7CE, 0xA7CE),
        (0xA7D0, 0xA7D0),
        (0xA7D2, 0xA7D2),
        (0xA7D4, 0xA7D4),
        (0xA7D6, 0xA7D6),
        (0xA7D8, 0xA7D8),
        (0xA7DA, 0xA7DA),
        (0xA7DC, 0xA7DC),
        (0x10570, 0x1057A),
        (0x1057C, 0x1058A),
        (0x1058C, 0x10592),
        (0x10594, 0x10595),
        (0x10D50, 0x10D65),
        (0x16EA0, 0x16EB8),
    )
    for code in range(first, last + 1)
)


def case_stable(*texts):
    """Whether every interpreter and the core lowercase the scalars of `texts` alike."""
    return all(CASE_TABLES_DIFFER.isdisjoint(map(ord, text)) for text in texts)


def literal(text, pattern):
    out, at = [], text.find(pattern)
    while at != -1:
        out.append((at, at + len(pattern)))
        at = text.find(pattern, at + len(pattern))
    return out


def folded(text, pattern):
    needle = "".join(c.lower() for c in pattern)
    out, start = [], 0
    while start < len(text):
        seen, end = "", start
        while end < len(text) and len(seen) < len(needle):
            seen += text[end].lower()
            end += 1
            if not needle.startswith(seen):
                break
        if seen == needle:
            out.append((start, end))
            start = end
        else:
            start += 1
    return out


def regex(text, pattern, ignore_case):
    flags = re.IGNORECASE if ignore_case else 0
    return [m.span() for m in re.finditer(pattern, text, flags)]


def matches(text, pattern, *, use_regex=False, ignore_case=False):
    if use_regex:
        return regex(text, pattern, ignore_case)
    if ignore_case:
        return folded(text, pattern)
    return literal(text, pattern)


def hits(trees, pattern, *, use_regex=False, ignore_case=False, notes=True):
    """`(source, slide_index, slide_id, path, start, end, text)` over `trees`, one per source."""
    out = []
    for source, tree in enumerate(trees):
        for _, index, slide_id, path, text in paragraphs(tree, notes):
            for start, end in matches(
                text, pattern, use_regex=use_regex, ignore_case=ignore_case
            ):
                out.append((source, index, slide_id, path, start, end, text[start:end]))
    return out


def as_tuple(hit):
    return (
        hit.source,
        hit.slide_index,
        hit.slide_id,
        hit.path,
        hit.start,
        hit.end,
        hit.text,
    )
