"""python-pptx documentation, Working with AutoShapes: rounded rectangle and theme-color fill."""

from __future__ import annotations

import importlib


def main(pptx, out_dir, fixtures):
    Presentation = pptx.Presentation
    Inches = importlib.import_module(pptx.__name__ + ".util").Inches
    MSO_SHAPE = importlib.import_module(pptx.__name__ + ".enum.shapes").MSO_SHAPE
    MSO_THEME_COLOR = importlib.import_module(
        pptx.__name__ + ".enum.dml"
    ).MSO_THEME_COLOR

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    shapes = slide.shapes
    left = top = width = height = Inches(1.0)
    shape = shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)

    shape.left = Inches(2.0)

    fill = shape.fill
    fill.solid()
    fill.fore_color.theme_color = MSO_THEME_COLOR.ACCENT_1
    fill.fore_color.brightness = -0.25

    path = out_dir / "autoshape_fill.pptx"
    prs.save(str(path))
    return [path]
