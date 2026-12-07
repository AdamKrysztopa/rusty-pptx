import importlib
import subprocess
import sys
from types import SimpleNamespace

import pptx
import pytest
import rusty_pptx


class Sizes:
    def __init__(self, calls):
        self.calls = calls

    def __iter__(self):
        self.calls.append("iter")
        return iter((4, 2))

    def __len__(self):
        self.calls.append("len")
        return 2


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
@pytest.mark.parametrize("expected", [777, 889])
def test_clone_placeholder_reads_overridden_shape_id(library, expected):
    module = importlib.import_module(f"{library.__name__}.shapes.shapetree")

    class FormattedId(int):
        def __format__(self, spec):
            return "889"

    class CustomShapes(module.SlideShapes):
        @property
        def _next_shape_id(self):
            return 777 if expected == 777 else FormattedId(777)

    prs = library.Presentation()
    layout = prs.slide_layouts[0]
    slide = prs.slides.add_slide(layout)
    shapes = CustomShapes(slide.shapes._spTree, slide)
    shapes.clone_placeholder(layout.placeholders[0])

    assert shapes[-1].shape_id == expected


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_fill_cropping_uses_star_argument_length_hint(library):
    module = importlib.import_module(f"{library.__name__}.oxml.xmlchemy")
    calls = []

    assert (
        module.OxmlElement("p:pic")._fill_cropping((4, 2), Sizes(calls)) == (0.0,) * 4
    )
    assert calls == ["iter", "len"]


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_freeform_start_path_uses_star_argument_length_hint(library):
    prs = library.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    builder = slide.shapes.build_freeform()
    calls = []
    builder._local_to_shape = lambda x, y: Sizes(calls)
    path = SimpleNamespace(add_moveTo=lambda *xy: calls.append(xy))

    assert builder._start_path(SimpleNamespace(add_path=lambda **kw: path)) is path
    assert calls == ["iter", "len", (4, 2)]


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
@pytest.mark.parametrize(("member", "expected"), [("shape_offset_x", 2), ("_dx", 0)])
def test_freeform_resolves_close_again_between_operations(
    library, member, expected, monkeypatch
):
    module = importlib.import_module(f"{library.__name__}.shapes.freeform")
    close = module._Close
    reads = []

    class ReplacementClose:
        x = -9

    class Rebind:
        @property
        def __class__(self):
            reads.append("class")
            monkeypatch.setattr(module, "_Close", ReplacementClose)
            return close

    prs = library.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    builder = slide.shapes.build_freeform(2, 3)
    builder._drawing_operations.extend([Rebind(), ReplacementClose()])

    assert getattr(builder, member) == expected
    assert reads == ["class"]


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("operation", ["crop", "freeform"])
def test_starred_shape_calls_work_when_runtime_compilation_is_disabled(
    library, operation
):
    script = """
import importlib
import sys
from types import SimpleNamespace

root = importlib.import_module(sys.argv[1])
xml = importlib.import_module(sys.argv[1] + ".oxml.xmlchemy")
picture = xml.OxmlElement("p:pic")
assert picture._fill_cropping((4, 2), (4, 2)) == (0.0,) * 4
prs = root.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[0])
builder = slide.shapes.build_freeform()
builder._local_to_shape = lambda x, y: [4, 2]
points = []
path = SimpleNamespace(add_moveTo=lambda *xy: points.append(xy))

def audit(event, args):
    if event == "compile":
        raise RuntimeError("runtime compilation")

sys.addaudithook(audit)
if sys.argv[2] == "crop":
    assert picture._fill_cropping([4, 2], [4, 2]) == (0.0,) * 4
else:
    assert builder._start_path(SimpleNamespace(add_path=lambda **kw: path)) is path
    assert points == [(4, 2)]
"""
    done = subprocess.run(
        [sys.executable, "-I", "-c", script, library, operation],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
