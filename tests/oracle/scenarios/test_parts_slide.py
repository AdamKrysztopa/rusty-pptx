"""`pptx.parts.slide`: slide, slide layout and slide master parts."""

import io

from tests.oracle.harness import scenario

SLIDES = "sld-slides.pptx"
MASTERS = "prs-slide-masters.pptx"
SLIDE = "sld-slide.pptx"


def part_facts(part):
    return [
        type(part).__name__,
        str(part.partname),
        part.content_type,
        [c.__name__ for c in type(part).__mro__],
    ]


@scenario
def scn_slide_part_access(m, out):
    prs = m.root.Presentation(m.fixture(SLIDE))
    for idx, slide in enumerate(prs.slides):
        part = slide.part
        m.record(f"slide part {idx}", part_facts(part))
        m.record(f"slide part {idx} name", part.name)
        m.record(f"slide part {idx} slide_id", part.slide_id)
        m.record(f"slide part {idx} slide is cached", part.slide is part.slide)
        m.record(f"slide part {idx} slide is the slide", part.slide is slide)
        m.record(f"slide part {idx} layout", part.slide_layout.name)
        m.record(
            f"slide part {idx} layout cached", part.slide_layout is part.slide_layout
        )
        m.record(
            f"slide part {idx} layout part",
            part.slide_layout.part
            is part.part_related_by(
                m.imp("opc.constants").RELATIONSHIP_TYPE.SLIDE_LAYOUT
            ),
        )
    for idx, layout in enumerate(prs.slide_layouts):
        part = layout.part
        m.record(f"layout part {idx}", part_facts(part))
        m.record(f"layout part {idx} name", part.name)
        m.record(f"layout part {idx} layout", part.slide_layout is layout)
        m.record(f"layout part {idx} master", part.slide_master is prs.slide_master)
    master_part = prs.slide_master.part
    m.record("master part", part_facts(master_part))
    m.record("master part name", master_part.name)
    m.record("master part master", master_part.slide_master is prs.slide_master)
    rid_by_layout = {
        str(rel.target_part.partname): rid
        for rid, rel in master_part.rels.items()
        if rel.reltype.endswith("/slideLayout")
    }
    for name, rid in sorted(rid_by_layout.items()):
        m.record(
            f"related_slide_layout {name}",
            [rid, master_part.related_slide_layout(rid).name],
        )
    m.attempt(
        "related_slide_layout missing",
        lambda: master_part.related_slide_layout("rId999"),
    )
    m.attempt(
        "related_slide_layout of the theme",
        lambda: master_part.related_slide_layout(
            next(
                r
                for r, rel in master_part.rels.items()
                if rel.reltype.endswith("/theme")
            )
        ),
    )
    m.attempt(
        "related_slide_layout None", lambda: master_part.related_slide_layout(None)
    )
    m.attempt(
        "related_slide_layout no args", lambda: master_part.related_slide_layout()
    )


@scenario
def scn_slide_part_names(m, out):
    prs = m.root.Presentation(m.fixture(SLIDE))
    for part in (
        prs.slides[0].part,
        prs.slides[1].part,
        prs.slide_layouts[0].part,
        prs.slide_layouts[1].part,
        prs.slide_master.part,
    ):
        m.record(f"name {part.partname}", part.name)
    slide = prs.slides[0]
    slide.name = "Changed through the slide"
    m.record("part name follows", slide.part.name)
    m.attempt("name is read-only", lambda: setattr(slide.part, "name", "x"))


