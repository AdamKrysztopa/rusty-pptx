"""Template decks for the fill tests and the benchmark, generated through the compatible API."""

from __future__ import annotations

import hashlib
import pathlib

CATEGORIES = ["Q1", "Q2", "Q3"]


def build(path: pathlib.Path, *, slides: int = 4) -> pathlib.Path:
    """A deck with text slots, notes, a header/prototype/footer table and a category chart.

    The slots are in the first four slides; `slides` above four adds untouched slides, each
    with a text box that holds no placeholder."""
    import rusty_pptx
    from rusty_pptx.chart.data import CategoryChartData
    from rusty_pptx.enum.chart import XL_CHART_TYPE
    from rusty_pptx.util import Inches

    prs = rusty_pptx.Presentation()
    blank = prs.slide_layouts[6]
    box = (Inches(1), Inches(1), Inches(6), Inches(1))

    first = prs.slides.add_slide(blank)
    tf = first.shapes.add_textbox(*box).text_frame
    p = tf.paragraphs[0]
    for text, bold, italic in (
        ("Hello {{na", True, None),
        ("me}}, welcome to ", None, True),
        ("{{company}}", None, None),
    ):
        run = p.add_run()
        run.text = text
        run.font.bold = bold
        run.font.italic = italic
    p = tf.add_paragraph()
    p.add_run().text = r"literal \{{name}} and \\{{name}} and {{ spaced }}"
    p = tf.add_paragraph()
    run = p.add_run()
    run.text = "see {{url}}"
    run.hyperlink.address = "https://example.com/start"
    p = tf.add_paragraph()
    p.add_run().text = "a {{missing_one}} b"
    group = first.shapes.add_group_shape()
    group.shapes.add_textbox(*box).text_frame.text = "grouped {{name}}"
    first.notes_slide.notes_text_frame.text = "Notes for {{name}}\nsecond {{company}}"

    second = prs.slides.add_slide(blank)
    shape = second.shapes.add_table(4, 2, Inches(1), Inches(1), Inches(6), Inches(2))
    table = shape.table
    cells = [
        ("Item", "Amount"),
        ("{{#items}}\n{{title}}", "{{amount}} {{currency}}"),
        ("Footer {{name}}", "total {{total}}"),
        ("{{#more}}\n{{title}}", "{{amount}}"),
    ]
    for r, (a, b) in enumerate(cells):
        table.cell(r, 0).text = a
        table.cell(r, 1).text = b

    third = prs.slides.add_slide(blank)
    data = CategoryChartData()
    data.categories = ["a", "b"]
    data.add_series("old", (1, 2))
    frame = third.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        Inches(1),
        Inches(1),
        Inches(6),
        Inches(4),
        data,
    )
    frame.name = "{{@sales}}"

    fourth = prs.slides.add_slide(blank)
    fourth.shapes.add_textbox(*box).text_frame.text = "an untouched slide"
    for n in range(slides - 4):
        extra = prs.slides.add_slide(blank)
        extra.shapes.add_textbox(*box).text_frame.text = f"untouched slide {n + 5}"
    prs.save(str(path))
    return path


def sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
