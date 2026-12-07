"""`pptx.shapes.picture`: `_BasePicture` (cropping, outline), `Picture` (masking shape, image, shape
type), `add_picture` on slide and group shape trees, and the image methods of the slide part."""

# ruff: noqa: B023, BLE001, PLC3002, PLR0124, S112
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

import atexit
import io
import os
import shutil
import tempfile

from tests.oracle import images
from tests.oracle.harness import scenario

PICTURE_DECK = "shp-picture.pptx"
GROUP_DECK = "shp-groupshape.pptx"
BLANK = "sld-blank.pptx"


def describe(shape):
    return [type(shape), shape.name, shape.shape_id, shape.shape_type]


def basics(shape):
    return [type(shape), shape.name, shape.shape_id]


def geometry(shape):
    return [shape.left, shape.top, shape.width, shape.height]


def crops(pic):
    return [pic.crop_left, pic.crop_top, pic.crop_right, pic.crop_bottom]


def image_facts(image):
    return [
        image.ext,
        image.content_type,
        image.size,
        image.dpi,
        image.sha1,
        image.filename,
    ]


def files(**blobs):
    base = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, base, ignore_errors=True)
    paths = {}
    for name, blob in blobs.items():
        paths[name] = os.path.join(base, name)
        with open(paths[name], "wb") as f:
            f.write(blob)
    return paths


def blank_slide(m):
    prs = m.root.Presentation(m.fixture(BLANK))
    return prs, prs.slides[0]


def pictures(prs):
    found = []
    for i, slide in enumerate(prs.slides):
        for j, shape in enumerate(slide.shapes):
            if type(shape).__name__ == "Picture":
                found.append((f"slide {i} shape {j}", shape))
    return found


IMAGE_MAKERS = {
    "png": lambda: images.png(30, 20, phys=(3780, 3780, 1)),
    "png-tall": lambda: images.png(10, 40),
    "jpeg": lambda: images.jpeg(16, 12),
    "bmp": lambda: images.bmp(8, 6, ppm=(2835, 2835)),
    "gif": lambda: images.gif(6, 9),
    "tiff": lambda: images.tiff(12, 7, dpi=(150, 150)),
    "wmf": lambda: images.wmf(100, 50),
}

SIZES = (
    (None, None),
    (1000000, None),
    (None, 500000),
    (2000000, 700000),
    (0, None),
    (None, 0),
    (1, 1),
)


@scenario
def scn_add_picture_each_format_and_size_combo(m, out):
    prs, slide = blank_slide(m)
    paths = files(
        **{f"{k}.{k.split('-')[0]}": make() for k, make in IMAGE_MAKERS.items()}
    )
    placed = []
    for label, make in IMAGE_MAKERS.items():
        path = paths[f"{label}.{label.split('-')[0]}"]
        for width, height in SIZES:
            for how in ("path", "stream"):
                source = path if how == "path" else io.BytesIO(make())
                key = f"{label} {width} {height} {how}"
                got = m.attempt(
                    key,
                    lambda s=source, w=width, h=height: (
                        lambda p: [
                            describe(p),
                            geometry(p),
                            crops(p),
                            p.auto_shape_type,
                            image_facts(p.image),
                            p.image.filename,
                        ]
                    )(slide.shapes.add_picture(s, 11, 22, w, h)),
                )
                placed.append(got)
    m.record("shape count", len(slide.shapes))
    m.record(
        "rels", sorted(r.reltype.rpartition("/")[2] for r in slide.part.rels.values())
    )
    m.record(
        "image parts",
        len(
            [
                p
                for p in slide.part.package.iter_parts()
                if p.partname.startswith("/ppt/media")
            ]
        ),
    )
    m.record("names and ids", [(s.name, s.shape_id) for s in slide.shapes])
    prs.save(f"{out}/add-picture-combos.pptx")
    m.record(
        "reopened",
        [
            describe(s) + geometry(s)
            for s in m.root.Presentation(f"{out}/add-picture-combos.pptx")
            .slides[0]
            .shapes
        ],
    )


