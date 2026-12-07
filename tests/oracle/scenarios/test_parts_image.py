"""`pptx.parts.image.Image` and `ImagePart`: recognition separated from metadata, DPI rules,
filename rules for paths and streams, the unsupported-format ValueError, unidentified bytes,
`ImagePart.scale` and its helpers."""

import atexit
import base64
import io
import os
import shutil
import sys
import tempfile
import warnings
import zipfile

from tests.oracle import images
from tests.oracle.harness import scenario

TIFF_DPI_1E40 = base64.b64decode(
    "SUkqAAgAAAAMAAABAwABAAAAAgAAAAEBAwABAAAAAgAAAAIBAwABAAAACAAAAAMBAwABAAAAAQAAAAYBAwABAAAA"
    "AQAAABEBBAABAAAAngAAABUBAwABAAAAAQAAABYBAwABAAAAAgAAABcBBAABAAAABAAAABoBDAABAAAAogAAABsB"
    "DAABAAAAqgAAACgBAwABAAAAAgAAAAAAAAAAAAAApVzD8SljPUgAAAAAAMBiQA=="
)
PROPS = ("ext", "content_type", "size", "dpi", "sha1")
DECK_MEDIA = (
    ("python-powered.png", "lyt-shapes.pptx", "ppt/media/image1.png"),
    ("monty-truth.png", "ph-populated-placeholders.pptx", "ppt/media/image1.png"),
    ("python-icon.jpeg", "shp-common-props.pptx", "ppt/media/image1.jpeg"),
    ("sonic.gif", "shp-shapes.pptx", "ppt/media/image2.gif"),
    ("pic.emf", "shp-access-ole-object.pptx", "ppt/media/image1.emf"),
)


def deck_images(m):
    found = {}
    for name, deck, member in DECK_MEDIA:
        with zipfile.ZipFile(m.fixture(deck)) as z:
            found[name] = z.read(member)
    return found


def pil_props_text(image):
    fmt, size, raw = image._pil_props
    kinds = (
        [type(v).__name__ for v in raw]
        if isinstance(raw, tuple)
        else type(raw).__name__
    )
    return [fmt, size, repr(raw), kinds]


def tag(value):
    return "object()" if type(value) is object else repr(value)[:40]


def built():
    return {
        "png-plain": images.png(),
        "png-72dpi": images.png(phys=(2835, 2835, 1)),
        "png-asymmetric": images.png(5, 4, phys=(3780, 11811, 1)),
        "png-unit-unknown": images.png(phys=(100, 100, 0)),
        "png-zero-dpi": images.png(phys=(0, 0, 1)),
        "bmp-plain": images.bmp(),
        "bmp-96dpi": images.bmp(3, 5, ppm=(3780, 3780)),
        "gif": images.gif(),
        "jpeg-jfif-dpi": images.jpeg(jfif=(1, 1, 300, 300)),
        "jpeg-jfif-dpcm": images.jpeg(jfif=(1, 2, 118, 236)),
        "jpeg-jfif-aspect": images.jpeg(jfif=(1, 0, 5, 7)),
        "jpeg-no-jfif": images.jpeg(jfif=None),
        "jpeg-huge-dpi": images.jpeg(jfif=(1, 1, 5000, 5000)),
        "tiff-plain": images.tiff(),
        "tiff-dpi": images.tiff(3, 4, dpi=(150, 200)),
        "tiff-big-endian": images.tiff(3, 4, dpi=(150, 200), big_endian=True),
        "wmf": images.wmf(),
        "wmf-zero": images.wmf(0, 0),
    }


def unsupported():
    return {
        "ppm": images.ppm(),
        "ico": images.ico(),
        "webp": images.webp(),
    }


def damaged():
    good = images.png()
    return {
        "empty": b"",
        "one-byte": b"x",
        "text": b"hello world, this is not an image at all",
        "svg": b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>',
        "png-signature-only": good[:8],
        "png-truncated-ihdr": good[:20],
        "png-bad-crc": good[:29] + b"\x00\x00\x00\x00" + good[33:],
        "png-zero-size": images.png(0, 0),
        "jpeg-soi-only": b"\xff\xd8",
        "jpeg-truncated": images.jpeg()[:30],
        "gif-header-only": b"GIF89a",
        "gif-truncated": images.gif()[:12],
        "bmp-truncated": images.bmp()[:20],
        "tiff-truncated": images.tiff()[:12],
        "tiff-bad-magic": b"II\x2b\x00" + b"\x00" * 20,
        "zeros": b"\x00" * 64,
    }


