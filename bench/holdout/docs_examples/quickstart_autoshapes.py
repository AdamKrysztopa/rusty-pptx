"""python-pptx documentation, Getting Started: add_shape() example."""

from __future__ import annotations

import importlib


def main(pptx, out_dir, fixtures):
    Presentation = pptx.Presentation
    MSO_SHAPE = importlib.import_module(pptx.__name__ + ".enum.shapes").MSO_SHAPE
    Inches = importlib.import_module(pptx.__name__ + ".util").Inches

    prs = Presentation()
    title_only_slide_layout = prs.slide_layouts[5]
    slide = prs.slides.add_slide(title_only_slide_layout)
    shapes = slide.shapes

    shapes.title.text = "Adding an AutoShape"

    left = Inches(0.93)  # 0.93" centers this overall set of shapes
    top = Inches(3.0)
    width = Inches(1.75)
    height = Inches(1.0)

    shape = shapes.add_shape(MSO_SHAPE.PENTAGON, left, top, width, height)
    shape.text = "Step 1"

    left = left + width - Inches(0.4)
    width = Inches(2.0)  # chevrons need more width for visual balance

    for n in range(2, 6):
        shape = shapes.add_shape(MSO_SHAPE.CHEVRON, left, top, width, height)
        shape.text = "Step %d" % n
        left = left + width - Inches(0.4)

    path = out_dir / "quickstart_autoshapes.pptx"
    prs.save(str(path))
    return [path]
