"""`pptx.text.layout`: TextFitter."""

import inspect
import io
import itertools
import os
import pathlib
import sys

from tests.oracle.fit_kit import (
    CARLITO,
    DEJAVU,
    EXTENTS,
    NOTO_ITALIC,
    OBLIQUE,
    SENTENCE,
    environment,
    relative,
    scratch,
    traced,
    write,
)
from tests.oracle.harness import scenario
from tests.oracle.text_kit import StrSub

REPO = pathlib.Path(__file__).resolve().parents[3]
PRIVATE_FONT = REPO / "tests" / "private" / "calibriz.ttf"
# Older Pillow, which uv.lock resolves below Python 3.11, words a path's encoding errors
# differently (DIV-201).
PILLOW_13 = sys.version_info >= (3, 11)

# Extent of "Hello" and height of "Ty" in DejaVu Sans at 18, EMU: probe of
# python-pptx 1.0.2 `layout._rendered_size`, tests/corpus/fonts/DejaVuSans.ttf.
HELLO_18 = 584200
TY_18 = 215900


def fitter(m):
    return m.imp("text.layout").TextFitter


@scenario
def scn_fit_text_boundaries(m, out):
    fit = fitter(m).best_fit_font_size
    for width in (HELLO_18 - 1, HELLO_18, HELLO_18 + 1):
        m.attempt(f"width {width}", fit, "Hello", (width, 914400), 18, DEJAVU)
    for height in (TY_18 - 1, TY_18, TY_18 + 1, 0, -1):
        m.attempt(f"height {height}", fit, "Hello", (914400, height), 18, DEJAVU)
    for lines in (2, 3):
        for height in (TY_18 * lines - 1, TY_18 * lines, TY_18 * lines + 1):
            text = " ".join(["Hello"] * lines)
            m.attempt(
                f"{lines} lines in {height}",
                fit,
                text,
                (HELLO_18, height),
                18,
                DEJAVU,
            )
    for max_size in (1, 2, 17, 18, 19, 22, 40, 96):
        m.attempt(f"max {max_size}", fit, SENTENCE, EXTENTS, max_size, DEJAVU)


@scenario
def scn_fit_text_search_order(m, out):
    fit = fitter(m).best_fit_font_size
    words = "one two three four five six seven eight nine ten eleven twelve"
    for max_size in (1, 2, 3, 4, 5, 7, 8, 18, 33):
        traced(m, f"max {max_size}", fit, words, 1100000, 700000, max_size, DEJAVU)
    for text in ("a", "a b", "a b c", words + " " + words):
        traced(m, f"text {len(text)}", fit, text, 500000, 2000000, 12, DEJAVU)
    traced(m, "nothing by height", fit, words, 5000000, 1, 9, DEJAVU)
    traced(
        m, "a word too wide", fit, "a incomprehensibilities", 200000, 900000, 20, DEJAVU
    )


@scenario
def scn_fit_accents(m, out):
    fit = fitter(m).best_fit_font_size
    for font in (DEJAVU, CARLITO):
        for text in ("ÁÉÍÓÚ ÅÄÖ ŻÓŁĆ", "g̈ q̄ y ̧ Ẫ", "Ty gy Ǻ ǻ", "e\u0301 a\u030a"):
            traced(
                m,
                f"{os.path.basename(font)} {text}",
                fit,
                text,
                900000,
                700000,
                28,
                font,
            )


@scenario
def scn_fit_italic_overhang(m, out):
    fit = fitter(m).best_fit_font_size
    for font in (OBLIQUE, NOTO_ITALIC, DEJAVU):
        for text in ("f", "fff jjj", "Wolf of the half-life", "T f. V,"):
            for width in (250000, 640000, 1300000):
                traced(
                    m,
                    f"{os.path.basename(font)} {text} {width}",
                    fit,
                    text,
                    width,
                    800000,
                    30,
                    font,
                )


