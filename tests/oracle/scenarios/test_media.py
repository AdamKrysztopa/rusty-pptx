"""`pptx.media.Video`: the value object, its extension and file name rules for every kind of
mime type and file name, building from a blob, a path and a stream (the calls made on the
stream), and the errors each wrong input gives."""

import atexit
import io
import os
import pathlib
import shutil
import tempfile

from tests.oracle.harness import scenario

# ruff: noqa: PLR0124
# (`v == v` is the equality scenario)


def traced(blob):
    log = []

    class Trace(io.BytesIO):
        def read(self, *a):
            log.append(("read", a))
            return super().read(*a)

        def seek(self, *a):
            log.append(("seek", a))
            return super().seek(*a)

        def tell(self, *a):
            log.append(("tell", a))
            return super().tell(*a)

    return Trace(blob), log


def scratch(**blobs):
    base = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, base, ignore_errors=True)
    paths = {"dir": base}
    for name, blob in blobs.items():
        paths[name] = os.path.join(base, name)
        with open(paths[name], "wb") as f:
            f.write(blob)
    return paths


@scenario
def scn_video_value_object(m, out):
    media = m.imp("media")
    Video = media.Video
    v = Video.from_blob(b"abc", "video/mp4")
    m.record(
        "video",
        [
            v.blob,
            v.content_type,
            v.ext,
            v.filename,
            v.sha1,
            v.sha1 is v.sha1,
            sorted(vars(v)),
        ],
    )
    m.record(
        "class", [Video.__module__.split(".")[-1], [c.__name__ for c in Video.__mro__]]
    )
    m.record(
        "hash and equality by identity",
        [v == v, v == Video(b"abc", "video/mp4", None), v in {v}],
    )
    for mime, name in (
        ("video/unknown", None),
        ("video/x-msvideo", None),
        ("video/quicktime", None),
        ("video/x-ms-asf", None),
        ("video/avi", None),
        ("video/mpeg", None),
        ("video/msvideo", None),
        ("application/x-shockwave-flash", None),
        ("video/x-ms-wmv", None),
        ("video/mp4", None),
        ("audio/mpeg", None),
        (None, None),
        (7, None),
        ("video/mp4", "a.b.c"),
        ("video/mp4", "noext"),
        ("video/mp4", ".hidden"),
        ("video/mp4", ""),
        ("video/mp4", "dir.d/file"),
        ("video/mp4", "dir.d\\file"),
        ("video/mp4", "clip.final.MOV"),
        ("video/mp4", "trailing."),
        ("video/mp4", "a..b"),
        ("video/mp4", "..hidden.mp4"),
        (None, "x.WMV"),
    ):
        w = Video(b"", mime, name)
        m.record(f"ext {mime!r} {name!r}", [w.ext, w.filename])
    m.attempt("unhashable mime", lambda: Video(b"", [], None).ext)
    m.attempt("unhashable mime filename", lambda: Video(b"", [], None).filename)
    m.attempt("int filename", lambda: Video(b"", "video/mp4", 5).ext)
    m.attempt("bytes filename", lambda: Video(b"", "video/mp4", b"a.mp4").ext)
    m.attempt("int filename name", lambda: Video(b"", "video/mp4", 5).filename)
    m.attempt("str blob sha1", lambda: Video("s", "x", None).sha1)
    m.attempt("none blob sha1", lambda: Video(None, "x", None).sha1)
    m.record("bytearray blob sha1", Video(bytearray(b"abc"), "x", None).sha1)
    m.record("from_blob default filename", Video.from_blob(b"x", "video/mp4").filename)
    m.record("from_blob with filename", Video.from_blob(b"x", "video/mp4", "n.mov").ext)
    for attr in ("blob", "content_type", "ext", "filename", "sha1"):
        m.attempt(f"assign {attr}", setattr, v, attr, 1)
    m.attempt("delete blob", delattr, v, "blob")
    m.attempt("no arguments", Video)
    m.attempt("two arguments", Video, b"", "x")
    m.attempt("from_blob no arguments", Video.from_blob)
    sub = type("Sub", (Video,), {})
    s = sub.from_blob(b"abc", "video/mp4", "q.mp4")
    m.record("subclass classmethod", [type(s).__name__, s.ext, s.filename])


@scenario
def scn_video_from_path_or_stream(m, out):
    Video = m.imp("media").Video
    stream, log = traced(b"MOVIEBYTES")
    v = Video.from_path_or_file_like(stream, "video/mp4")
    m.record("stream calls", [list(log), v.blob, v.filename, v.ext, v.content_type])
    paths = scratch(**{"clip.final.MOV": b"PATHMOVIE", "plain": b"P"})
    p = Video.from_path_or_file_like(paths["clip.final.MOV"], "video/quicktime")
    m.record("path", [p.blob, p.filename, p.ext, p.content_type, p.sha1])
    q = Video.from_path_or_file_like(paths["plain"], None)
    m.record("path without extension", [q.blob, q.filename, q.ext, q.content_type])
    m.attempt(
        "missing path",
        Video.from_path_or_file_like,
        "/nonexistent/nope.mp4",
        "video/mp4",
    )
    m.attempt("directory", Video.from_path_or_file_like, "/", "video/mp4")
    m.attempt(
        "pathlib path",
        Video.from_path_or_file_like,
        pathlib.Path(paths["clip.final.MOV"]),
        "video/mp4",
    )
    m.attempt(
        "string stream",
        lambda: Video.from_path_or_file_like(io.StringIO("x"), "video/mp4").sha1,
    )
    m.attempt("bytes object", Video.from_path_or_file_like, b"abc", "video/mp4")
    m.attempt("none", Video.from_path_or_file_like, None, "video/mp4")
    m.attempt("missing argument", Video.from_path_or_file_like, stream)
    m.attempt(
        "keywords",
        lambda: (
            Video.from_path_or_file_like(
                movie_file=io.BytesIO(b"k"), mime_type="video/mp4"
            ).blob
        ),
    )

    class Raising(io.BytesIO):
        def read(self, *a):
            raise RuntimeError("no read")

    m.attempt(
        "raising stream", Video.from_path_or_file_like, Raising(b"x"), "video/mp4"
    )

    class NoRead:
        pass

    m.attempt(
        "object without read", Video.from_path_or_file_like, NoRead(), "video/mp4"
    )
    sub = type("Sub", (Video,), {})
    s = sub.from_path_or_file_like(io.BytesIO(b"S"), "video/mp4")
    m.record("subclass", [type(s).__name__, s.blob])
