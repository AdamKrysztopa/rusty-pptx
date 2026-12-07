"""Binding behaviour of the image classes that no differential scenario can observe: what the
package keeps alive, which class a loaded part gets, and what a Python subclass sees."""

from __future__ import annotations

import base64
import fractions
import gc
import inspect
import io
import math
import pathlib
import struct
import sys
import threading
import weakref

import pytest
import rusty_pptx
from rusty_pptx.opc.constants import RELATIONSHIP_TYPE as RT
from rusty_pptx.opc.package import PartFactory
from rusty_pptx.package import Package, _ImageParts
from rusty_pptx.parts.image import Image, ImagePart

from tests import signatures
from tests.oracle import images

CORPUS = pathlib.Path(__file__).parent / "corpus" / "upstream"


def deck():
    prs = rusty_pptx.Presentation(str(CORPUS / "minimal.pptx"))
    return prs, prs.part.package


def test_loaded_image_parts_are_image_parts_without_a_filename(tmp_path):
    prs, pkg = deck()
    part = pkg.get_or_add_image_part(io.BytesIO(images.png()))
    prs.part.relate_to(part, RT.IMAGE)
    path = tmp_path / "one.pptx"
    prs.save(str(path))
    reopened = rusty_pptx.Presentation(str(path)).part.package
    (loaded,) = list(reopened._image_parts)
    assert type(loaded) is ImagePart
    assert loaded._filename is None
    assert loaded.desc == "image.png"
    assert type(reopened) is Package
    assert isinstance(reopened._image_parts, _ImageParts)


def test_image_part_cycle_with_its_package_is_collected():
    prs, pkg = deck()
    part = pkg.get_or_add_image_part(io.BytesIO(images.gif()))
    prs.part.relate_to(part, RT.IMAGE)
    refs = [weakref.ref(pkg), weakref.ref(part), weakref.ref(pkg._image_parts)]
    del prs, pkg, part
    gc.collect()
    assert [r() for r in refs] == [None, None, None]


def test_python_subclass_of_a_package_and_of_image_part():
    class Mine(Package):
        pass

    class MyPart(ImagePart):
        def __init__(self, partname, content_type, package, blob, filename=None):
            super().__init__(partname, content_type, package, blob, filename)
            self.seen = True

    pkg = Mine.open(str(CORPUS / "minimal.pptx"))
    assert type(pkg) is Mine
    saved = PartFactory.part_type_for["image/png"]
    PartFactory.part_type_for["image/png"] = MyPart
    try:
        part = pkg.get_or_add_image_part(io.BytesIO(images.png()))
        assert type(part) is ImagePart
        pkg.main_document_part.relate_to(part, RT.IMAGE)
        buf = io.BytesIO()
        pkg.save(buf)
        buf.seek(0)
        again = Mine.open(buf)
        (loaded,) = list(again._image_parts)
        assert type(loaded) is MyPart and loaded.seen is True
        assert loaded.sha1 == part.sha1
    finally:
        PartFactory.part_type_for["image/png"] = saved


def test_image_lookups_from_threads_do_not_deadlock_and_agree():
    prs, pkg = deck()
    first = pkg.get_or_add_image_part(io.BytesIO(images.png()))
    prs.part.relate_to(first, RT.IMAGE)
    found = []

    def look():
        for _ in range(50):
            found.append(pkg.get_or_add_image_part(io.BytesIO(images.png())) is first)

    workers = [threading.Thread(target=look) for _ in range(4)]
    for w in workers:
        w.start()
    for w in workers:
        w.join(timeout=60)
    assert len(found) == 200 and all(found)


def test_image_is_a_plain_value_object():
    image = Image(b"abc", "x.png")
    assert vars(image) == {"_blob": b"abc", "_filename": "x.png"}
    assert type(image).__dict__.get("__slots__") is None
    assert weakref.ref(image)() is image