@scenario
def scn_slide_part_new(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    parts = m.imp("parts.slide")
    packuri = m.imp("opc.packuri")
    package = prs.part.package
    layout_part = prs.slide_layouts[0].part
    new = parts.SlidePart.new(
        packuri.PackURI("/ppt/slides/slide9.xml"), package, layout_part
    )
    m.record("new part", part_facts(new))
    m.record("new part xml", new.blob.decode())
    m.record(
        "new part rels",
        sorted(
            [r, rel.reltype.rsplit("/", 1)[1], str(rel.target_part.partname)]
            for r, rel in new.rels.items()
        ),
    )
    m.record(
        "new slide", [type(new.slide).__name__, new.slide.name, new.slide_layout.name]
    )
    m.attempt("slide_id of an unrelated part", lambda: new.slide_id)
    m.attempt(
        "new with string layout",
        parts.SlidePart.new,
        packuri.PackURI("/ppt/slides/slide9.xml"),
        package,
        "x",
    )
    m.attempt("new no args", parts.SlidePart.new)
    m.record("sibling content type", new.content_type)


@scenario
def scn_slide_part_types_on_open(m, out):
    for deck in (SLIDES, MASTERS, SLIDE):
        prs = m.root.Presentation(m.fixture(deck))
        kinds = sorted(
            [str(p.partname), type(p).__name__]
            for p in prs.part.package.iter_parts()
            if "/slide" in str(p.partname)
        )
        m.record(f"{deck} part types", kinds)
        m.record(
            f"{deck} masters", [part_facts(master.part) for master in prs.slide_masters]
        )


def rels_of(part):
    return [
        [r.rId, r.reltype.rsplit("/", 1)[1], str(r.target_part.partname)]
        for r in part.rels.values()
    ]


def blank_slide(m):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    return prs, slide, slide.part


@scenario
def scn_video_media_part_rids(m, out):
    Video = m.imp("media").Video
    prs, _slide, part = blank_slide(m)
    video = Video.from_blob(b"MOVIEBYTES", "video/unknown")
    pair = part.get_or_add_video_media_part(video)
    m.record("pair", [pair, type(pair).__name__, rels_of(part)])
    media = part.related_part(pair[0])
    m.record(
        "media part",
        [type(media).__name__, str(media.partname), media.content_type, media.sha1[:8]],
    )
    m.record(
        "one part for both rels",
        part.related_part(pair[0]) is part.related_part(pair[1]),
    )
    again = part.get_or_add_video_media_part(
        Video.from_blob(b"MOVIEBYTES", "video/mp4")
    )
    m.record("same bytes other mime reuses everything", [again, rels_of(part)])
    other = part.get_or_add_video_media_part(
        Video.from_blob(b"OTHERBYTES", "video/x-ms-wmv")
    )
    m.record("other bytes", [other, rels_of(part)])
    slide2 = prs.slides.add_slide(prs.slide_layouts[6])
    shared = slide2.part.get_or_add_video_media_part(
        Video.from_blob(b"MOVIEBYTES", "video/mp4")
    )
    m.record(
        "another slide shares the part",
        [shared, slide2.part.related_part(shared[0]) is media, rels_of(slide2.part)],
    )
    sub = type("SubVideo", (Video,), {"sha1": property(lambda self: "f" * 40)})
    m.record(
        "a subclass hash",
        [
            part.get_or_add_video_media_part(sub(b"x", "video/mp4", None)),
            rels_of(part)[-2:],
        ],
    )
    m.attempt("not a video", part.get_or_add_video_media_part, object())
    m.attempt("none", part.get_or_add_video_media_part, None)
    m.attempt("no argument", part.get_or_add_video_media_part)
    m.attempt("keyword", lambda: part.get_or_add_video_media_part(video=video))
    m.record("rels after failures", rels_of(part))
    m.record(
        "slide part is not a layout part",
        [hasattr(prs.slide_layouts[0].part, "get_or_add_video_media_part")],
    )


@scenario
def scn_embedded_ole_part_reltypes(m, out):
    PROG_ID = m.imp("enum.shapes").PROG_ID
    _prs, _slide, part = blank_slide(m)
    log = []

    class Trace(io.BytesIO):
        def read(self, *a):
            log.append(("read", a))
            return super().read(*a)

        def seek(self, *a):
            log.append(("seek", a))
            return super().seek(*a)

    for member in (PROG_ID.DOCX, PROG_ID.PPTX, PROG_ID.XLSX):
        del log[:]
        rid = part.add_embedded_ole_object_part(
            member, Trace(b"Z" + member.name.encode())
        )
        m.record(f"member {member.name}", [rid, list(log), rels_of(part)[-1]])
    m.record(
        "str progId",
        [
            part.add_embedded_ole_object_part("Foo.Bar.18", io.BytesIO(b"B")),
            rels_of(part)[-1],
        ],
    )
    m.record(
        "int progId",
        [part.add_embedded_ole_object_part(42, io.BytesIO(b"C")), rels_of(part)[-1]],
    )
    m.record(
        "none progId",
        [part.add_embedded_ole_object_part(None, io.BytesIO(b"D")), rels_of(part)[-1]],
    )
    m.record(
        "same bytes twice",
        [
            part.add_embedded_ole_object_part(PROG_ID.XLSX, io.BytesIO(b"ZXLSX")),
            rels_of(part)[-2:],
        ],
    )
    m.record(
        "parts are plain or package parts",
        [type(part.related_part(r)).__name__ for r in ("rId2", "rId3", "rId4", "rId5")],
    )

    class NoSeek:
        seek = None

        def read(self):
            return b"NS"

    m.record(
        "seek is None",
        [
            part.add_embedded_ole_object_part("x", NoSeek()),
            part.related_part("rId9").blob,
        ],
    )
    m.attempt("no seek attribute", part.add_embedded_ole_object_part, "x", object())
    m.attempt(
        "missing path",
        part.add_embedded_ole_object_part,
        PROG_ID.XLSX,
        "/nonexistent/x.xlsx",
    )
    m.attempt("directory", part.add_embedded_ole_object_part, PROG_ID.XLSX, "/")
    # the text stream case is a strict xfail in tests/test_ole_text_stream.py
    m.attempt("no argument", part.add_embedded_ole_object_part, PROG_ID.XLSX)
    m.record("rels after failures", rels_of(part))