def read_all(m, label, blob, filename=None):
    pi = m.imp("parts.image")
    image = pi.Image.from_blob(blob, filename)
    for prop in PROPS:
        m.attempt(f"{label} {prop}", getattr, image, prop)
    return image


def cached_identities(image):
    return [
        image.dpi is image.dpi,
        image.size is image.size,
        image.ext is image.ext,
    ]


@scenario
def scn_image_properties_each_format(m, out):
    pi = m.imp("parts.image")
    samples = {**deck_images(m), **built()}
    for name, blob in samples.items():
        image = pi.Image.from_blob(blob, name)
        m.record(f"{name} blob", [image.blob == blob, type(image.blob), image.filename])
        got = {
            prop: m.attempt(f"{name} {prop}", getattr, image, prop) for prop in PROPS
        }
        m.record(f"{name} types", {k: type(v) for k, v in got.items()})
        m.attempt(f"{name} _pil_props", pil_props_text, image)
        m.attempt(f"{name} cached", cached_identities, image)
        m.record(f"{name} instance dict", sorted(vars(image)))
    m.record("Image mro", pi.Image.__mro__)
    m.record("Image name", pi.Image.__name__)


@scenario
def scn_image_from_blob_defers_decoding(m, out):
    pi = m.imp("parts.image")
    image = pi.Image.from_blob(b"definitely not an image")
    m.record(
        "no error at construction", [image.filename, image.blob, sorted(vars(image))]
    )
    image = pi.Image(b"abc", "x.png")
    m.record("init", [image.blob, image.filename, sorted(vars(image))])
    same = pi.Image.from_blob(b"abc", "x.png")
    m.relate("two images over equal blobs", image, same)
    m.record("sha1 of foobar", pi.Image(b"foobar", None).sha1)
    ba = bytearray(images.png())
    image = pi.Image.from_blob(ba, "ba.png")
    m.record(
        "bytearray blob",
        [
            image.blob is ba,
            m.attempt("bytearray size", getattr, image, "size"),
            m.attempt("bytearray sha1", getattr, image, "sha1"),
        ],
    )
    mv = memoryview(images.gif())
    image = pi.Image.from_blob(mv)
    m.record(
        "memoryview blob",
        [image.blob is mv, m.attempt("memoryview ext", getattr, image, "ext")],
    )
    for label, blob in (
        ("str", "text"),
        ("none", None),
        ("int", 7),
        ("object", object()),
    ):
        image = pi.Image.from_blob(blob)
        m.record(f"{label} blob kept", image.blob is blob)
        for prop in ("size", "sha1"):
            m.attempt(f"{label} blob {prop}", getattr, image, prop)
    for prop in ("blob", "filename", "ext", "content_type", "dpi", "sha1", "size"):
        m.attempt(f"assign {prop}", setattr, pi.Image(b"x", None), prop, 1)
    m.attempt("missing args", pi.Image)
    m.attempt("extra args", pi.Image, b"x", None, None)


@scenario
def scn_image_from_file_variants(m, out):
    pi = m.imp("parts.image")
    blob = images.png(4, 4, phys=(3780, 3780, 1))
    tmp = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    if True:
        path = os.path.join(tmp, "dir with space", "pic.PNG")
        os.makedirs(os.path.dirname(path))
        with open(path, "wb") as f:
            f.write(blob)
        image = pi.Image.from_file(path)
        m.record(
            "path",
            [image.filename, image.blob == blob, image.ext, image.size, image.dpi],
        )
        cwd = os.getcwd()
        try:
            os.chdir(os.path.dirname(path))
            image = pi.Image.from_file("pic.PNG")
            m.record(
                "relative path",
                [image.filename, image.sha1 == pi.Image(blob, None).sha1],
            )
        finally:
            os.chdir(cwd)
        m.attempt("path object", pi.Image.from_file, __import__("pathlib").Path(path))
        m.attempt("bytes path", pi.Image.from_file, path.encode())
        try:
            pi.Image.from_file(tmp)
        except OSError as exc:
            m.record("directory", [type(exc).__name__, exc.errno])
    m.attempt("missing file", pi.Image.from_file, "no-such-dir/missing.png")
    m.attempt("empty path", pi.Image.from_file, "")
    stream = io.BytesIO(blob)
    stream.seek(10)
    image = pi.Image.from_file(stream)
    m.record(
        "stream rewound",
        [image.filename, image.blob == blob, stream.tell(), image.size],
    )
    m.record("stream is kept open", not stream.closed)
    stream = io.BytesIO(b"")
    image = pi.Image.from_file(stream)
    m.record(
        "empty stream",
        [
            image.filename,
            image.blob,
            m.attempt("empty stream size", getattr, image, "size"),
        ],
    )

    class NoSeek:
        def read(self):
            return blob

    class NotCallableSeek:
        seek = None

        def read(self):
            return blob

    class Raw:
        def __init__(self):
            self.log = []

        def seek(self, n):
            self.log.append(("seek", n))

        def read(self):
            self.log.append(("read",))
            return blob

    raw = Raw()
    image = pi.Image.from_file(raw)
    m.record("raw stream", [raw.log, image.filename, image.blob == blob])
    m.attempt("no seek attribute", pi.Image.from_file, NoSeek())
    m.attempt("seek not callable", pi.Image.from_file, NotCallableSeek())
    m.attempt("none", pi.Image.from_file, None)
    m.attempt("int", pi.Image.from_file, 5)
    m.attempt("no argument", pi.Image.from_file)
    sub = type("Sub", (pi.Image,), {})
    m.record("subclass from_blob", type(sub.from_blob(blob)).__name__)
    m.record("subclass from_file", type(sub.from_file(io.BytesIO(blob))).__name__)