IMAGE_ROWS = (
    "pptx.parts.image.Image",
    "pptx.parts.image.Image.__init__",
    "pptx.parts.image.Image.from_blob",
    "pptx.parts.image.Image.from_file",
    "pptx.parts.image.ImagePart",
    "pptx.parts.image.ImagePart.__init__",
    "pptx.parts.image.ImagePart.new",
    "pptx.parts.image.ImagePart.scale",
    "pptx.package.Package.get_or_add_image_part",
    "pptx.package.Package.next_image_partname",
)


def test_image_public_signatures_match_upstream():
    # Probe, python-pptx 1.0.2: inspect.signature(Image.from_blob) is
    # (blob: 'bytes', filename: 'str | None' = None) -> 'Image'; the ledger rows hold the rest.
    assert signatures.gaps(IMAGE_ROWS) == {}


def test_image_property_descriptors_and_deletion_errors():
    # Probe, python-pptx 1.0.2: inspect.getattr_static(Image, "blob") is a property and
    # delattr(Image(b"x", None), "blob") raises AttributeError("property 'blob' of 'Image'
    # object has no deleter"); the reference below is the interpreter's own text.
    Reference = type("Image", (), {"blob": property(lambda self: 1)})

    for cls, name in (
        (Image, "blob"),
        (Image, "filename"),
        (ImagePart, "ext"),
        (ImagePart, "desc"),
        (ImagePart, "image"),
    ):
        assert type(inspect.getattr_static(cls, name)) is property, (cls, name)
    image = Image(b"x", None)
    for name in ("blob", "filename"):
        for action in (delattr, lambda o, n: setattr(o, n, 1)):
            try:
                action(Reference(), "blob")
            except AttributeError as expected:
                reference = str(expected)
            try:
                action(image, name)
            except AttributeError as got:
                assert str(got) == reference.replace("'blob'", f"'{name}'")
            else:
                raise AssertionError(name)


TIFF_DPI_1E40 = base64.b64decode(
    "SUkqAAgAAAAMAAABAwABAAAAAgAAAAEBAwABAAAAAgAAAAIBAwABAAAACAAAAAMBAwABAAAAAQAAAAYBAwABAAAA"
    "AQAAABEBBAABAAAAngAAABUBAwABAAAAAQAAABYBAwABAAAAAgAAABcBBAABAAAABAAAABoBDAABAAAAogAAABsB"
    "DAABAAAAqgAAACgBAwABAAAAAgAAAAAAAAAAAAAApVzD8SljPUgAAAAAAMBiQA=="
)


def test_large_finite_tiff_dpi_falls_back_per_axis():
    # Probe, python-pptx 1.0.2 with Pillow 13.0.0: Image.from_blob(TIFF_DPI_1E40).dpi == (72, 150),
    # the x resolution being 1e40 (out of 1..2048 after rounding) and the y resolution 150.
    assert Image.from_blob(TIFF_DPI_1E40).dpi == (72, 150)


def test_image_iteration_observes_relationship_added_after_yield():
    # Probe, python-pptx 1.0.2: after next(it) on iter(pkg._image_parts), relating a second image
    # part from the first one makes list(it) == ["/ppt/media/image2.png"].
    from rusty_pptx.opc.packuri import PackURI

    pkg = rusty_pptx.Presentation().part.package
    a = ImagePart(PackURI("/ppt/media/image1.png"), "image/png", pkg, b"a")
    pkg.relate_to(a, RT.IMAGE)
    it = iter(pkg._image_parts)
    assert next(it) is a
    b = ImagePart(PackURI("/ppt/media/image2.png"), "image/png", pkg, b"b")
    a.relate_to(b, RT.IMAGE)
    assert [str(p.partname) for p in it] == ["/ppt/media/image2.png"]