@scenario
def scn_fit_kerning_pairs(m, out):
    fit = fitter(m).best_fit_font_size
    for font in (DEJAVU, CARLITO):
        for text in ("AV AV", "To Wa Ye LT", "AVAVAVAV", "r. y, P."):
            for extents in ((596900, 190500), (698500, 215900), (914400, 457200)):
                traced(
                    m,
                    f"{os.path.basename(font)} {text} {extents}",
                    fit,
                    text,
                    *extents,
                    24,
                    font,
                )


@scenario
def scn_best_fit_text_forms(m, out):
    fit = fitter(m).best_fit_font_size
    texts = [
        "  lead and trail  ",
        "tab\tand\nnewline\rreturn\x0bvertical\x0cfeed",
        "file\x1cgroup\x1drecord\x1eunit\x1fseparators",
        "nel\x85nbsp\xa0ogham\u1680en\u2000hair\u200azero\u200bwidth",
        "line\u2028para\u2029narrow\u202fmath\u205fideographic\u3000end",
        "lone \ud800 surrogate a\udfffb",
        "nul\x00inside",
        "astral \U0001f600 text",
        StrSub("a str subclass"),
    ]
    for n, text in enumerate(texts):
        traced(m, f"text {n}", fit, text, 1700000, 3000000, 20, DEJAVU)
    for n, text in enumerate(
        [None, 12, b"", b"  ", b"ab cd", bytearray(b"ab"), ["a"], object()]
    ):
        m.attempt(f"odd {n} {type(text).__name__}", fit, text, EXTENTS, 18, DEJAVU)
    for text in ("", "   ", "\n\t", "\x1c"):
        m.attempt(f"blank {text!r}", fit, text, EXTENTS, 18, DEJAVU)
        m.attempt(f"blank {text!r} missing font", fit, text, EXTENTS, 18, None)


@scenario
def scn_best_fit_max_size_forms(m, out):
    fit = fitter(m).best_fit_font_size

    class Indexed:
        def __int__(self):
            return 7

    sizes = [
        1,
        True,
        False,
        0,
        -1,
        -(10**30),
        18.9,
        "18",
        b"12",
        " 11 ",
        "abc",
        None,
        [],
        Indexed(),
        float("inf"),
        float("nan"),
        10**30,
        2**63,
        32768,
        65535,
        65536,
        10**6,
    ]
    for size in sizes:
        label = f"{type(size).__name__} {size if not isinstance(size, Indexed) else ''}"
        m.attempt(label, fit, "a", (10**15, 10**15), size, DEJAVU)
    m.attempt("huge with a narrow box", fit, "a", EXTENTS, 40000, DEJAVU)
    m.attempt("huge with blank text", fit, " ", EXTENTS, 10**6, None)
    m.attempt("zero before the font", fit, "a", EXTENTS, 0, ["x"])
    m.attempt("text before the font", fit, None, EXTENTS, 5, ["x"])
    m.attempt("size before the text", fit, None, EXTENTS, "x", None)