@scenario
def scn_add_picture_arguments_and_failures(m, out):
    prs, slide = blank_slide(m)
    png = images.png(30, 20)
    paths = files(**{"a.png": png, "junk.png": b"not an image", "empty.png": b""})
    shapes = slide.shapes
    m.attempt("no arguments", shapes.add_picture)
    m.attempt(
        "add from part arity", shapes._add_pic_from_image_part, 1, 2, 3, 4, 5, 6, 7
    )
    m.attempt("add from part few", shapes._add_pic_from_image_part, 1)
    m.attempt("one argument", shapes.add_picture, paths["a.png"])
    m.attempt("three", lambda: describe(shapes.add_picture(paths["a.png"], 1, 2)))
    m.attempt(
        "keywords",
        lambda: geometry(
            shapes.add_picture(
                image_file=paths["a.png"], left=1, top=2, width=300, height=None
            )
        ),
    )
    m.attempt("bad keyword", shapes.add_picture, paths["a.png"], 1, 2, depth=3)
    m.attempt("too many", shapes.add_picture, paths["a.png"], 1, 2, 3, 4, 5)
    m.attempt("duplicate", shapes.add_picture, paths["a.png"], 1, 2, left=1)
    base = os.path.dirname(paths["a.png"])
    for label, target in (
        ("missing file", paths["a.png"] + ".none"),
        ("directory", base),
    ):
        try:
            shapes.add_picture(target, 1, 2)
        except Exception as exc:
            m.record(label, [type(exc), str(exc).replace(base, "<tmp>")])
        else:
            m.record(label, "no error")
    m.attempt("not an image", shapes.add_picture, paths["junk.png"], 1, 2)
    m.attempt("empty file", shapes.add_picture, paths["empty.png"], 1, 2)
    m.attempt("none", shapes.add_picture, None, 1, 2)
    m.attempt("number", shapes.add_picture, 5, 1, 2)
    m.attempt("bytes", shapes.add_picture, png, 1, 2)
    m.attempt("closed stream", lambda: shapes.add_picture(io.BytesIO(), 1, 2))
    for label, args in (
        ("float position", (1.5, 2.5, None, None)),
        ("string position", ("1", 2, None, None)),
        ("none position", (None, None, None, None)),
        ("float size", (1, 2, 100.5, None)),
        ("string width", (1, 2, "100", None)),
        ("negative size", (1, 2, -100, -50)),
        ("huge", (10**12, 10**12, 10**12, None)),
        ("bool", (True, False, True, None)),
    ):
        m.attempt(
            label,
            lambda a=args: (lambda p: geometry(p))(
                shapes.add_picture(paths["a.png"], *a)
            ),
        )
    m.record("state after failures", [(s.name, s.shape_id) for s in shapes])
    m.record(
        "rels", sorted(r.reltype.rpartition("/")[2] for r in slide.part.rels.values())
    )
    prs.save(f"{out}/add-picture-failures.pptx")


@scenario
def scn_add_picture_to_group_and_after_other_shapes(m, out):
    prs = m.root.Presentation(m.fixture(GROUP_DECK))
    slide = prs.slides[0]
    group = next(s for s in slide.shapes if type(s).__name__ == "GroupShape")
    before = geometry(group)
    png = images.png(30, 20)
    pic = group.shapes.add_picture(io.BytesIO(png), 0, 0, 5000000, None)
    m.record("group picture", [describe(pic), geometry(pic), crops(pic)])
    m.record("group extents", [before, geometry(group)])
    far = group.shapes.add_picture(
        io.BytesIO(images.jpeg(8, 8)), 9000000, 9000000, 100, 100
    )
    m.record("far picture", [describe(far), geometry(far), geometry(group)])
    top = slide.shapes.add_picture(io.BytesIO(png), 1, 1)
    m.record("slide picture ids", [(s.name, s.shape_id) for s in slide.shapes])
    m.record("group members", [(s.name, s.shape_id, type(s)) for s in group.shapes])
    m.record("same image part", top.image.sha1 == pic.image.sha1)
    m.record(
        "image parts",
        sorted(
            str(p.partname)
            for p in prs.part.package.iter_parts()
            if p.partname.startswith("/ppt/media")
        ),
    )
    prs.save(f"{out}/group-picture.pptx")
    again = m.root.Presentation(f"{out}/group-picture.pptx")
    m.record("reopened", [describe(s) for s in again.slides[0].shapes])


