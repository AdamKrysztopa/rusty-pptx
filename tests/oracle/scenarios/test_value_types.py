"""Value types needing no package: RGBColor, PackURI, CaseInsensitiveDict."""

import pickle

from tests.oracle.harness import scenario

PARTNAMES = (
    "/",
    "/ppt/presentation.xml",
    "/ppt/slides/slide1.xml",
    "/ppt/slides/slide21.xml",
    "/ppt/media/image42.png",
    "/ppt/media/image.PnG",
    "/ppt/,foo,grob!.xml",
    "/a/b.c.d",
    "/ppt/slides/slide",
    "/ppt/slides/42.xml",
    "/ppt/x/",
    "/[Content_Types].xml",
    "/ppt//double.xml",
)
BASES = ("/", "/ppt", "/ppt/slides", "/x/y", "/ppt/slides/")


@scenario
def scn_rgbcolor(m, out):
    color = m.imp("dml.color")
    cls = color.RGBColor
    m.record("mro", cls.__mro__)
    for args in ((0, 0, 0), (255, 255, 255), (1, 2, 3), (True, False, True)):
        value = m.record(f"RGBColor{args}", cls(*args))
        m.record(f"str{args}", str(value))
        m.record(f"repr{args}", repr(value))
        m.relate(f"vs tuple{args}", value, tuple(args))
        m.record(f"from_string(str){args}", cls.from_string(str(value)))
    for args in (
        (256, 0, 0),
        (-1, 0, 0),
        (1.0, 2, 3),
        ("1", 2, 3),
        (None, 0, 0),
        (2**64, 0, 0),
    ):
        m.attempt(f"RGBColor{args!r}", cls, *args)
    m.attempt("RGBColor(1, 2)", cls, 1, 2)
    for text in (
        "3C2F80",
        "3c2f80",
        "000000",
        "FFFFFF",
        "XYZ123",
        "12",
        "1234567",
        " 1 2 3",
        "",
    ):
        m.attempt(f"from_string({text!r})", cls.from_string, text)
    m.attempt("from_string(None)", cls.from_string, None)
    m.attempt("pickle", lambda: pickle.loads(pickle.dumps(cls(1, 2, 3))))
    m.attempt(
        "tuple ops", lambda: (cls(1, 2, 3)[1], len(cls(1, 2, 3)), cls(1, 2, 3) + (4,))
    )
    return str(cls(0x3C, 0x2F, 0x80))


@scenario
def scn_packuri_methods(m, out):
    packuri = m.imp("opc.packuri")
    cls = packuri.PackURI
    m.record("mro", cls.__mro__)
    m.record("PACKAGE_URI", packuri.PACKAGE_URI)
    m.record("CONTENT_TYPES_URI", packuri.CONTENT_TYPES_URI)
    for name in PARTNAMES:
        uri = m.record(name, cls(name))
        for prop in ("baseURI", "ext", "filename", "idx", "membername", "rels_uri"):
            m.attempt(f"{name}.{prop}", getattr, uri, prop)
        for base in BASES:
            m.attempt(f"{name}.relative_ref({base!r})", uri.relative_ref, base)
        m.relate(f"{name} vs str", uri, name)
        m.attempt(f"{name} pickled", lambda u=uri: pickle.loads(pickle.dumps(u)))
    for base, ref in (
        ("/ppt/slides", "../slideLayouts/slideLayout1.xml"),
        ("/ppt", "slides/slide1.xml"),
        ("/", "ppt/presentation.xml"),
        ("/ppt/slides", "./slide2.xml"),
        ("/ppt/slides", "/abs/x.xml"),
        ("/", "../../x.xml"),
        ("/ppt", ""),
        ("ppt", "x.xml"),
    ):
        m.attempt(f"from_rel_ref({base!r}, {ref!r})", cls.from_rel_ref, base, ref)
    for bad in ("ppt/x.xml", "", None, 42):
        m.attempt(f"PackURI({bad!r})", cls, bad)
    m.attempt("relative_ref(None)", cls("/a/b.xml").relative_ref, None)
    m.record("filename regex", cls._filename_re.pattern)
    return cls("/ppt/slides/slide1.xml").rels_uri


@scenario
def scn_case_insensitive_dict(m, out):
    cls = m.imp("opc.shared").CaseInsensitiveDict
    m.record("mro", cls.__mro__)
    d = cls()
    d["Foo"] = 1
    d["BAR"] = 2
    m.record("dict", d)
    m.record("contains FOO", "FOO" in d)
    m.record("contains baz", "baz" in d)
    m.attempt("getitem fOo", d.__getitem__, "fOo")
    m.attempt("getitem missing", d.__getitem__, "Missing")
    m.record("get Foo", d.get("Foo"))
    m.attempt("setitem int", d.__setitem__, 1, 3)
    m.attempt("contains int", d.__contains__, 1)
    m.attempt("getitem int", d.__getitem__, 1)
    m.record("setitem returns", d.__setitem__("Q", 4))
    built = cls({"A": 1})
    m.attempt("constructed key", built.__getitem__, "A")
    m.record("constructed contains", "A" in built)
    m.relate("vs dict", d, {"foo": 1, "bar": 2, "q": 4})
    return sorted(d)
