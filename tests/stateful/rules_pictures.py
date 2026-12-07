# ruff: noqa: B023 - ctx.call runs each lambda before the loop advances
"""Pictures, movies and OLE objects, from one-shot streams."""

from __future__ import annotations

import io

from tests.stateful import targets
from tests.stateful.ops import EMU, FLOAT, INDEX, Rules, choice, counts

RULES = Rules("pictures")

CROPS = ("crop_left", "crop_right", "crop_top", "crop_bottom")
IMAGE = counts(0, 9)
SIZE = counts(1, 5)
PICTURES = ("Picture", "PlaceholderPicture", "Movie")


@RULES.op(
    slide=INDEX,
    container=INDEX,
    kind=IMAGE,
    width=SIZE,
    x=EMU,
    cx=choice(None, 0, 914400, -1, 2**63, "x"),
    cy=choice(None, 0, 457200, 1.5),
)
def add_picture(ctx, slide, container, kind, width, x, cx, cy):
    tree = targets.tree(ctx, slide, container)
    stream = targets.image_stream(kind, width, 2)
    left = targets.length(ctx, x)
    ctx.call(
        "add_picture",
        lambda: tree.add_picture(stream, left, left, cx, cy).shape_id,
    )


@RULES.op(slide=INDEX, picture=INDEX, name=choice(*CROPS), value=FLOAT)
def crop(ctx, slide, picture, name, value):
    found = targets.shape(ctx, slide, picture, *PICTURES)
    ctx.call("set", lambda: setattr(found, name, value))
    ctx.call("get", lambda: getattr(found, name))


@RULES.op(
    slide=INDEX,
    picture=INDEX,
    mask=choice("OVAL", "RECTANGLE", "STAR_5_POINT", None, 3, "x"),
)
def mask(ctx, slide, picture, mask):
    found = targets.shape(ctx, slide, picture, "Picture", "PlaceholderPicture")
    member = mask
    if mask in ("OVAL", "RECTANGLE", "STAR_5_POINT"):
        member = getattr(ctx.imp("enum.shapes").MSO_SHAPE, mask)
    ctx.call("set", lambda: setattr(found, "auto_shape_type", member))
    ctx.call("get", lambda: found.auto_shape_type)


@RULES.op(reads="pure", slide=INDEX, picture=INDEX)
def image_reads(ctx, slide, picture):
    found = targets.shape(ctx, slide, picture, "Picture", "PlaceholderPicture")
    image = ctx.get("image", lambda: found.image)
    for name in ("blob", "ext", "content_type", "size", "dpi", "sha1", "filename"):
        ctx.call(name, lambda: getattr(image, name))


@RULES.op(
    slide=INDEX,
    poster=choice(None, 0, 4, 8),
    mime=choice("video/mp4", "video/avi", "", "x/y"),
    x=EMU,
    payload=choice("movie", "", "movie2"),
)
def add_movie(ctx, slide, poster, mime, x, payload):
    found = targets.slide(ctx, slide)
    left = targets.length(ctx, x)
    frame = None if poster is None else targets.image_stream(poster)
    ctx.call(
        "add_movie",
        lambda: (
            found.shapes.add_movie(
                io.BytesIO(payload.encode()),
                left,
                left,
                914400,
                914400,
                poster_frame_image=frame,
                mime_type=mime,
            ).shape_id
        ),
    )


@RULES.op(
    slide=INDEX,
    prog=choice("XLSX", "DOCX", "PPTX", "My.Prog", "", None),
    icon=choice(None, 0, 6, 8),
    size=choice(None, 0, 914400),
    payload=choice("data", ""),
)
def add_ole_object(ctx, slide, prog, icon, size, payload):
    found = targets.slide(ctx, slide)
    given = prog
    if prog in ("XLSX", "DOCX", "PPTX"):
        given = getattr(ctx.imp("enum.shapes").PROG_ID, prog)
    picture = None if icon is None else targets.image_stream(icon)
    ok, frame = ctx.call(
        "add_ole_object",
        lambda: found.shapes.add_ole_object(
            io.BytesIO(payload.encode()),
            given,
            1,
            2,
            width=size,
            height=size,
            icon_file=picture,
        ),
    )
    if ok:
        ole = ctx.get("ole_format", lambda: frame.ole_format)
        ctx.call("ole", lambda: (ole.prog_id, ole.show_as_icon, ole.blob))
        ctx.call("shape_type", lambda: frame.shape_type)
