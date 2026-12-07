"""Decks for the edit tests, generated through the compatible API and a few raw XML rewrites for
what the API cannot say: fields, duplicate shape ids and a layout carrying the search token."""

from __future__ import annotations

import io
import pathlib
import re
import zipfile

TOKEN = "tok"

FIELD = (
    '<a:fld id="{B5A4D7AA-0000-4000-8000-000000000001}" type="slidenum">'
    "<a:rPr/><a:t>tok</a:t></a:fld>"
)


def rewrite(data: bytes, edits: dict) -> bytes:
    """`data` as a package with the members named in `edits` replaced by `edit(old_bytes)`."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            body = src.read(info.filename)
            if info.filename in edits:
                body = edits[info.filename](body)
            dst.writestr(info, body)
    return out.getvalue()


def _fields(xml: bytes) -> bytes:
    text = xml.decode("utf-8")
    pattern = re.compile(r"<a:r>(?:<a:rPr[^>]*/>)?<a:t>@@FLD@@</a:t></a:r>")
    assert pattern.search(text), "the field marker run is missing"
    return pattern.sub(FIELD, text).encode("utf-8")


def _duplicate_ids(xml: bytes) -> bytes:
    text = xml.decode("utf-8")
    seen = [0]

    def same(m):
        seen[0] += 1
        return f'{m.group(1)}id="77"{m.group(3)}' if seen[0] > 1 else m.group(0)

    return re.sub(r'(<p:cNvPr )id="(\d+)"( name="[^"]*")', same, text).encode("utf-8")


def _rotate_slide_list(xml: bytes) -> bytes:
    """The first slide moves to the end of `p:sldIdLst`; the part names stay as they are."""
    text = xml.decode("utf-8")
    entries = re.findall(r"<p:sldId [^>]*/>", text)
    assert len(entries) >= 2
    rotated = "".join([*entries[1:], entries[0]])
    return text.replace("".join(entries), rotated, 1).encode("utf-8")


def _layout_token(xml: bytes) -> bytes:
    text = xml.decode("utf-8")
    box = (
        '<p:sp><p:nvSpPr><p:cNvPr id="90" name="LayoutText"/><p:cNvSpPr txBox="1"/><p:nvPr/>'
        "</p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:p><a:r><a:t>tok in the layout</a:t></a:r>"
        "</a:p></p:txBody></p:sp>"
    )
    assert "</p:spTree>" in text
    return text.replace("</p:spTree>", box + "</p:spTree>", 1).encode("utf-8")


def build(path: pathlib.Path, *, reorder: bool = False) -> pathlib.Path:
    """A deck with every shape of text the edit visits. With `reorder` the slide list is
    reordered, so the stored part names are not in slide order."""
    import rusty_pptx
    from rusty_pptx.util import Inches

    prs = rusty_pptx.Presentation()
    blank = prs.slide_layouts[6]
    box = (Inches(1), Inches(1), Inches(4), Inches(1))

    first = prs.slides.add_slide(blank)
    tf = first.shapes.add_textbox(*box).text_frame
    p = tf.paragraphs[0]
    for text, bold, italic in (
        ("ab", True, None),
        ("cd", None, True),
        (" tok ", None, None),
    ):
        run = p.add_run()
        run.text = text
        run.font.bold = bold
        run.font.italic = italic
    p = tf.add_paragraph()
    run = p.add_run()
    run.text = "link tok"
    run.hyperlink.address = "https://example.com/tok"
    run = p.add_run()
    run.text = " tail"
    p = tf.add_paragraph()
    p.add_run().text = "to"
    p.add_line_break()
    p.add_run().text = "k tok"
    p = tf.add_paragraph()
    p.add_run().text = "@@FLD@@"
    p.add_run().text = "tok CAFÉ café Straße STRASSE 𝄞 <&> end"
    group = first.shapes.add_group_shape()
    inner = group.shapes.add_group_shape()
    inner.shapes.add_textbox(*box).text_frame.text = "nested tok"
    group.shapes.add_textbox(*box).text_frame.text = "group tok"
    table = first.shapes.add_table(3, 3, *box).table
    for r in range(3):
        for c in range(3):
            table.cell(r, c).text = f"cell {r}{c} tok"
    table.cell(0, 0).merge(table.cell(0, 1))
    table.cell(0, 1).text_frame.text = "spanned tok"
    first.notes_slide.notes_text_frame.text = "notes tok one\nnotes tok two"

    second = prs.slides.add_slide(blank)
    second.shapes.add_textbox(*box).text_frame.text = "second slide: no tok here? tok"

    third = prs.slides.add_slide(blank)
    third.shapes.add_textbox(*box).text_frame.text = "third slide tok"
    notes = third.notes_slide
    body = next(s for s in notes.placeholders if s.placeholder_format.type == 2)
    body._element.getparent().remove(body._element)

    buffer = io.BytesIO()
    prs.save(buffer)
    names = {
        "ppt/slides/slide1.xml": lambda d: _duplicate_ids(_fields(d)),
        "ppt/slideLayouts/slideLayout7.xml": _layout_token,
    }
    if reorder:
        names["ppt/presentation.xml"] = _rotate_slide_list
    data = rewrite(buffer.getvalue(), names)
    path.write_bytes(data)
    return path


CR = "@CR@"


def build_text(path: pathlib.Path, *paragraphs: str) -> pathlib.Path:
    """A one-slide deck with a text box of one run per paragraph. A `\\r` in a paragraph is stored
    as the character reference `&#13;`, which the API cannot write."""
    import rusty_pptx
    from rusty_pptx.util import Inches

    prs = rusty_pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    frame = slide.shapes.add_textbox(
        Inches(1), Inches(1), Inches(4), Inches(1)
    ).text_frame
    for index, text in enumerate(paragraphs):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.add_run().text = text.replace("\r", CR)
    buffer = io.BytesIO()
    prs.save(buffer)
    data = rewrite(
        buffer.getvalue(),
        {"ppt/slides/slide1.xml": lambda d: d.replace(CR.encode(), b"&#13;")},
    )
    path.write_bytes(data)
    return path