@scenario
def scn_picture_cropping_properties(m, out):
    prs = m.root.Presentation(m.fixture(PICTURE_DECK))
    found = pictures(prs)
    m.record("pictures", [label for label, _ in found])
    for label, pic in found:
        m.record(f"{label} crops", crops(pic))
        m.record(f"{label} types", [type(c) for c in crops(pic)])
    _, pic = found[0]
    for name in ("crop_left", "crop_top", "crop_right", "crop_bottom"):
        for value in (0, 0.25, -0.5, 1, 1.5, True, 10**3, 1e-7, 0.123456789):
            m.attempt(f"{name}={value!r}", lambda n=name, v=value: setattr(pic, n, v))
            m.record(f"  {name} now", getattr(pic, name))
        for value in ("x", None, [0.1], 1j, float("nan"), float("inf"), "0.5", b"1"):
            m.attempt(f"{name}={value!r}", lambda n=name, v=value: setattr(pic, n, v))
    m.record("crops after", crops(pic))
    m.record("xml", str(pic._element.xml))
    m.attempt("delete crop", lambda: delattr(pic, "crop_left"))
    m.attempt("pic attribute", lambda: pic._pic is pic._element)
    m.attempt("pic attribute reassigned", lambda: setattr(pic, "_pic", pic._element))
    prs.save(f"{out}/cropping.pptx")
    again = m.root.Presentation(f"{out}/cropping.pptx")
    m.record("reopened crops", [crops(p) for _, p in pictures(again)])