def test_pil_props_keep_pillow_value_types():
    # Probe, python-pptx 1.0.2 with Pillow 13.0.0, Image.from_blob(...)._pil_props[2]:
    # images.jpeg(jfif=(1, 1, 300, 300)) -> (300, 300) ints; images.tiff(3, 4, dpi=(150, 200)) ->
    # IFDRational pair equal to (150, 200); images.png(phys=(3780, 3780, 1)) -> (96.012, 96.012)
    # floats; images.wmf() -> 72, an int and not a tuple; images.gif() -> None.
    jfif = Image.from_blob(images.jpeg(jfif=(1, 1, 300, 300)))._pil_props
    assert jfif == ("JPEG", (4, 3), (300, 300))
    assert [type(v) for v in jfif[2]] == [int, int]
    tiff = Image.from_blob(images.tiff(3, 4, dpi=(150, 200)))._pil_props
    assert tiff[2] == (150, 200)
    assert [type(v).__name__ for v in tiff[2]] == ["IFDRational", "IFDRational"]
    png = Image.from_blob(images.png(phys=(3780, 3780, 1)))._pil_props
    assert png[2] == (96.012, 96.012)
    assert [type(v) for v in png[2]] == [float, float]
    wmf = Image.from_blob(images.wmf())._pil_props[2]
    assert wmf == 72 and type(wmf) is int
    assert Image.from_blob(images.gif())._pil_props[2] is None


def tiff_with_x_resolution(numerator, denominator):
    blob = bytearray(images.tiff(3, 4, dpi=(150, 200)))
    count = struct.unpack_from("<H", blob, 8)[0]
    for at in range(10, 10 + count * 12, 12):
        if struct.unpack_from("<H", blob, at)[0] == 282:
            offset = struct.unpack_from("<I", blob, at + 8)[0]
            struct.pack_into("<II", blob, offset, numerator, denominator)
    return bytes(blob)


def test_ifd_rational_follows_the_fraction_protocol():
    # Probe, python-pptx 1.0.2 with Pillow 13.0.0, x = Image.from_blob(images.tiff(3, 4,
    # dpi=(150, 200)))._pil_props[2][0]: x + 1 == 1 + x == Fraction(151, 1), 2 * x ==
    # Fraction(300, 1), 914400 / x == Fraction(6096, 1), x / 4 == Fraction(75, 2), -x ==
    # Fraction(-150, 1), x // 7 == 21, x % 7 == Fraction(3, 1), x ** 2 == Fraction(22500, 1),
    # round(x) == 150, int(x) == 150, x < 200, x >= 150, x == 150, x == 150.0, x == Fraction(150),
    # hash(x) == hash(Fraction(150)), x.limit_rational(100) == (150, 1), repr(x) == '150.0'.
    F = fractions.Fraction
    x = Image.from_blob(images.tiff(3, 4, dpi=(150, 200)))._pil_props[2][0]
    assert (x + 1, 1 + x, 2 * x, 914400 / x, x / 4, -x) == (
        F(151, 1),
        F(151, 1),
        F(300, 1),
        F(6096, 1),
        F(75, 2),
        F(-150, 1),
    )
    assert all(type(v) is F for v in (x + 1, 2 * x, -x, abs(x), x % 7, x**2))
    assert (x // 7, x % 7, x**2, round(x), int(x), float(x)) == (
        21,
        F(3, 1),
        F(22500, 1),
        150,
        150,
        150.0,
    )
    assert (x < 200, x >= 150, x > 150, x == 150, x == 150.0, x == F(150), bool(x)) == (
        True,
        True,
        False,
        True,
        True,
        True,
        True,
    )
    assert hash(x) == hash(F(150))
    assert x.limit_rational(100) == (150, 1)
    assert (x.numerator, x.denominator, repr(x)) == (150, 1, "150.0")


def test_raw_tiff_dpi_hash_matches_fraction():
    # Probe, python-pptx 1.0.2 with Pillow 13.0.0: with the x resolution stored as 1/3,
    # {x: "ok"}.get(Fraction(1, 3)) == "ok" for x = Image.from_blob(...)._pil_props[2][0].
    x = Image.from_blob(tiff_with_x_resolution(1, 3))._pil_props[2][0]
    assert {x: "ok"}.get(fractions.Fraction(1, 3)) == "ok"
    assert x == fractions.Fraction(1, 3)
    assert fractions.Fraction(1, 3) == x


