"""python-pptx documentation, Getting Started: Hello World example."""

from __future__ import annotations


def main(pptx, out_dir, fixtures):
    Presentation = pptx.Presentation

    prs = Presentation()
    title_slide_layout = prs.slide_layouts[0]
    slide = prs.slides.add_slide(title_slide_layout)
    title = slide.shapes.title
    subtitle = slide.placeholders[1]

    title.text = "Hello, World!"
    subtitle.text = "python-pptx was here!"

    path = out_dir / "quickstart_hello.pptx"
    prs.save(str(path))
    return [path]