@scenario
def scn_best_fit_font_file_forms(m, out):
    fit = fitter(m).best_fit_font_size
    data = pathlib.Path(DEJAVU).read_bytes()
    calls: list = []

    class FsPath:
        def __init__(self, path):
            self.path = path

        def __fspath__(self):
            calls.append("fspath")
            return self.path

    class Reader:
        def __init__(self, value):
            self.value = value

        def read(self):
            calls.append("read")
            if isinstance(self.value, BaseException):
                raise self.value
            return self.value

    class Bytes(bytes):
        pass

    forms = [
        ("str subclass", StrSub(DEJAVU)),
        ("bytes", os.fsencode(DEJAVU)),
        ("path", pathlib.Path(DEJAVU)),
        ("fspath", FsPath(DEJAVU)),
        ("fspath bytes", FsPath(os.fsencode(DEJAVU))),
        ("fspath bad", FsPath(12)),
        ("bytes io", io.BytesIO(data)),
        ("reader", Reader(data)),
        ("reader bytes subclass", Reader(Bytes(data))),
        ("reader str", Reader("abc")),
        ("reader none", Reader(None)),
        ("reader int", Reader(5)),
        ("reader empty", Reader(b"")),
        ("reader junk", Reader(b"junk junk junk")),
        ("reader bytearray", Reader(bytearray(data))),
        ("reader memoryview", Reader(memoryview(data))),
        ("reader raises", Reader(OSError("boom"))),
        ("none", None),
        ("object", object()),
        ("int", 12),
        ("list", ["x"]),
        ("tuple of list", (1, [2])),
        ("tuple", (1, 2)),
        ("dict", {}),
        ("empty", ""),
        ("empty bytes", b""),
    ]
    if PILLOW_13:
        forms += [("nul", "a\0b"), ("nul bytes", b"a\0b")]
    # One probed size: a file-like object is read once by both libraries.
    for label, font in forms:
        calls.clear()
        m.attempt(label, fit, "Hello", (10**9, 10**9), 5, font)
        m.record(f"{label} calls", list(calls))
    calls.clear()
    m.attempt("fspath at several sizes", fit, SENTENCE, EXTENTS, 40, FsPath(DEJAVU))
    m.record("fspath calls", list(calls))
    m.attempt(
        "keywords",
        lambda: fit(text="a b", extents=EXTENTS, max_size=18, font_file=DEJAVU),
    )
    m.attempt("one argument short", fit, "a", EXTENTS, 18)
    m.attempt("one argument more", fit, "a", EXTENTS, 18, DEJAVU, 1)
    m.attempt("unknown keyword", lambda: fit("a", EXTENTS, 18, DEJAVU, size=1))


@scenario
def scn_best_fit_font_search(m, out):
    """A path that cannot be opened is looked up by file name in the system font folders."""
    fit = fitter(m).best_fit_font_size
    regular = pathlib.Path(DEJAVU).read_bytes()
    wide = pathlib.Path(DEJAVU).with_name("DejaVuSans-Bold.ttf").read_bytes()
    with scratch() as home:
        for folder in ("Library/Fonts", "data/fonts", "win/fonts"):
            write(home, f"{folder}/zzfit.ttf", regular)
            write(home, f"{folder}/zzboth.otf", wide)
            write(home, f"{folder}/zzboth.ttf", regular)
            write(home, f"{folder}/zzonly.otf", wide)
            write(home, f"{folder}/deep/er/zzdeep.ttf", wide)
            write(home, f"{folder}/zzbad.ttf", b"not a font")
        write(home, "elsewhere/zzfit.ttf", wide)
        write(home, "elsewhere/zzbad2.ttf", b"not a font")
        names = [
            "zzfit.ttf",
            "/nowhere/zzfit.ttf",
            "zzfit",
            "/nowhere/zzfit",
            "zzboth",
            "zzonly",
            "zzonly.ttf",
            "zzdeep.ttf",
            "ZZFIT.ttf",
            "zzbad.ttf",
            "/nowhere/zzbad",
            "zzfit.ttf/",
            os.path.join(home, "elsewhere", "zzfit.ttf"),
            os.path.join(home, "elsewhere", "zzbad2.ttf"),
            os.path.join(home, "elsewhere"),
            pathlib.Path("/nowhere/zzfit.ttf"),
            b"/nowhere/zzfit.ttf",
            b"zzfit",
        ]
        if PILLOW_13:
            names.append("\udcff.ttf")
        with environment(
            HOME=home,
            XDG_DATA_HOME=os.path.join(home, "data"),
            XDG_DATA_DIRS=os.path.join(home, "none"),
            WINDIR=os.path.join(home, "win"),
        ):
            for name in names:
                label = relative(name, home)
                log: list = []
                try:
                    size = fit(SENTENCE, EXTENTS, 40, name)
                except Exception as error:  # noqa: BLE001
                    log = [type(error).__name__, relative(error, home)]
                else:
                    log = [size]
                m.record(label, log)


