"""`Package.get_or_add_image_part`, `next_image_partname` and `_ImageParts`: SHA-1 dedupe across
file names and streams, partname allocation with gaps, skipped relationship kinds, failure states,
save and reopen."""

import atexit
import io
import os
import shutil
import tempfile
import zipfile

from tests.oracle import images
from tests.oracle.harness import scenario

DECK = "minimal.pptx"


def deck(m):
    prs = m.root.Presentation(m.fixture(DECK))
    return prs, prs.part.package, prs.part


def rt(m):
    return m.imp("opc.constants").RELATIONSHIP_TYPE


def files(m, **blobs):
    base = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, base, ignore_errors=True)
    paths = {}
    for name, blob in blobs.items():
        paths[name] = os.path.join(base, name)
        with open(paths[name], "wb") as f:
            f.write(blob)
    return paths


def describe(part):
    return [
        type(part).__name__,
        str(part.partname),
        part.content_type,
        part.desc,
        part.sha1,
    ]


def image_parts(pkg):
    return [describe(p) for p in pkg._image_parts]


@scenario
def scn_dedupe_same_bytes_different_names(m, out):
    prs, pkg, pres = deck(m)
    RT = rt(m)
    png = images.png(5, 3, phys=(3780, 3780, 1))
    jpg = images.jpeg(8, 6)
    paths = files(m, **{"a.png": png, "b.png": png, "copy of a.PNG": png, "c.jpg": jpg})
    first = pkg.get_or_add_image_part(paths["a.png"])
    m.record("first", describe(first))
    m.record(
        "unrelated parts are not found",
        pkg.get_or_add_image_part(paths["a.png"]) is first,
    )
    m.record("rId", pres.relate_to(first, RT.IMAGE))
    same = pkg.get_or_add_image_part(paths["b.png"])
    m.record("same bytes other name", [same is first, describe(same)])
    stream = pkg.get_or_add_image_part(io.BytesIO(png))
    m.record("stream", [stream is first, describe(stream)])
    spaced = pkg.get_or_add_image_part(paths["copy of a.PNG"])
    m.record("name with space and capitals", [spaced is first])
    second = pkg.get_or_add_image_part(paths["c.jpg"])
    m.record("second", describe(second))
    m.record("second rId", pres.relate_to(second, RT.IMAGE))
    third = pkg.get_or_add_image_part(io.BytesIO(images.png(2, 2)))
    m.record("third from a stream", describe(third))
    m.record("third rId", pres.relate_to(third, RT.IMAGE))
    m.record("image parts", image_parts(pkg))
    m.record(
        "rels to images",
        [
            [r.rId, str(r.target_part.partname)]
            for r in pres.rels.values()
            if r.reltype == RT.IMAGE
        ],
    )
    again = pkg.get_or_add_image_part(paths["c.jpg"])
    m.record("again", [again is second])
    path = os.path.join(out, "dedupe.pptx")
    prs.save(path)
    with zipfile.ZipFile(path) as z:
        m.record("members", sorted(n for n in z.namelist() if "media" in n))
        ct = z.read("[Content_Types].xml").decode()
        m.record(
            "content types",
            sorted(
                __import__("re").findall(
                    r'<Default Extension="(\w+)" ContentType="([^"]+)"', ct
                )
            ),
        )
    reopened = m.root.Presentation(path)
    rpkg = reopened.part.package
    m.record("reopened image parts", image_parts(rpkg))
    hit = rpkg.get_or_add_image_part(io.BytesIO(png))
    m.record("reopened dedupe", [describe(hit), hit is next(iter(rpkg._image_parts))])
    m.record(
        "reopened descr of a new one",
        describe(rpkg.get_or_add_image_part(io.BytesIO(images.gif()))),
    )
    m.record("reopened count after add", len(list(rpkg._image_parts)))


