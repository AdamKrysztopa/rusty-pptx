"""The cycles media and OLE objects form with their holders are found and freed by the collector.

Each case runs in its own process on python-pptx 1.0.2 and on rusty_pptx, because a crash in a
traversal kills the interpreter."""

from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

CORPUS = pathlib.Path(__file__).resolve().parent / "corpus" / "upstream"

CASES = {
    "package_and_media_parts": """
    prs = mod("api").Presentation()
    pkg = prs.part.package
    parts = pkg._media_parts
    assert parts is pkg._media_parts and parts._package is pkg
    refs = [weakref.ref(parts), weakref.ref(pkg), weakref.ref(prs)]
    del parts, pkg, prs
""",
    "movie_and_media_format": """
    prs = mod("api").Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    movie = slide.shapes.add_movie(io.BytesIO(b"x" * 10), 0, 0, 1, 1)
    media_format = movie.media_format
    assert media_format is movie.media_format and media_format._parent is movie
    refs = [weakref.ref(media_format), weakref.ref(movie), weakref.ref(prs)]
    del media_format, movie, slide, prs
""",
    "ole_format_and_parent": """
    prs = mod("api").Presentation(OLE)
    frame = next(s for s in prs.slides[0].shapes if type(s).__name__ == "GraphicFrame")
    ole = frame.ole_format
    parent = frame._parent
    parent.keep = ole
    assert ole._parent is parent
    refs = [weakref.ref(ole), weakref.ref(parent), weakref.ref(prs)]
    del ole, parent, frame, prs
""",
    "video_subclass_holding_its_package": """
    prs = mod("api").Presentation()
    pkg = prs.part.package
    class V(mod("media").Video):
        pass
    video = V(b"x", "video/mp4", None)
    video.package = pkg
    pkg.keep = video
    part = pkg.get_or_add_media_part(video)
    assert video.sha1 is video.sha1
    refs = [weakref.ref(video), weakref.ref(pkg), weakref.ref(part)]
    del video, pkg, part, prs
""",
}


@pytest.mark.parametrize("root", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("name", sorted(CASES))
def test_the_cycle_is_collected(root, name):
    code = f"""
import gc, importlib, io, weakref
OLE = {str(CORPUS / "shp-access-ole-object.pptx")!r}
def mod(name):
    return importlib.import_module({root!r} + "." + name)
for _ in range(15):
{CASES[name]}
    gc.collect()
    assert all(r() is None for r in refs), "an object outlived its last reference"
print("ok")
"""
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr[-1500:]