@scenario
def scn_best_fit_windows_names(m, out):
    """On Windows, Pillow reads a file whose name is not ASCII instead of handing FreeType it."""
    fit = fitter(m).best_fit_font_size
    data = pathlib.Path(DEJAVU).read_bytes()
    real = sys.platform
    with scratch() as top:
        write(top, "fonts/zz\u0142.ttf", data)
        write(top, "fonts/zzplain.ttf", data)
        with environment(WINDIR=top):
            try:
                sys.platform = "win32"
                for name in (
                    os.path.join(top, "fonts", "zz\u0142.ttf"),
                    os.fsencode(os.path.join(top, "fonts", "zz\u0142.ttf")),
                    "/nowhere/zz\u0142.ttf",
                    "zz\u0142",
                    "/nowhere/zzplain.ttf",
                    "/nowhere/zzmissing\u0142.ttf",
                ):
                    label = relative(name, top)
                    try:
                        m.record(label, fit(SENTENCE, EXTENTS, 40, name))
                    except Exception as error:  # noqa: BLE001
                        context = type(error.__context__).__name__
                        m.record(
                            label,
                            [type(error).__name__, relative(error, top), context],
                        )
            finally:
                sys.platform = real


@scenario
def scn_best_fit_text_limit(m, out):
    """Pillow refuses to measure more than 1,000,000 characters, after loading the font."""
    fit = fitter(m).best_fit_font_size
    huge = (10**12, 10**12)
    data = pathlib.Path(DEJAVU).read_bytes()
    for label, text, font in (
        ("at the limit", "x" * 1_000_000, DEJAVU),
        ("one word over", "x" * 1_000_001, DEJAVU),
        ("two words over", "x" * 500_000 + " " + "x" * 500_000, DEJAVU),
        ("surrogates over", "\ud800" * 1_000_001, DEJAVU),
        ("read over", "x" * 1_000_001, io.BytesIO(data)),
        ("missing font", "x" * 1_000_001, "/nowhere/zz-no-such.ttf"),
    ):
        m.attempt(label, fit, text, huge, 1, font)


@scenario
def scn_best_fit_cache_keys(m, out):
    """Unequal `font_file` objects load their own fonts, also for one path."""
    fit = fitter(m).best_fit_font_size
    wide = pathlib.Path(DEJAVU).read_bytes()
    narrow = pathlib.Path(CARLITO).read_bytes()
    for label, again in (
        ("path", pathlib.Path),
        ("bytes", os.fsencode),
    ):
        with scratch() as top:
            target = write(top, "a.ttf", wide)
            m.attempt(f"{label} first", fit, "MMMM", (10**9, 10**9), 18, target)
            os.replace(write(top, "b.ttf", narrow), target)
            m.attempt(
                f"{label} other key", fit, "MMMM", (800000, 10**9), 18, again(target)
            )


