"""`pptx.parts.media.MediaPart`: construction from a `Video`, the SHA1 of its bytes, the content
types the part factory gives it, and how a saved deck reopens."""

import io
import os

from tests.oracle.harness import scenario

DECK = "minimal.pptx"
MEDIA_TYPES = (
    "video/x-ms-asf",
    "video/avi",
    "video/quicktime",
    "video/mp4",
    "video/mpeg",
    "video/msvideo",
    "application/x-shockwave-flash",
    "video/unknown",
    "video/x-ms-wmv",
    "video/x-msvideo",
)


def facts(part):
    return [
        type(part).__name__,
        str(part.partname),
        type(part.partname).__name__,
        part.content_type,
        part.blob,
        part.sha1,
    ]


@scenario
def scn_media_part_new_and_sha1(m, out):
    prs = m.root.Presentation(m.fixture(DECK))
    pkg = prs.part.package
    RT = m.imp("opc.constants").RELATIONSHIP_TYPE
    parts = m.imp("parts.media")
    Video = m.imp("media").Video
    MediaPart = parts.MediaPart
    m.record("class", [c.__name__ for c in MediaPart.__mro__])
    part = MediaPart.new(pkg, Video.from_blob(b"MEDIA", "video/mp4"))
    m.record("new", facts(part))
    m.record("sha1 is cached", [part.sha1 is part.sha1, "sha1" in vars(part)])
    m.record("an unrelated part is not counted", str(pkg.next_media_partname("mp4")))
    m.record("rId", prs.part.relate_to(part, RT.MEDIA))
    m.record("next after related", str(pkg.next_media_partname("avi")))
    second = MediaPart.new(pkg, Video.from_blob(b"OTHER", "video/x-ms-wmv", "x.mov"))
    m.record("second named from the file name", facts(second))
    nameless = MediaPart.new(pkg, Video.from_blob(b"N", None))
    m.record(
        "no mime type",
        [type(nameless).__name__, nameless.content_type, str(nameless.partname)],
    )
    direct = MediaPart(pkg.next_media_partname("vid"), "video/unknown", pkg, b"DIRECT")
    m.record("direct construction", facts(direct))
    m.attempt("new without media", MediaPart.new, pkg)
    m.attempt("new with a non-video", MediaPart.new, pkg, object())
    m.attempt(
        "new with a bad package",
        MediaPart.new,
        object(),
        Video.from_blob(b"x", "video/mp4"),
    )
    m.attempt(
        "new by keyword",
        lambda: facts(
            MediaPart.new(package=pkg, media=Video.from_blob(b"K", "video/mpeg"))
        ),
    )
    sub = type("Sub", (MediaPart,), {})
    m.record(
        "subclass new", type(sub.new(pkg, Video.from_blob(b"S", "video/mp4"))).__name__
    )
    m.attempt("assign sha1", setattr, part, "sha1", "x")
    factory = m.imp("opc.package").PartFactory
    m.record(
        "part factory",
        [[ct, factory.part_type_for[ct].__name__] for ct in MEDIA_TYPES],
    )
    path = os.path.join(out, "media-part.pptx")
    prs.save(path)
    reopened = m.root.Presentation(path)
    related = [
        (rId, facts(rel.target_part))
        for rId, rel in reopened.part.rels.items()
        if rel.reltype == RT.MEDIA
    ]
    m.record("reopened", related)
    found = reopened.part.package.get_or_add_media_part(
        Video.from_blob(b"MEDIA", "video/avi")
    )
    m.record(
        "reopened is found by bytes",
        [found is reopened.part.related_part(related[0][0])],
    )


@scenario(owner="T24")
def scn_part_without_content_type(m, out):
    prs = m.root.Presentation(m.fixture(DECK))
    pkg = prs.part.package
    RT = m.imp("opc.constants").RELATIONSHIP_TYPE
    package = m.imp("opc.package")
    uri = m.imp("opc.packuri").PackURI
    sink = io.BytesIO()
    prs.save(sink)
    m.record("a deck saves", len(sink.getvalue()) > 1000)
    typed = package.Part(uri("/ppt/media/media1.vid"), "video/unknown", pkg, b"T")
    m.record("typed rId", prs.part.relate_to(typed, RT.MEDIA))
    bare = package.Part(uri("/ppt/media/media2.vid"), None, pkg, b"N")
    m.record("local content type", [bare.content_type, bare._content_type])
    r_id = prs.part.relate_to(bare, RT.MEDIA)
    m.record("related", [r_id, bare.content_type, str(bare.partname), bare.blob])
    related = prs.part.related_part(r_id)
    m.record(
        "read back", [related is bare, related.content_type, related._content_type]
    )
    m.record("other parts keep theirs", [typed.content_type, prs.part.content_type])
    m.record("next name counts it", str(pkg.next_media_partname("vid")))
    m.attempt("save", prs.save, io.BytesIO())
    m.attempt("save again", prs.save, io.BytesIO())
    m.record(
        "still readable",
        [
            bare.content_type,
            bare.blob,
            [type(p).__name__ for p in pkg.iter_parts()][:2],
        ],
    )
    prs.part.drop_rel(r_id)
    after = io.BytesIO()
    prs.save(after)
    m.record("saves without it", len(after.getvalue()) > 1000)