@scenario
def scn_bad_and_unsupported_images(m, out):
    pi = m.imp("parts.image")
    for name, blob in damaged().items():
        image = read_all(m, f"damaged {name}", blob, name)
        m.record(f"damaged {name} exc after", [image.filename, image.blob == blob])
    for name, blob in unsupported().items():
        read_all(m, f"unsupported {name}", blob, name)
        image = pi.Image.from_blob(blob)
        m.record(
            f"unsupported {name} repeats",
            [m.attempt(f"{name} ext again", getattr, image, "ext")],
        )
    for name, blob in (("empty", b""), ("png", images.png())):
        image = pi.Image.from_blob(blob)
        m.attempt(f"{name} first ext", getattr, image, "ext")
        m.attempt(f"{name} second ext", getattr, image, "ext")
        m.record(f"{name} dict after", sorted(vars(image)))
    try:
        _ = pi.Image.from_blob(b"zz").ext
    except Exception as exc:  # noqa: BLE001
        m.record(
            "unidentified class",
            [type(exc).__name__, [c.__name__ for c in type(exc).__mro__]],
        )
    try:
        _ = pi.Image.from_blob(images.ppm()).ext
    except Exception as exc:  # noqa: BLE001
        m.record(
            "unsupported class",
            [type(exc).__name__, [c.__name__ for c in type(exc).__mro__]],
        )


@scenario
def scn_image_dpi_rules(m, out):
    pi = m.imp("parts.image")
    cases = {}
    for unit in (0, 1, 2, 3, 255):
        for xd, yd in (
            (72, 72),
            (1, 1),
            (2048, 2048),
            (2049, 2049),
            (0, 0),
            (65535, 65535),
            (300, 150),
            (118, 118),
        ):
            cases[f"jfif unit {unit} {xd}x{yd}"] = images.jpeg(jfif=(1, unit, xd, yd))
    for x, y, unit in (
        (2835, 2835, 1),
        (3780, 3780, 1),
        (1, 1, 1),
        (100000, 100000, 1),
        (0, 0, 1),
        (2835, 11811, 1),
        (5000, 3000, 0),
        (2835, 2835, 2),
    ):
        cases[f"png phys {x},{y},{unit}"] = images.png(phys=(x, y, unit))
    for x, y in ((0, 0), (3780, 3780), (2835, 1000), (1, 1)):
        cases[f"bmp ppm {x},{y}"] = images.bmp(ppm=(x, y))
    for dpi in ((72, 72), (150, 200), (1, 2048), (2049, 5), (1, 1)):
        for big in (False, True):
            cases[f"tiff dpi {dpi} {'be' if big else 'le'}"] = images.tiff(
                dpi=dpi, big_endian=big
            )
    for name, blob in cases.items():
        image = pi.Image.from_blob(blob)
        m.attempt(name, getattr, image, "dpi")
    m.record(
        "1e40 resolution falls back per axis", pi.Image.from_blob(TIFF_DPI_1E40).dpi
    )
    for name in ("png-plain", "gif", "wmf"):
        image = pi.Image.from_blob(built()[name])
        m.record(
            f"{name} dpi", [image.dpi, type(image.dpi), [type(v) for v in image.dpi]]
        )