@scenario
def scn_image_part_naming_with_gaps(m, out):
    _prs, pkg, pres = deck(m)
    RT = rt(m)
    pkguri = m.imp("opc.packuri")
    package = m.imp("opc.package")
    Part = package.Part
    for ext in ("png", "jpg", "tiff", "x", ""):
        m.attempt(f"empty package {ext!r}", pkg.next_image_partname, ext)
    parts = {}
    for name in (
        "image1.png",
        "image3.png",
        "image4.jpg",
        "image12.gif",
        "imagefoo.png",
        "image.png",
        "image0.png",
        "image007.png",
        "image2x.png",
        "IMAGE5.png",
    ):
        part = Part(
            pkguri.PackURI(f"/ppt/media/{name}"), "image/png", pkg, b"x" + name.encode()
        )
        parts[name] = part
        m.record(f"relate {name}", pres.relate_to(part, RT.IMAGE))
        m.record(
            f"next after {name}",
            [str(pkg.next_image_partname("png")), str(pkg.next_image_partname("jpg"))],
        )
    other = Part(pkguri.PackURI("/ppt/slides/image2.png"), "image/png", pkg, b"o")
    pres.relate_to(other, RT.IMAGE)
    m.record(
        "a part outside /ppt/media/image is not counted",
        str(pkg.next_image_partname("png")),
    )
    for ext in ("PNG", "tar.gz", "a b", ".png", "p/n"):
        got = m.attempt(f"ext {ext!r}", pkg.next_image_partname, ext)
        if got is not None:
            m.record(f"ext {ext!r} type", [type(got).__name__, got.ext, got.idx])
    m.attempt("no argument", pkg.next_image_partname)
    m.attempt("none ext", pkg.next_image_partname, None)
    m.attempt("int ext", pkg.next_image_partname, 5)
    m.attempt("keyword", pkg.next_image_partname, ext="gif")
    for i in (1, 2, 3, 4, 5, 6, 8, 10, 11, 12, 13):
        name = f"image{i}.png"
        if name not in parts:
            part = Part(pkguri.PackURI(f"/ppt/media/{name}"), "image/png", pkg, b"y")
            pres.relate_to(part, RT.IMAGE)
            m.record(f"fill {name}", str(pkg.next_image_partname("png")))
    m.record(
        "parts via get_or_add skip used names",
        describe(pkg.get_or_add_image_part(io.BytesIO(images.bmp(4, 4)))),
    )


@scenario
def scn_image_parts_skip_unsupported_and_external(m, out):
    _prs, pkg, pres = deck(m)
    RT = rt(m)
    pkguri = m.imp("opc.packuri")
    package = m.imp("opc.package")
    pi = m.imp("parts.image")
    png = images.png(4, 4)
    plain = package.Part(
        pkguri.PackURI("/ppt/media/image1.svg"), "image/svg+xml", pkg, b"<svg/>"
    )
    pres.relate_to(plain, RT.IMAGE)
    ext = pres.relate_to("http://example.com/x.png", RT.IMAGE, is_external=True)
    m.record("external rId", ext)
    real = pi.ImagePart(pkguri.PackURI("/ppt/media/image2.png"), "image/png", pkg, png)
    m.record("related as image", pres.relate_to(real, RT.IMAGE))
    m.record("related again", pres.relate_to(real, RT.IMAGE))
    wrong = pi.ImagePart(
        pkguri.PackURI("/ppt/media/image3.png"), "image/png", pkg, images.png(9, 9)
    )
    m.record("related as something else", pres.relate_to(wrong, RT.HYPERLINK))
    from_package = pi.ImagePart(
        pkguri.PackURI("/ppt/media/image4.gif"), "image/gif", pkg, images.gif()
    )
    m.record("package level rel", pkg.relate_to(from_package, RT.IMAGE))
    m.record(
        "one part from two sources",
        [pkg.relate_to(real, RT.IMAGE), pres.relate_to(real, RT.IMAGE)],
    )
    m.record("iterated", image_parts_safe(pkg))
    m.record("identity", [p is q for p, q in zip(pkg._image_parts, pkg._image_parts)])
    m.record("count", len(list(pkg._image_parts)))
    m.record(
        "dedupe finds the real part", pkg.get_or_add_image_part(io.BytesIO(png)) is real
    )
    m.record(
        "not the wrong-reltype part",
        pkg.get_or_add_image_part(io.BytesIO(images.png(9, 9))) is not wrong,
    )
    m.record(
        "package level part found",
        pkg.get_or_add_image_part(io.BytesIO(images.gif())) is from_package,
    )
    m.record("next partname", str(pkg.next_image_partname("png")))
    sub = type("NoSha", (package.Part,), {})
    odd = sub(pkguri.PackURI("/ppt/media/image9.png"), "image/png", pkg, png)
    pres.relate_to(odd, RT.IMAGE)
    m.record(
        "a related part without sha1 is skipped",
        pkg.get_or_add_image_part(io.BytesIO(png)) is real,
    )
    m.record(
        "hasattr sha1 on plain parts",
        [hasattr(plain, "sha1"), hasattr(odd, "sha1"), hasattr(real, "sha1")],
    )