@scenario
def scn_best_fit_path_conversions(m, out):
    """A path is converted in C: the methods of a `str` or `bytes` subclass stay uncalled,
    except the two `FreeTypeFont` calls on Windows."""
    fit = fitter(m).best_fit_font_size
    log: list = []

    class Encoded(str):
        def encode(self, *args, **kwargs):
            log.append("encode")
            raise RuntimeError("encode")

    class Decoded(bytes):
        def decode(self, *args, **kwargs):
            log.append("decode")
            raise RuntimeError("decode")

    class FsPath:
        def __init__(self, path):
            self.path = path

        def __fspath__(self):
            return self.path

    data = pathlib.Path(DEJAVU).read_bytes()

    def run(label, wrap, there=True):
        """`wrap` of a path no earlier call has seen: python-pptx keeps its fonts."""
        with scratch() as top:
            path = os.path.join(top, "zz-fit.ttf")
            if there:
                write(top, "zz-fit.ttf", data)
            log.clear()
            try:
                got = ["value", fit("a", (10**9, 10**9), 3, wrap(path))]
            except Exception as error:  # noqa: BLE001
                got = ["raised", type(error).__name__, relative(error, top)]
            m.record(label, [got, list(log)])

    run("str", Encoded)
    run("bytes", lambda path: Decoded(os.fsencode(path)))
    run("fspath str", lambda path: FsPath(Encoded(path)))
    run("fspath bytes", lambda path: FsPath(Decoded(os.fsencode(path))))
    run("str missing", Encoded, there=False)
    run("bytes missing", lambda path: Decoded(os.fsencode(path)), there=False)
    real = sys.platform
    try:
        sys.platform = "win32"
        run("windows str", Encoded)
        run("windows bytes", lambda path: Decoded(os.fsencode(path)))
    finally:
        sys.platform = real


@scenario
def scn_best_fit_font_protocol(m, out):
    """The calls on the `font_file` object: the cache's hashes, comparisons and the test
    for a path."""
    fit = fitter(m).best_fit_font_size
    data = pathlib.Path(DEJAVU).read_bytes()
    log: list = []
    made = itertools.count(7_000_000)

    class Reader:
        def __init__(self, fail=None):
            self.fail = fail
            self.hashes = 0
            # python-pptx keeps its fonts: a hash of its own meets no earlier reader.
            self.number = next(made)

        def __hash__(self):
            self.hashes += 1
            log.append("hash")
            if self.hashes == self.fail:
                raise RuntimeError(f"hash {self.fail}")
            return self.number

        def __eq__(self, other):
            log.append("eq")
            return self is other

        def read(self):
            log.append("read")
            return data

    for fail in (None, 1, 2, 3, 4, 5, 8):
        log.clear()
        m.attempt(f"hash {fail}", fit, "a b", (200000, 10**9), 4, Reader(fail))
        m.record(f"hash {fail} calls", list(log))

    class Claims:
        """Says it is a `str` through `__class__`, which `isinstance` asks."""

        def __init__(self, claimed):
            self.claimed = claimed

        @property
        def __class__(self):
            log.append("__class__")
            return self.claimed

        def read(self):
            log.append("read")
            return data

    for claimed in (str, bytes, os.PathLike, int):
        log.clear()
        m.attempt(
            f"claims {claimed.__name__}",
            fit,
            "a",
            (10**9, 10**9),
            3,
            Claims(claimed),
        )
        m.record(f"claims {claimed.__name__} calls", list(log))


@scenario
def scn_best_fit_item_protocol(m, out):
    """What the search reads from the fitter, in order, and each time it asks the text to
    split."""
    base = fitter(m)
    log: list = []

    class Logged(base):
        def __getitem__(self, index):
            log.append(index)
            return super().__getitem__(index)

    class Text:
        def __init__(self, fail=None):
            self.fail = fail
            self.splits = 0

        def split(self):
            self.splits += 1
            log.append("split")
            if self.splits == self.fail:
                raise RuntimeError(f"split {self.fail}")
            return ["one", "two", "three", "four"]

    for label, text in (
        ("str", "one two three four"),
        ("object", Text()),
        ("split fails second", Text(2)),
        ("split fails third", Text(3)),
    ):
        log.clear()
        m.attempt(label, Logged.best_fit_font_size, text, (3000000, 300000), 30, DEJAVU)
        m.record(f"{label} calls", list(log))


