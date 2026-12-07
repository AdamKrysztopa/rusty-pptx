"""Helpers the edit tests share: the compatible edit, package splicing and what a FAST deck says."""

from __future__ import annotations

import io
import pathlib
import zipfile

from tests.oracle.canon.compare import compare


def members(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {i.filename: z.read(i) for i in z.infolist()}


def names(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.namelist()


def compat_save(src: pathlib.Path, edit=None) -> tuple[bytes, object]:
    """`src` through the compatible `Presentation`, with `edit(prs)` applied, and its result."""
    import rusty_pptx

    prs = rusty_pptx.Presentation(str(src))
    result = edit(prs) if edit else None
    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue(), result


def changed_between(a: bytes, b: bytes) -> list[str]:
    ma, mb = members(a), members(b)
    return sorted(k for k in set(ma) | set(mb) if ma.get(k) != mb.get(k))


def spliced(original: bytes, edited: bytes, which: list[str]) -> bytes:
    """`original` with the members in `which` replaced by their bytes in `edited`; members that
    `edited` does not have are appended."""
    new = members(edited)
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(original)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        done = set()
        for info in src.infolist():
            body = new[info.filename] if info.filename in which else src.read(info)
            dst.writestr(info, body)
            done.add(info.filename)
        for name in which:
            if name not in done:
                dst.writestr(name, new[name])
    return out.getvalue()


def untouched_exactly(source: bytes, output: bytes, changed: list[str]) -> None:
    """Every member that did not change is there in the source's order with the same bytes."""
    before = [n for n in names(source)]
    after = names(output)
    assert after[: len(before)] == before, "member order or names changed"
    a, b = members(source), members(output)
    for name in before:
        if name not in changed:
            assert a[name] == b[name], f"{name} changed"


def strict_diffs(
    fast_bytes: bytes, compat_edited: bytes, control: bytes, source: bytes
):
    """Strict package diffs between the FAST output and the compatible one, with the compatible
    side's serializer churn taken out: only members the edit changed come from the compatible
    save, the rest are the source's."""
    changed = changed_between(control, compat_edited)
    return compare(fast_bytes, spliced(source, compat_edited, changed)), changed


def paragraphs(deck):
    """(slide index, where, text, run texts) of every paragraph a FAST deck holds."""

    def frame(index, where, tf):
        if tf is None:
            return
        for p, paragraph in enumerate(tf.paragraphs):
            yield index, (*where, p), paragraph.text, [r.text for r in paragraph.runs]

    def shapes(index, where, items):
        for i, shape in enumerate(items):
            here = (*where, i)
            yield from frame(index, here, shape.text_frame)
            if shape.table is not None:
                for r, row in enumerate(shape.table.rows):
                    for c, cell in enumerate(row.cells):
                        yield from frame(index, (*here, r, c), cell.text_frame)
            yield from shapes(index, here, shape.shapes)

    for slide in deck.slides:
        yield from shapes(slide.index, (), slide.shapes)
        if slide.notes is not None:
            yield from frame(slide.index, ("notes",), slide.notes.text_frame)