@scenario
def scn_image_part_construct_and_properties(m, out):
    pi = m.imp("parts.image")
    packuri = m.imp("opc.packuri")
    blob = deck_images(m)["python-icon.jpeg"]
    image = pi.Image.from_blob(blob, "icon.jpeg")
    for label, args in (
        ("blob only", (None, None, None, blob)),
        ("filename", (None, None, None, blob, "named.jpeg")),
        (
            "partname",
            (packuri.PackURI("/ppt/media/image7.jpeg"), "image/jpeg", None, blob, None),
        ),
        (
            "partname and filename",
            (
                packuri.PackURI("/ppt/media/image7.jpeg"),
                "image/jpeg",
                None,
                blob,
                "named.jpeg",
            ),
        ),
    ):
        part = pi.ImagePart(*args)
        m.record(
            f"{label} basics", [part.blob == blob, type(part.blob), part._filename]
        )
        m.attempt(f"{label} desc", getattr, part, "desc")
        m.attempt(f"{label} ext", getattr, part, "ext")
        m.attempt(f"{label} sha1", getattr, part, "sha1")
        m.attempt(f"{label} partname", getattr, part, "partname")
        m.attempt(f"{label} content_type", getattr, part, "content_type")
        got = m.attempt(f"{label} image", getattr, part, "image")
        if got is not None:
            m.record(
                f"{label} image props",
                [type(got).__name__, got.filename, got.blob == blob, got.size],
            )
        m.attempt(f"{label} _px_size", getattr, part, "_px_size")
        m.attempt(f"{label} _dpi", getattr, part, "_dpi")
        m.attempt(f"{label} _native_size", getattr, part, "_native_size")
    part = pi.ImagePart(
        packuri.PackURI("/ppt/media/image1.jpeg"), "image/jpeg", None, blob
    )
    m.record("sha1 cached", [part.sha1 is part.sha1, "sha1" in vars(part)])
    m.relate("image from one part", part.image, part.image)
    m.attempt("assign sha1", setattr, part, "sha1", "x")
    m.attempt("assign desc", setattr, part, "desc", "x")
    m.attempt("missing arguments", pi.ImagePart, None, None, None)
    m.attempt("too many arguments", pi.ImagePart, None, None, None, blob, None, None)
    m.record("ImagePart mro", [c.__name__ for c in pi.ImagePart.__mro__])
    m.record("ImagePart name", pi.ImagePart.__name__)
    m.record("sha1 of foobar", pi.ImagePart(None, None, None, b"foobar").sha1)
    for label, bad in (
        ("bytearray", bytearray(blob)),
        ("memoryview", memoryview(blob)),
    ):
        part = pi.ImagePart(None, None, None, bad)
        m.attempt(f"{label} sha1", getattr, part, "sha1")
        m.attempt(f"{label} _px_size", getattr, part, "_px_size")
    for label, bad in (("str", "text"), ("none", None), ("object", object())):
        part = pi.ImagePart(None, None, None, bad)
        m.attempt(f"{label} blob sha1", getattr, part, "sha1")
        m.attempt(f"{label} blob _px_size", getattr, part, "_px_size")
    part = pi.ImagePart(None, None, None, images.png(), "x.png")
    m.record("image of png part", [part.image.filename, part.image.ext])
    for label, bad in (
        ("empty", b""),
        ("text", b"not an image"),
        ("ppm", images.ppm()),
    ):
        part = pi.ImagePart(None, None, None, bad)
        for prop in ("_px_size", "_dpi", "_native_size", "image", "sha1"):
            got = m.attempt(f"{label} {prop}", getattr, part, prop)
            if prop == "image":
                m.attempt(f"{label} image ext", getattr, got, "ext")
        m.attempt(f"{label} scale", part.scale, 100, None)
        m.attempt(f"{label} scale both", part.scale, 100, 50)
        m.attempt(f"{label} scale none", part.scale, None, None)
    del image


