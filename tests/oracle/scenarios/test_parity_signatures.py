"""Signatures of the `Video` factories and of lazyproperty getters."""

import inspect
import io

from tests.oracle.harness import scenario
from tests.oracle.parity_kit import said


@scenario(owner="T30")
def scn_video_factory_signatures(m, out):
    video = m.imp("media").Video
    for name in ("from_blob", "from_path_or_file_like"):
        member = getattr(video, name)
        m.record(
            name,
            [
                str(inspect.signature(member)),
                type(vars(video)[name]).__name__,
                member.__name__,
                member.__qualname__,
                sorted(inspect.signature(member).parameters),
            ],
        )

    class Sub(video):
        pass

    made = Sub.from_blob(blob=b"1", mime_type="video/mp4")
    m.record("keywords", [type(made) is Sub, made.filename, made.ext])
    read = Sub.from_path_or_file_like(movie_file=io.BytesIO(b"2"), mime_type=None)
    m.record("stream", [type(read) is Sub, read.blob, read.content_type])
    for label, call in (
        ("none", lambda: video.from_blob()),
        ("many", lambda: video.from_blob(1, 2, 3, 4)),
        ("unknown", lambda: video.from_blob(b"1", None, other=1)),
        ("file", lambda: video.from_path_or_file_like()),
        ("twice", lambda: video.from_path_or_file_like("a", movie_file="b")),
    ):
        m.record(label, said(m, call))


LAZY = (
    ("dml.fill", "_GradFill", ("gradient_stops",)),
    ("dml.fill", "_PattFill", ("back_color", "fore_color")),
    ("dml.fill", "_SolidFill", ("fore_color",)),
    ("dml.fill", "_GradientStop", ("color",)),
    ("dml.line", "LineFormat", ("color", "fill")),
    ("slide", "_Background", ("fill",)),
)


@scenario(owner="T30")
def scn_lazyproperty_getter_signatures(m, out):
    for module, name, members in LAZY:
        cls = getattr(m.imp(module), name)
        for member in members:
            getter = vars(cls)[member]._fget
            m.record(
                f"{name}.{member}",
                [
                    str(inspect.signature(getter)),
                    getter.__name__,
                    getter.__qualname__,
                    said(m, lambda g=getter: g()),
                    said(m, lambda g=getter: g(1, 2)),
                    said(m, lambda g=getter: g(self=None)),
                ],
            )