def image_parts_safe(pkg):
    return [[type(p).__name__, str(p.partname)] for p in pkg._image_parts]


@scenario
def scn_image_parts_object(m, out):
    _prs, pkg, pres = deck(m)
    parts = pkg._image_parts
    m.record("cached", [parts is pkg._image_parts, "_image_parts" in vars(pkg)])
    m.record("class", [type(parts).__name__, [c.__name__ for c in type(parts).__mro__]])
    m.record("empty iteration", [list(parts), iter(parts) is not None])
    m.attempt("assign", setattr, pkg, "_image_parts", 1)
    m.record("len not supported", m.attempt("len", len, parts))
    m.record(
        "package attribute", m.attempt("_package", getattr, parts, "_package") is pkg
    )
    cls = type(parts)
    other = cls(pkg)
    m.record("new instance iterates", list(other))
    m.attempt("construct without package", cls)
    m.attempt("find missing hash", parts._find_by_sha1, "0" * 40)
    first = pkg.get_or_add_image_part(io.BytesIO(images.png()))
    pres.relate_to(first, rt(m).IMAGE)
    m.record("find by hash", parts._find_by_sha1(first.sha1) is first)
    m.record("find wrong hash", parts._find_by_sha1("0" * 40))
    m.record(
        "get_or_add on _ImageParts",
        parts.get_or_add_image_part(io.BytesIO(images.png())) is first,
    )
    m.record(
        "Package methods",
        [callable(pkg.get_or_add_image_part), callable(pkg.next_image_partname)],
    )
    m.record("Package mro", [c.__name__ for c in type(pkg).__mro__])


@scenario
def scn_get_or_add_image_part_failures(m, out):
    prs, pkg, pres = deck(m)
    RT = rt(m)
    before = [str(p.partname) for p in pkg.iter_parts()]
    for name, blob in (
        ("empty", b""),
        ("text", b"not an image"),
        ("ppm", images.ppm()),
        ("ico", images.ico()),
        ("truncated png", images.png()[:20]),
        ("svg", b"<svg/>"),
    ):
        m.attempt(f"{name} stream", pkg.get_or_add_image_part, io.BytesIO(blob))
        m.record(
            f"{name} parts unchanged",
            [str(p.partname) for p in pkg.iter_parts()] == before,
        )
    paths = files(m, **{"bad.png": b"text", "empty.jpg": b""})
    m.attempt("bad file", pkg.get_or_add_image_part, paths["bad.png"])
    m.attempt("empty file", pkg.get_or_add_image_part, paths["empty.jpg"])
    m.attempt("missing file", pkg.get_or_add_image_part, "no-such-dir/missing.png")
    m.attempt("none", pkg.get_or_add_image_part, None)
    m.attempt("no argument", pkg.get_or_add_image_part)
    m.attempt("keyword", pkg.get_or_add_image_part, image_file=io.BytesIO(images.png()))
    m.attempt("bytes", pkg.get_or_add_image_part, images.png())
    m.record(
        "state after failures", [str(p.partname) for p in pkg.iter_parts()] == before
    )
    ok = pkg.get_or_add_image_part(io.BytesIO(images.png(2, 3)))
    m.record("still works", describe(ok))
    m.record("not yet related", [str(p.partname) for p in pkg.iter_parts()] == before)
    pres.relate_to(ok, RT.IMAGE)
    m.record("related", [str(p.partname) for p in pkg.iter_parts()])
    odd = pkg.get_or_add_image_part(io.BytesIO(images.bmp(1, 1)))
    m.record("unsupported only fails at ext", describe(odd))
    path = os.path.join(out, "failures.pptx")
    prs.save(path)
    with zipfile.ZipFile(path) as z:
        m.record("saved media", sorted(n for n in z.namelist() if "media" in n))