@scenario
def scn_textfitter_value(m, out):
    cls = fitter(m)
    value = cls("ls", (1, 2), "ff")
    m.record(
        "value",
        [
            tuple(value),
            len(value),
            repr(value),
            value == ("ls", 1, 2, "ff"),
            value != ("ls", 1, 2, "ff"),
            hash(value) == hash(("ls", 1, 2, "ff")),
            "ls" in value,
            value[1:],
            vars(value),
        ],
    )
    m.record("class", [cls.__name__, cls.__qualname__, cls.__doc__])
    m.record("bases", [b.__name__ for b in cls.__bases__])
    m.record("mro", [b.__name__ for b in cls.__mro__])
    m.record("signature", str(inspect.signature(cls.best_fit_font_size)))
    m.record("new signature", str(inspect.signature(cls.__new__)))
    m.record("doc", cls.best_fit_font_size.__doc__)
    m.record(
        "kinds",
        [
            type(vars(cls)["__new__"]).__name__,
            type(vars(cls)["best_fit_font_size"]).__name__,
        ],
    )
    m.attempt(
        "keywords",
        lambda: tuple(cls(line_source="a", extents=(3, 4), font_file="f")),
    )
    pulled: list = []

    def endless():
        for n in itertools.count():
            pulled.append(n)
            yield n

    for label, extents in (
        ("one", (1,)),
        ("three", (1, 2, 3)),
        ("number", 5),
        ("none", None),
        ("str", "ab"),
        ("dict", {"w": 1, "h": 2}),
        ("one shot", iter((1, 2))),
        ("endless", endless()),
    ):
        m.attempt(label, lambda e=extents: tuple(cls("ls", e, "f")))
    m.record("pulled", pulled)
    m.attempt("too few", cls, "a")
    m.attempt("too many", cls, 1, (1, 2), 3, 4)
    m.attempt("no arguments", cls)
    m.attempt("fit without arguments", cls.best_fit_font_size)
    m.attempt("unpack before size", cls.best_fit_font_size, "a", (1,), "x", None)

    class Sub(cls):
        def __new__(subclass, line_source, extents, font_file):
            m.record("subclass new", [str(subclass.__name__), extents])
            return super().__new__(subclass, line_source, (extents[0], 0), font_file)

    m.attempt("subclass fit", Sub.best_fit_font_size, "a", EXTENTS, 6, DEJAVU)
    m.record("subclass instance", tuple(Sub("a", (1, 2), "f"))[1:])


@scenario
def scn_best_fit_extent_forms(m, out):
    fit = fitter(m).best_fit_font_size
    for label, extents in (
        ("floats", (1828800.5, 914400.0)),
        ("huge", (10**30, 10**30)),
        ("infinite", (float("inf"), float("inf"))),
        ("nan width", (float("nan"), 1)),
        ("nan height", (10**9, float("nan"))),
        ("strings", ("a", "b")),
        ("none width", (None, 1)),
        ("none height", (10**9, None)),
        ("negative", (-1, -1)),
        ("negative height", (10**9, -1)),
        ("one", (1, 1)),
        ("three", (1, 2, 3)),
        ("iterator", iter(EXTENTS)),
    ):
        m.attempt(label, fit, "Hello world", extents, 18, DEJAVU)


@scenario
def scn_best_fit_calibriz(m, out):
    """The private lane: the font python-pptx's own tests measure."""
    if not PRIVATE_FONT.is_file():
        if "RUSTY_PPTX_SKIP_PRIVATE_LANE" in os.environ:
            m.record("private lane", "skipped")
            return
        raise RuntimeError(
            f"{PRIVATE_FONT} is absent: run scripts/vendor_upstream.py "
            "or set RUSTY_PPTX_SKIP_PRIVATE_LANE=1"
        )
    fit = fitter(m).best_fit_font_size
    font = str(PRIVATE_FONT)
    for text in (SENTENCE, "AV AV", "ÁÉÍÓÚ ŻÓŁĆ", "Wolf of the half-life " * 6):
        for extents in ((914400, 457200), (2743200, 1828800), (5486400, 914400)):
            traced(m, f"{text[:20]} {extents}", fit, text, *extents, 40, font)
