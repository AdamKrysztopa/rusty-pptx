"""python-pptx documentation, Working with text: frame, paragraph and font snippets."""

from __future__ import annotations

import importlib


def main(pptx, out_dir, fixtures):
    Presentation = pptx.Presentation
    util = importlib.import_module(pptx.__name__ + ".util")
    Inches, Pt = util.Inches, util.Pt
    text_enum = importlib.import_module(pptx.__name__ + ".enum.text")
    MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN = (
        text_enum.MSO_ANCHOR,
        text_enum.MSO_AUTO_SIZE,
        text_enum.PP_ALIGN,
    )
    MSO_THEME_COLOR = importlib.import_module(
        pptx.__name__ + ".enum.dml"
    ).MSO_THEME_COLOR
    shape_enum = importlib.import_module(pptx.__name__ + ".enum.shapes")
    MSO_SHAPE = shape_enum.MSO_SHAPE

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    def new_shape(top):
        return slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE, Inches(1), Inches(top), Inches(6), Inches(1.5)
        )

    shape = new_shape(0.3)
    text_frame = shape.text_frame
    text_frame.text = "Spam, eggs, and spam"
    text_frame.margin_bottom = Inches(0.08)
    text_frame.margin_left = 0
    text_frame.vertical_anchor = MSO_ANCHOR.TOP
    text_frame.word_wrap = False
    text_frame.auto_size = MSO_AUTO_SIZE.SHAPE_TO_FIT_TEXT

    shape = new_shape(2.2)
    paragraph_strs = [
        "Egg, bacon, sausage and spam.",
        "Spam, bacon, sausage and spam.",
        "Spam, egg, spam, spam, bacon and spam.",
    ]

    text_frame = shape.text_frame
    text_frame.clear()

    p = text_frame.paragraphs[0]
    p.text = paragraph_strs[0]
    p.alignment = PP_ALIGN.LEFT

    for para_str in paragraph_strs[1:]:
        p = text_frame.add_paragraph()
        p.text = para_str
        p.alignment = PP_ALIGN.LEFT
        p.level = 1

    shape = new_shape(4.1)
    text_frame = shape.text_frame
    text_frame.clear()  # not necessary for newly-created shape

    p = text_frame.paragraphs[0]
    run = p.add_run()
    run.text = "Spam, eggs, and spam"

    font = run.font
    font.name = "Calibri"
    font.size = Pt(18)
    font.bold = True
    font.italic = None  # cause value to be inherited from theme
    font.color.theme_color = MSO_THEME_COLOR.ACCENT_1

    path = out_dir / "text_formatting.pptx"
    prs.save(str(path))
    return [path]