@scenario
def scn_image_parts_iteration_is_incremental(m, out):
    prs, pkg, _pres = deck(m)
    RT = rt(m)
    pkguri = m.imp("opc.packuri")
    pi = m.imp("parts.image")
    a = pi.ImagePart(pkguri.PackURI("/ppt/media/image1.png"), "image/png", pkg, b"a")
    pkg.relate_to(a, RT.IMAGE)
    it = iter(pkg._image_parts)
    m.record("type", type(it).__name__)
    m.record("first", str(next(it).partname))
    b = pi.ImagePart(pkguri.PackURI("/ppt/media/image2.png"), "image/png", pkg, b"b")
    a.relate_to(b, RT.IMAGE)
    m.record("rest sees the later relationship", [str(p.partname) for p in it])
    m.record("exhausted", [list(it), m.attempt("next", next, it)])
    late = iter(pkg._image_parts)
    c = pi.ImagePart(pkguri.PackURI("/ppt/media/image3.png"), "image/png", pkg, b"c")
    b.relate_to(c, RT.IMAGE)
    m.record(
        "a walk starts when the first item is asked for",
        [str(p.partname) for p in late],
    )
    again = iter(pkg._image_parts)
    pkg.relate_to(c, RT.IMAGE)
    m.record(
        "one part from two paths is yielded once", [str(p.partname) for p in again]
    )
    m.record(
        "sha1 lookup goes through the same walk",
        pkg._image_parts._find_by_sha1(c.sha1) is c,
    )
    path = os.path.join(out, "incremental.pptx")
    prs.save(path)


@scenario
def scn_media_partnames(m, out):
    _prs, pkg, pres = deck(m)
    RT = rt(m)
    pkguri = m.imp("opc.packuri")
    package = m.imp("opc.package")
    Part = package.Part
    for ext in ("mp4", "vid", "", "x"):
        m.record(f"empty package {ext!r}", str(pkg.next_media_partname(ext)))
    got = pkg.next_media_partname("mp4")
    m.record("type", [type(got).__name__, got.ext, got.idx])
    parts = {}
    for name in (
        "media1.vid",
        "media3.vid",
        "media4.mp4",
        "media12.avi",
        "media007.mov",
    ):
        part = Part(
            pkguri.PackURI(f"/ppt/media/{name}"),
            "video/unknown",
            pkg,
            b"x" + name.encode(),
        )
        parts[name] = part
        m.record(f"relate {name}", pres.relate_to(part, RT.MEDIA))
        m.record(
            f"next after {name}",
            [str(pkg.next_media_partname("mp4")), str(pkg.next_media_partname("avi"))],
        )
    other = Part(pkguri.PackURI("/ppt/slides/media2.vid"), "video/unknown", pkg, b"o")
    pres.relate_to(other, RT.MEDIA)
    m.record(
        "a part outside /ppt/media/media is not counted",
        str(pkg.next_media_partname("vid")),
    )
    m.record("images are not media", str(pkg.next_image_partname("png")))
    m.record("ext 5", str(pkg.next_media_partname(5)))
    m.record("ext None", str(pkg.next_media_partname(None)))
    m.record("ext tuple", m.attempt("ext tuple", pkg.next_media_partname, ("a", "b")))
    m.record("ext list", str(pkg.next_media_partname(["a"])))
    m.attempt("no argument", pkg.next_media_partname)
    m.attempt("keyword", lambda: str(pkg.next_media_partname(ext="mkv")))
    m.attempt("two arguments", pkg.next_media_partname, "a", "b")
    index_less = Part(
        pkguri.PackURI("/ppt/media/media.vid"), "video/unknown", pkg, b"i"
    )
    m.record("relate index-less", pres.relate_to(index_less, RT.VIDEO))
    m.attempt("index-less partname", pkg.next_media_partname, "vid")
    m.attempt(
        "index-less through get_or_add",
        pkg.get_or_add_media_part,
        m.imp("media").Video.from_blob(b"new", "video/mp4"),
    )
    m.attempt("the same state again", pkg.next_media_partname, "vid")