@scenario
def scn_image_part_native_size_and_scale(m, out):
    pi = m.imp("parts.image")
    util = m.imp("util")
    blobs = {
        **{k: v for k, v in deck_images(m).items() if k != "pic.emf"},
        "png-96": images.png(7, 3, phys=(3780, 3780, 1)),
        "png-asym": images.png(5, 4, phys=(3780, 11811, 1)),
        "bmp-dpi": images.bmp(3, 5, ppm=(3780, 3780)),
        "tiff-dpi": images.tiff(3, 4, dpi=(150, 200)),
        "wmf": images.wmf(),
        "wmf-zero": images.wmf(0, 0),
        "png-1x1": images.png(1, 1),
        "jpeg-300": images.jpeg(7, 9, jfif=(1, 1, 300, 300)),
    }
    scales = [
        (None, None),
        (0, 0),
        (0, None),
        (None, 0),
        (1000, None),
        (None, 3000),
        (3337, 9999),
        (1, None),
        (None, 1),
        (-5, None),
        (None, -5),
        (-5, 7),
        (2.5, None),
        (None, 7.5),
        (0.4, None),
        (1e15, None),
        (None, 1e15),
        (float("inf"), None),
        (None, float("inf")),
        (float("nan"), None),
        (None, float("nan")),
        (float("inf"), 5),
        (True, None),
        (None, True),
        (False, None),
        (10**20, None),
        (None, 10**20),
        (10**400, None),
        (util.Emu(500), None),
        (None, util.Emu(500)),
        (util.Inches(2), None),
        (util.Cm(3), util.Cm(1)),
        ("1000", None),
        (None, "1000"),
        ("abc", None),
        ("12", "34"),
        ("", None),
        (b"5", None),
        ([], None),
        ((1,), None),
        (None, object()),
        (object(), None),
        (object(), object()),
        (complex(1, 2), None),
        (2**63, None),
        (-(2**63), None),
    ]
    for name, blob in blobs.items():
        part = pi.ImagePart(None, None, None, blob)
        m.attempt(f"{name} px", getattr, part, "_px_size")
        native = m.attempt(f"{name} native", getattr, part, "_native_size")
        if native is not None:
            m.record(f"{name} native types", [type(v).__name__ for v in native])
        for cx, cy in scales:
            got = m.attempt(f"{name} scale({tag(cx)}, {tag(cy)})", part.scale, cx, cy)
            if got is not None:
                m.record(
                    f"{name} scale({tag(cx)}, {tag(cy)}) types",
                    [type(v).__name__ for v in got],
                )
    part = pi.ImagePart(None, None, None, images.png(4, 4))
    m.attempt("scale keywords", part.scale, scaled_cx=10, scaled_cy=None)
    m.attempt("scale positional only cx", part.scale, 10)
    m.attempt("scale none args", part.scale)
    m.attempt("scale three", part.scale, 1, 2, 3)
    m.attempt("scale bad keyword", part.scale, width=10)


IM_SIZES = (
    "3.5*2",
    "3*2",
    "3.0*2",
    "2*3.5",
    "0.5*2",
    "1_000.5*2",
    " 3.5 * 2",
    "+4*5",
    "1_0*2",
    "1e-320*2",
    "nan*2",
    "2*nan",
    "nan*nan",
    "-0.5*2",
    "-1*2",
    "0*2",
    "-inf*2",
    "nan*-1",
    "-1*nan",
    "nan*0",
    "inf*2",
    "1e400*2",
    "1e300*1e300",
    "9461.5*9461",
    "9500.0*9500",
    "1e5*1e4",
    "9999999999999999.5*1",
    "3.5*100000000",
    "99999999999999999999*2",
    "99999999999999999999.0*2",
    "100000000000000000000000000000000000000000*2",
    "nan*99999999999999999999",
    "1" + "0" * 80 + "*2.5",
    "3.5,2,1",
    "5,5,-1",
    "5,5,nan",
    "nan,-1,5",
    "3.5",
    "0x4*2",
)


@scenario
def scn_image_im_sizes(m, out):
    if sys.version_info < (3, 11):
        # uv.lock resolves a Pillow older than 13 below 3.11, whose IM parser answers differently
        m.record("pillow 13 starts at CPython 3.11", True)
        return
    pi = m.imp("parts.image")
    packuri = m.imp("opc.packuri")
    for size in IM_SIZES:
        header = f"Image type: L image\r\nImage size (x*y): {size}\r\n"
        blob = header.encode() + b"\x1a" + bytes(16)
        label = size[:40]
        image = pi.Image.from_blob(blob)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            got = m.attempt(f"{label} size", getattr, image, "size")
            m.record(f"{label} types", [type(v).__name__ for v in got or ()])
            m.attempt(f"{label} dpi", getattr, image, "dpi")
            m.attempt(f"{label} ext", getattr, image, "ext")
            part = pi.ImagePart(
                packuri.PackURI("/ppt/media/image1.png"), "image/png", None, blob
            )
            for args in ((None, None), (1000, None), (None, 1000)):
                m.attempt(f"{label} scale {args}", part.scale, *args)
        m.record(
            f"{label} warnings",
            [
                [w.category.__name__, str(w.message)]
                for w in caught
                if w.category.__name__ != "DeprecationWarning"
            ],
        )