def test_zero_denominator_rational_is_not_a_number():
    # Probe, python-pptx 1.0.2: a 5/0 resolution is IFDRational with float(x) nan,
    # x.denominator == 0 and Image.dpi falls back to 72 on that axis.
    image = Image.from_blob(tiff_with_x_resolution(5, 0))
    x = image._pil_props[2][0]
    assert x.denominator == 0
    if sys.version_info >= (3, 10):
        assert math.isnan(float(x))
        assert image.dpi[0] == 72
    else:
        with pytest.raises(ZeroDivisionError):
            float(x)
        with pytest.raises(ZeroDivisionError):
            image.dpi  # noqa: B018


def test_image_iteration_honours_package_iter_rels():
    # Probe, python-pptx 1.0.2: with pkg.iter_rels = lambda: iter(()) assigned on the instance,
    # list(pkg._image_parts) == []; with iter_rels replaced by a reversed list, the parts come in
    # reverse order.
    from rusty_pptx.opc.packuri import PackURI
    from rusty_pptx.package import Package as Pkg

    pkg = Pkg("unused.pptx")
    parts = [
        ImagePart(PackURI(f"/ppt/media/image{i}.png"), "image/png", pkg, b"%d" % i)
        for i in (1, 2, 3)
    ]
    parts[0].relate_to(parts[1], RT.IMAGE)
    parts[1].relate_to(parts[2], RT.IMAGE)
    pkg.relate_to(parts[0], RT.IMAGE)
    assert [str(p.partname) for p in pkg._image_parts] == [
        "/ppt/media/image1.png",
        "/ppt/media/image2.png",
        "/ppt/media/image3.png",
    ]
    rels = list(pkg.iter_rels())
    pkg.iter_rels = lambda: iter(reversed(rels))
    assert [str(p.partname) for p in pkg._image_parts] == [
        "/ppt/media/image3.png",
        "/ppt/media/image2.png",
        "/ppt/media/image1.png",
    ]
    pkg.iter_rels = lambda: iter(())
    assert list(pkg._image_parts) == []


def test_ifd_rational_supports_divmod():
    # Probe, python-pptx 1.0.2 with Pillow 13.0.0, x = Image.from_blob(images.tiff(3, 4,
    # dpi=(150, 200)))._pil_props[2][0]: divmod(x, 7) == (21, Fraction(3, 1)) and
    # divmod(301, x) == (2, Fraction(1, 1)).
    x = Image.from_blob(images.tiff(3, 4, dpi=(150, 200)))._pil_props[2][0]
    assert divmod(x, 7) == (21, fractions.Fraction(3, 1))
    assert divmod(301, x) == (2, fractions.Fraction(1, 1))


def test_image_iteration_calls_public_native_bound_override():
    # Probe, python-pptx 1.0.2: after pkg.iter_rels = pkg.next_image_partname,
    # list(pkg._image_parts) raises TypeError "... missing 1 required positional argument: 'ext'".
    import pytest
    from rusty_pptx.opc.packuri import PackURI

    pkg = Package("unused.pptx")
    image = ImagePart(PackURI("/ppt/media/image1.png"), "image/png", pkg, b"a")
    pkg.relate_to(image, RT.IMAGE)
    pkg.iter_rels = pkg.next_image_partname
    with pytest.raises(
        TypeError, match="missing 1 required positional argument: 'ext'"
    ):
        list(pkg._image_parts)


def test_image_iteration_follows_a_foreign_bound_iter_rels_and_a_subclass_override():
    # Probe, python-pptx 1.0.2: with p.iter_rels = q.iter_rels the parts of p._image_parts are q's
    # ([x is q_image] == [True]); a Package subclass whose iter_rels returns iter(()) gives [].
    from rusty_pptx.opc.packuri import PackURI

    def build(cls):
        pkg = cls("unused.pptx")
        image = ImagePart(PackURI("/ppt/media/image1.png"), "image/png", pkg, b"a")
        pkg.relate_to(image, RT.IMAGE)
        return pkg, image

    pkg, _ = build(Package)
    other, other_image = build(Package)
    pkg.iter_rels = other.iter_rels
    assert [part is other_image for part in pkg._image_parts] == [True]

    class Quiet(Package):
        def iter_rels(self):
            return iter(())

    quiet, _ = build(Quiet)
    assert list(quiet._image_parts) == []