@scenario
def scn_get_or_add_media_part_dedupe(m, out):
    prs, pkg, pres = deck(m)
    RT = rt(m)
    Video = m.imp("media").Video
    media_parts = m.imp("parts.media")
    first = pkg.get_or_add_media_part(Video.from_blob(b"MOVIEBYTES", "video/mp4"))
    m.record("first", describe_media(first))
    m.record(
        "unrelated twice is a new part",
        [
            pkg.get_or_add_media_part(Video.from_blob(b"MOVIEBYTES", "video/mp4"))
            is first,
            str(
                pkg.get_or_add_media_part(
                    Video.from_blob(b"MOVIEBYTES", "video/mp4")
                ).partname
            ),
        ],
    )
    m.record("rIds", [pres.relate_to(first, RT.MEDIA), pres.relate_to(first, RT.VIDEO)])
    same = pkg.get_or_add_media_part(Video.from_blob(b"MOVIEBYTES", "video/x-ms-wmv"))
    m.record("same bytes other mime", [same is first, describe_media(same)])
    m.record(
        "same bytes no mime",
        pkg.get_or_add_media_part(Video.from_blob(b"MOVIEBYTES", None)) is first,
    )
    m.record(
        "same bytes other file name",
        pkg.get_or_add_media_part(Video.from_blob(b"MOVIEBYTES", "x/y", "q.mov"))
        is first,
    )
    second = pkg.get_or_add_media_part(Video.from_blob(b"OTHER", "video/x-ms-wmv"))
    m.record("other bytes", describe_media(second))
    m.record("related as video only", pres.relate_to(second, RT.VIDEO))
    m.record(
        "a media part reached by a video rel is found",
        pkg.get_or_add_media_part(Video.from_blob(b"OTHER", "video/avi")) is second,
    )
    m.record(
        "a part reached by an image rel is not",
        pkg.get_or_add_media_part(Video.from_blob(b"IMG", "video/avi")) is not first,
    )
    imaged = media_parts.MediaPart.new(pkg, Video.from_blob(b"VIA-IMAGE", "video/mp4"))
    pres.relate_to(imaged, RT.IMAGE)
    again = pkg.get_or_add_media_part(Video.from_blob(b"VIA-IMAGE", "video/mp4"))
    m.record(
        "image rel not searched",
        [again is imaged, str(again.partname), str(imaged.partname)],
    )
    ext = pres.relate_to("http://example.com/clip.mp4", RT.VIDEO, is_external=True)
    m.record("external rId", ext)
    m.record(
        "iterated", [[type(p).__name__, str(p.partname)] for p in pkg._media_parts]
    )
    m.record(
        "cached",
        [pkg._media_parts is pkg._media_parts, type(pkg._media_parts).__name__],
    )
    m.record(
        "get_or_add on _MediaParts",
        pkg._media_parts.get_or_add_media_part(Video.from_blob(b"OTHER", "x"))
        is second,
    )
    m.record(
        "find by hash",
        [
            pkg._media_parts._find_by_sha1(second.sha1) is second,
            pkg._media_parts._find_by_sha1("0" * 40),
        ],
    )
    odd = package_part(m, "/ppt/media/media9.mp3", "audio/mpeg", pkg, b"AUDIO")
    odd_r_id = pres.relate_to(odd, RT.MEDIA)
    m.record("odd rId", odd_r_id)
    m.attempt(
        "a related part without sha1",
        pkg.get_or_add_media_part,
        Video.from_blob(b"NEW-AFTER-ODD", "video/mp4"),
    )
    m.attempt(
        "a related part without sha1 by hash", pkg._media_parts._find_by_sha1, "0" * 40
    )
    m.attempt("not a video", pkg.get_or_add_media_part, object())
    m.attempt("no argument", pkg.get_or_add_media_part)
    pres.drop_rel(odd_r_id)
    path = os.path.join(out, "media-dedupe.pptx")
    prs.save(path)
    with zipfile.ZipFile(path) as z:
        m.record("members", sorted(n for n in z.namelist() if "media" in n))
        ct = z.read("[Content_Types].xml").decode()
        m.record(
            "content types",
            sorted(
                __import__("re").findall(
                    r'<(?:Default Extension|Override PartName)="([^"]+)" ContentType="(video[^"]+)"',
                    ct,
                )
            ),
        )
    reopened = m.root.Presentation(path)
    rpkg = reopened.part.package
    m.record(
        "reopened media parts",
        [
            [type(p).__name__, str(p.partname), p.content_type, p.sha1]
            for p in rpkg._media_parts
        ],
    )
    hit = rpkg.get_or_add_media_part(Video.from_blob(b"MOVIEBYTES", "video/avi"))
    m.record(
        "reopened dedupe", [str(hit.partname), hit is next(iter(rpkg._media_parts))]
    )
    m.record(
        "reopened new",
        describe_media(
            rpkg.get_or_add_media_part(Video.from_blob(b"BRAND-NEW", "video/mpeg"))
        ),
    )