@scenario
def scn_picture_masking_shape(m, out):
    prs = m.root.Presentation(m.fixture(PICTURE_DECK))
    MSO_SHAPE = m.imp("enum.shapes").MSO_SHAPE
    found = pictures(prs)
    for label, pic in found:
        m.record(f"{label} auto_shape_type", pic.auto_shape_type)
    _, pic = found[0]
    for member in list(MSO_SHAPE)[:: max(1, len(list(MSO_SHAPE)) // 12)]:
        m.attempt(f"set {member}", lambda v=member: setattr(pic, "auto_shape_type", v))
        m.record("  now", pic.auto_shape_type)
    for value in (
        "rect",
        None,
        5,
        1.5,
        [],
        object,
        MSO_SHAPE.RECTANGLE.value,
        m.imp("enum.shapes").MSO_SHAPE_TYPE.PICTURE,
    ):
        m.attempt(
            f"set bad {value!r}"[:60],
            lambda v=value: setattr(pic, "auto_shape_type", v),
        )
    m.record("after bad", pic.auto_shape_type)
    geometry_element = pic._element.xpath("./p:spPr/a:prstGeom")[0]
    geometry_element.getparent().remove(geometry_element)
    m.record("no geometry", pic.auto_shape_type)
    pic.auto_shape_type = MSO_SHAPE.OVAL
    m.record("added geometry", [pic.auto_shape_type, str(pic._element.xml)])
    m.attempt("delete", lambda: delattr(pic, "auto_shape_type"))
    prs.save(f"{out}/masking.pptx")
    again = m.root.Presentation(f"{out}/masking.pptx")
    m.record("reopened", [p.auto_shape_type for _, p in pictures(again)])


@scenario
def scn_picture_image_shape_type_and_outline(m, out):
    prs = m.root.Presentation(m.fixture(PICTURE_DECK))
    found = pictures(prs)
    for label, pic in found:
        m.attempt(f"{label} image", lambda p=pic: image_facts(p.image))
        m.record(f"{label} shape_type", pic.shape_type)
        m.record(
            f"{label} line", [pic.line is pic.line, pic.line.width, pic.line.fill.type]
        )
        m.record(f"{label} ln", pic.ln is None)
        m.record(f"{label} has_text_frame", pic.has_text_frame)
        m.attempt(f"{label} placeholder_format", lambda p=pic: p.placeholder_format)
    _, pic = found[0]
    before = pic.ln
    ln = pic.get_or_add_ln()
    m.record(
        "get_or_add_ln",
        [before is None, pic.ln is ln, pic.get_or_add_ln() is ln, ln.tag],
    )
    pic.line.width = 12700
    pic.line.color.rgb = m.imp("dml.color").RGBColor(1, 2, 3)
    m.record("line", [pic.line.width, pic.line.color.rgb, str(pic.ln.xml)])
    m.attempt("ln arity", pic.get_or_add_ln, 1)
    m.attempt("set image", lambda: setattr(pic, "image", None))
    m.attempt("set shape_type", lambda: setattr(pic, "shape_type", None))
    m.attempt("set ln", lambda: setattr(pic, "ln", None))
    m.attempt("set line", lambda: setattr(pic, "line", None))
    m.record("equality", [pic == pic, pic != pic, pic == found[0][1]])
    m.attempt("hash", lambda: hash(pic))
    bare = m.imp("oxml").parse_xml(
        f'<p:pic {m.imp("oxml.ns").nsdecls("a", "p", "r")}><p:nvPicPr><p:cNvPr id="1" name="x"/><p:cNvPicPr/>'
        "<p:nvPr/></p:nvPicPr><p:blipFill><a:blip/></p:blipFill><p:spPr/></p:pic>"
    )
    m.attempt("no embedded image", lambda: pic.__class__(bare, pic._parent).image)
    m.attempt(
        "no embedded image crops", lambda: crops(pic.__class__(bare, pic._parent))
    )
    prs.save(f"{out}/outline.pptx")


@scenario
def scn_picture_construction(m, out):
    prs = m.root.Presentation(m.fixture(PICTURE_DECK))
    shapes_mod = m.imp("shapes.picture")
    found = pictures(prs)
    _, pic = found[0]
    for cls in (shapes_mod.Picture, shapes_mod._BasePicture, shapes_mod.Movie):
        m.record(f"{cls.__name__} bases", [b.__name__ for b in cls.__mro__])
        m.attempt(f"{cls.__name__}()", cls)
        m.attempt(f"{cls.__name__}(1)", cls, 1)
        m.attempt(
            f"{cls.__name__} keywords",
            lambda: basics(cls(pic=pic._element, parent=pic._parent)),
        )
        m.attempt(
            f"{cls.__name__} bad keyword",
            lambda: cls(pic=pic._element, parentt=pic._parent),
        )
        m.attempt(f"{cls.__name__} extra", cls, pic._element, pic._parent, 3)
        m.attempt(
            f"{cls.__name__} wrong element", lambda: basics(cls(None, pic._parent))
        )
        m.attempt(
            f"{cls.__name__} part",
            lambda: cls(pic._element, pic._parent).part is pic.part,
        )
        made = None
        try:
            made = cls(pic._element, pic._parent)
        except Exception:
            continue
        m.record(
            f"{cls.__name__} equality",
            [made == pic, made != pic, made._pic is pic._element],
        )
        m.attempt(f"{cls.__name__} crop", lambda: crops(made))


MOVIE_DECK = "shp-movie-props.pptx"
PIC_NS = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)


def movie_facts(m, movie):
    mf = movie.media_format
    return [
        type(movie),
        movie.name,
        movie.shape_id,
        movie.shape_type,
        movie.media_type,
        type(mf).__name__,
        [c.__name__ for c in type(mf).__mro__],
        mf is movie.media_format,
        "media_format" in vars(movie),
        mf.part is movie.part,
        mf.parent is movie,
        mf._element is movie._pic,
    ]


@scenario
def scn_movie_props(m, out):
    prs = m.root.Presentation(m.fixture(MOVIE_DECK))
    movie = prs.slides[0].shapes[0]
    m.record("movie", movie_facts(m, movie))
    poster = movie.poster_frame
    m.record("poster frame", image_facts(poster))
    m.record("poster frame is new on each read", poster is not movie.poster_frame)
    m.record(
        "media type is the enum member",
        movie.media_type == m.imp("enum.shapes").PP_MEDIA_TYPE.MOVIE,
    )
    m.record(
        "shape type is the enum member",
        movie.shape_type == m.imp("enum.shapes").MSO_SHAPE_TYPE.MEDIA,
    )
    m.record("class", [c.__name__ for c in type(movie).__mro__])
    m.attempt("hash", hash, movie)
    for attr in ("media_type", "poster_frame", "shape_type", "media_format"):
        m.attempt(f"assign {attr}", setattr, movie, attr, 1)
    m.attempt("delete media_type", delattr, movie, "media_type")
    pic = movie._pic
    bare = m.imp("oxml").parse_xml(
        f'<p:pic {PIC_NS}><p:nvPicPr><p:cNvPr id="9" name="bare"/><p:cNvPicPr/>'
        '<p:nvPr><a:videoFile r:link="rId1"/></p:nvPr></p:nvPicPr>'
        "<p:blipFill/><p:spPr/></p:pic>"
    )
    other = type(movie)(bare, prs.slides[0].shapes)
    m.record(
        "no blip", [other.name, other.shape_type, other.media_type, other.poster_frame]
    )
    m.record(
        "no blip media format",
        [type(other.media_format).__name__, other.media_format._element is bare],
    )
    m.attempt("construct without arguments", type(movie))
    m.record(
        "same element same facts",
        movie_facts(m, type(movie)(pic, prs.slides[0].shapes))[1:5],
    )
    for s_idx, slide in enumerate(prs.slides):
        for i, shape in enumerate(slide.shapes):
            if type(shape).__name__ == "Movie":
                m.record(f"movie {s_idx}.{i}", movie_facts(m, shape))
    path = os.path.join(out, "movie-props.pptx")
    prs.save(path)
    again = m.root.Presentation(path).slides[0].shapes[0]
    m.record("reopened", [movie_facts(m, again), image_facts(again.poster_frame)])
