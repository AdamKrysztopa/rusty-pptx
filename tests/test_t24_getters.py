"""The lazyproperty getters T24 binds have upstream's callable contract: `(self)`, the same name
and qualified name, a `self=` keyword, and the return annotation."""

from __future__ import annotations

import inspect
import io
import os
from importlib import import_module
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_media_lookup_resolves_the_method_before_reading_the_digest(library):
    media_parts = import_module(f"{library}.package")._MediaParts
    reads = []
    existing = object()

    class Parts(media_parts):
        @property
        def _find_by_sha1(self):
            reads.append("lookup")
            return lambda sha1: existing

    class Media:
        @property
        def sha1(self):
            reads.append("digest")
            return "abc"

    assert Parts(None).get_or_add_media_part(Media()) is existing
    assert reads == ["lookup", "digest"]


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("extra", [False, True])
def test_add_movie_unpacks_the_video_relationship_pair(monkeypatch, library, extra):
    prs = import_module(library).Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    part = slide.part
    add_media = part.get_or_add_video_media_part
    related = []

    def relationships(video):
        pair = add_media(video)
        related.extend(pair)
        return (*pair, "extra") if extra else iter(pair)

    monkeypatch.setattr(part, "get_or_add_video_media_part", relationships)
    if extra:
        with pytest.raises(
            ValueError, match=r"^too many values to unpack \(expected 2\)$"
        ):
            slide.shapes.add_movie(io.BytesIO(b"video"), 0, 0, 1, 1)
        assert len(related) == 2
        assert len(slide.shapes) == 0
    else:
        movie = slide.shapes.add_movie(io.BytesIO(b"video"), 0, 0, 1, 1)
        media_id, video_id = related
        qn = import_module(f"{library}.oxml.ns").qn
        (video,) = movie._element.iter(qn("a:videoFile"))
        (media,) = movie._element.iter(
            "{http://schemas.microsoft.com/office/powerpoint/2010/main}media"
        )
        assert video.get(qn("r:link")) == video_id
        assert media.get(qn("r:embed")) == media_id
        assert movie.shape_id == 2
        assert part.related_part(media_id) is part.related_part(video_id)
        assert len(slide.shapes) == 1


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_add_movie_resolves_the_image_method_before_constructing_the_poster(
    monkeypatch, library
):
    prs = import_module(library).Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    part = slide.part
    video = io.BytesIO(b"video")
    speaker = import_module(f"{library}.media").SPEAKER_IMAGE_BYTES
    add_image = type(part).get_or_add_image_part
    reads = []

    class RecordingStream(io.BytesIO):
        def __init__(self, data=b""):
            if data == speaker and "poster" not in reads:
                reads.append("poster")
            super().__init__(data)

    def resolve_image(current):
        reads.append("lookup")
        return add_image.__get__(current)

    monkeypatch.setattr(io, "BytesIO", RecordingStream)
    monkeypatch.setattr(type(part), "get_or_add_image_part", property(resolve_image))
    movie = slide.shapes.add_movie(video, 0, 0, 1, 1)
    assert movie.shape_id == 2
    assert reads == ["lookup", "poster"]


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_video_timing_resolves_the_method_before_reading_the_shape_id(library):
    cls = import_module(f"{library}.shapes.shapetree").SlideShapes
    reads = []

    class Timing:
        @property
        def add_video(self):
            reads.append("lookup")
            return lambda shape_id: reads.append(shape_id)

    class Picture:
        @property
        def shape_id(self):
            reads.append("shape_id")
            return 7

    slide = SimpleNamespace(get_or_add_childTnLst=Timing)
    shapes = cls(SimpleNamespace(xpath=lambda path: [slide]), None)
    shapes._add_video_timing(Picture())
    assert reads == ["lookup", "shape_id", 7]


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_add_ole_object_resolves_image_method_before_calculating_default_icon(
    monkeypatch, library
):
    prs = import_module(library).Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    part = slide.part
    add_image = type(part).get_or_add_image_part
    real_abspath = os.path.abspath
    reads = []

    def resolve_image(current):
        reads.append("lookup")
        return add_image.__get__(current)

    def abspath(path):
        if os.fspath(path).endswith("generic-icon.emf"):
            reads.append("icon")
        return real_abspath(path)

    monkeypatch.setattr(os.path, "abspath", abspath)
    monkeypatch.setattr(type(part), "get_or_add_image_part", property(resolve_image))
    frame = slide.shapes.add_ole_object(io.BytesIO(b"data"), "Example", 0, 0)
    assert frame.ole_format.prog_id == "Example"
    assert reads == ["lookup", "icon"]


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_ole_format_reads_the_graphic_frame_again_after_validation(
    monkeypatch, library
):
    graphfrm = import_module(f"{library}.shapes.graphfrm")

    class Frame(graphfrm.GraphicFrame):
        @property
        def _graphicFrame(self):
            self.reads += 1
            if self.reads == 1:
                return SimpleNamespace(has_oleobj=True, graphicData="first")
            return SimpleNamespace(graphicData="second")

        @_graphicFrame.setter
        def _graphicFrame(self, value):
            self.reads = 0

    frame = Frame(None, None)
    monkeypatch.setattr(
        graphfrm, "_OleFormat", lambda data, parent: (data, frame.reads)
    )
    assert frame.ole_format == ("second", 2)


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_notes_clone_resolves_the_method_before_getting_the_master(
    monkeypatch, library
):
    cls = import_module(f"{library}.parts.slide").NotesSlidePart
    reads = []

    class Notes:
        @property
        def clone_master_placeholders(self):
            reads.append("lookup")
            return lambda master: reads.append(master)

    class Master:
        @property
        def notes_master(self):
            reads.append("read master")
            return "master"

    notes_part = SimpleNamespace(notes_slide=Notes())
    package = SimpleNamespace(
        presentation_part=SimpleNamespace(notes_master_part=Master())
    )
    monkeypatch.setattr(
        cls, "_add_notes_slide_part", classmethod(lambda cls, *args: notes_part)
    )
    assert cls.new(package, None) is notes_part
    assert reads == ["lookup", "read master", "master"]


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_notes_theme_resolves_xml_part_before_requesting_the_name(monkeypatch, library):
    slide = import_module(f"{library}.parts.slide")
    opc = import_module(f"{library}.opc.package")

    def early(name, *_):
        return ("early", name)

    def late(name, *_):
        return ("late", name)

    def next_partname(template):
        assert template == "/ppt/theme/theme%d.xml"
        monkeypatch.setattr(slide, "XmlPart", late)
        return "/ppt/theme/theme7.xml"

    monkeypatch.setattr(slide, "XmlPart", early)
    monkeypatch.setattr(opc, "XmlPart", lambda name, *_: ("opc", name))
    package = SimpleNamespace(next_partname=next_partname)
    assert slide.NotesMasterPart._new_theme_part(package) == (
        "early",
        "/ppt/theme/theme7.xml",
    )


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_slide_parts_star_import_includes_xml_part(library, tmp_path):
    from runpy import run_path

    module = import_module(f"{library}.parts.slide")
    script = tmp_path / "star_import.py"
    script.write_text(f"from {library}.parts.slide import *\n", encoding="utf-8")
    namespace = run_path(str(script))
    assert namespace.get("XmlPart") is module.XmlPart


GETTERS = [
    ("media", "Video", "sha1"),
    ("parts.media", "MediaPart", "sha1"),
    ("package", "Package", "_media_parts"),
    ("shapes.picture", "Movie", "media_format"),
]


def fget(root, module, cls, name):
    mod = __import__(f"{root}.{module}", fromlist=[cls])
    return getattr(mod, cls).__dict__[name]._fget


@pytest.mark.parametrize(("module", "cls", "name"), GETTERS)
def test_the_getter_is_the_upstream_callable(module, cls, name):
    oracle = fget("pptx", module, cls, name)
    candidate = fget("rusty_pptx", module, cls, name)
    assert str(inspect.signature(candidate)) == str(inspect.signature(oracle))
    assert (candidate.__name__, candidate.__qualname__) == (
        oracle.__name__,
        oracle.__qualname__,
    )


def test_the_getters_take_self_by_keyword():
    for root in ("pptx", "rusty_pptx"):
        video = __import__(f"{root}.media", fromlist=["Video"]).Video(
            b"abc", "video/mp4", None
        )
        sha1 = fget(root, "media", "Video", "sha1")
        assert sha1(self=video) == "a9993e364706816aba3e25717850c26c9cd0d89d"
        assert sha1(video) == sha1(self=video)