def describe_media(part):
    return [type(part).__name__, str(part.partname), part.content_type, part.sha1]


def package_part(m, name, content_type, pkg, blob):
    package = m.imp("opc.package")
    return package.Part(m.imp("opc.packuri").PackURI(name), content_type, pkg, blob)


@scenario(owner="T24")
def scn_media_parts_iteration_is_a_lazy_named_generator(m, out):
    media = m.imp("package")._MediaParts

    class Pkg:
        def __init__(self, label):
            self.label = label

        def iter_rels(self):
            log.append(self.label)
            return iter(())

    log = []
    holder = media(Pkg("old"))
    gen = iter(holder)
    m.record("nothing runs before the first item", [log, type(gen).__name__])
    holder._package = Pkg("new")
    m.record("the package read is the one at the first item", [list(gen), log])
    m.record("names", [gen.__name__, gen.__qualname__])
    m.record("exhausted stays exhausted", [list(gen), next(iter(gen), "stop"), log])
    m.attempt("next after exhaustion", next, gen)
    missing = media(Pkg("x"))
    del missing._package
    gen2 = iter(missing)
    m.record("iter does not read the package", type(gen2).__name__)
    m.attempt("the first item fails", next, gen2)
    m.attempt("and then the generator is done", next, gen2)
    closing = iter(media(Pkg("c")))
    m.record("close before start", [closing.close(), log[-1:]])
    m.attempt("next after close", next, closing)
    boom = type(
        "Boom", (), {"iter_rels": lambda self: (_ for _ in ()).throw(KeyError("boom"))}
    )()
    failing = iter(media(boom))
    m.attempt("an error from iter_rels", next, failing)
    m.attempt("then StopIteration", next, failing)
    m.record("re-entry", m.attempt("send", iter(media(Pkg("s"))).send, None))
    m.record("two iterators are independent", [iter(holder) is not iter(holder)])
