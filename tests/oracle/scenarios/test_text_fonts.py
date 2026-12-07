"""`pptx.text.fonts`: FontFiles."""

import contextlib
import inspect
import os
import sys

from tests.oracle.fit_kit import (
    environment,
    family,
    head_table,
    name_table,
    relative,
    scratch,
    sfnt,
    styled,
    write,
)
from tests.oracle.harness import scenario
from tests.oracle.text_kit import StrSub


def font_files(m):
    return m.imp("text.fonts").FontFiles


@contextlib.contextmanager
def cache(cls, value):
    """`FontFiles._font_files` set to `value` and restored afterwards."""
    before = cls._font_files
    try:
        cls._font_files = value
        yield
    finally:
        cls._font_files = before


def outcome(call, directory):
    try:
        return ["value", call()]
    except Exception as error:  # noqa: BLE001
        return ["raised", type(error).__name__, relative(error, directory)]


def listed(cls, directory, where=None):
    pairs = cls._iter_font_files_in(directory if where is None else where)
    return [(list(key), relative(path, directory)) for key, path in pairs]


@scenario
def scn_fontfiles_class(m, out):
    cls = font_files(m)
    m.record("class", [cls.__name__, cls.__qualname__, cls.__doc__])
    m.record("mro", [b.__name__ for b in cls.__mro__])
    m.record("signature", str(inspect.signature(cls.find)))
    m.record("doc", cls.find.__doc__)
    for name in (
        "find",
        "_installed_fonts",
        "_font_directories",
        "_iter_font_files_in",
        "_os_x_font_directories",
        "_windows_font_directories",
    ):
        member = vars(cls)[name]
        m.record(
            f"{name} kind",
            [type(member).__name__, str(inspect.signature(getattr(cls, name)))],
        )
    m.record("instance", [vars(cls()), isinstance(hash(cls()), int)])
    m.attempt("instance argument", cls, 1)


@scenario
def scn_fontfiles_find(m, out):
    cls = font_files(m)
    preset = {
        ("X", False, False): "/x",
        ("X", True, False): "/xb",
        (None, False, False): "/none",
    }
    with cache(cls, preset):
        for args in (
            ("X", False, False),
            ("X", 0, 0),
            ("X", 1.0, False),
            (StrSub("X"), False, False),
            (None, False, False),
            ("X", False, True),
            ("NoSuchFamilyXYZ", False, False),
            (42, False, False),
            (["x"], False, False),
            ("X", {}, False),
            ("X", "yes", False),
        ):
            m.attempt(f"find {args!r}", cls.find, *args)
        m.attempt(
            "keywords", lambda: cls.find(family_name="X", is_bold=True, is_italic=False)
        )
        m.attempt("one argument", cls.find, "X")
        m.attempt("four arguments", cls.find, "X", 1, 2, 3)
        m.attempt("through an instance", lambda: cls().find("X", False, False))
        m.record("same dict", cls._font_files is preset)
    for label, value in (("empty", {}), ("list", [1]), ("number", 5), ("falsy", 0)):
        with cache(cls, value):
            m.attempt(f"cache {label}", cls.find, "a", False, False)
    calls: list = []

    class Shadowing(cls):
        _font_files = None

        @classmethod
        def _installed_fonts(sub):
            calls.append(sub.__name__)
            return {("a", 1, 2): "p"}

    with cache(cls, None):
        m.attempt("subclass find", Shadowing.find, "a", 1, 2)
        m.attempt("subclass find again", Shadowing.find, "a", True, 2)
        m.record(
            "subclass cache",
            [calls, vars(Shadowing)["_font_files"], cls._font_files],
        )

    class Inheriting(cls):
        pass

    with cache(cls, preset):
        m.attempt("inherited cache", Inheriting.find, "X", False, False)
        m.record("not shadowed", "_font_files" in vars(Inheriting))


@scenario
def scn_fontfiles_catalogue(m, out):
    """`find` builds the catalogue through the class: directories, files, later files win."""
    cls = font_files(m)
    with scratch() as top:
        write(top, "one/a.ttf", styled("Fam", 0))
        write(top, "one/sub/b.ttf", styled("Fam", 1))
        write(top, "two/c.otf", styled("Fam", 0))
        write(top, "two/d.TTF", styled("Other", 3))
        asked: list = []

        class Local(cls):
            _font_files = None

            @classmethod
            def _font_directories(sub):
                asked.append("directories")
                return [os.path.join(top, name) for name in ("one", "none", "two")]

        class Counting(Local):
            _font_files = None

            @classmethod
            def _iter_font_files_in(sub, directory):
                asked.append(relative(directory, top))
                yield ("Seen", False, False), directory

        m.record(
            "installed",
            sorted(
                [list(k), relative(v, top)] for k, v in Local._installed_fonts().items()
            ),
        )
        m.record("find regular", relative(Local.find("Fam", False, False), top))
        m.record("find bold", relative(Local.find("Fam", True, False), top))
        m.record("find both", relative(Local.find("Other", True, True), top))
        m.record("find seen", relative(Counting.find("Seen", False, False), top))
        m.record("asked", asked)


@scenario
def scn_font_file_keys(m, out):
    cls = font_files(m)
    utf16 = "Fam".encode("utf-16-be")
    named = family("Fam")
    cases = {
        "empty": b"",
        "short": b"abc",
        "noname": sfnt([(b"head", head_table(3))]),
        "regular": styled("Fam", 0),
        "bold": styled("Fam", 1),
        "italic": styled("Fam", 2),
        "bold italic": styled("Fam", 0xFFFF),
        "other bits": styled("Fam", 0xFFFC),
        "nohead": sfnt([(b"name", named)]),
        "shorthead": sfnt([(b"name", named), (b"head", bytes(20))]),
        "head beyond": sfnt([(b"name", named), (b"head", bytes(53))]),
        "truncated records": b"\0\1\0\0\0\5" + bytes(26),
        "bad tag": sfnt([(b"\xff\xfe\xfd\xfc", b"")]),
        "bad tag late": sfnt([(b"name", named), (b"\xc3\x28ab", b"")]),
        "short name": sfnt([(b"name", b"\0\0")]),
        "record count": sfnt([(b"name", name_table([], count=3))]),
        "string beyond": sfnt([(b"name", name_table([(3, 1, 1, utf16)], strings=500))]),
        "empty beyond": sfnt([(b"name", name_table([(3, 1, 1, b"")], strings=500))]),
        "empty string": sfnt([(b"name", name_table([(3, 1, 1, b"")]))]),
        "odd length": sfnt([(b"name", name_table([(3, 1, 4, b"\0F\0")]))]),
        "lone surrogate": sfnt([(b"name", name_table([(0, 3, 9, b"\xd8\0")]))]),
        "low surrogate": sfnt([(b"name", name_table([(0, 3, 1, b"\xdc\0\0A")]))]),
        "surrogate pair": sfnt(
            [(b"name", name_table([(0, 3, 1, b"\xd8\x3d\xde\x00")]))]
        ),
        "byte order mark": sfnt([(b"name", name_table([(3, 1, 1, b"\xfe\xff\0A")]))]),
        "skipped records": sfnt(
            [(b"name", name_table([(1, 1, 1, b"\x8aX"), (2, 0, 1, b"zz")]))]
        ),
        "mac roman": sfnt([(b"name", name_table([(1, 0, 1, bytes(range(128, 256)))]))]),
        "mac roman ascii": sfnt(
            [(b"name", name_table([(1, 0, 1, bytes(range(128)))]))]
        ),
        "precedence": sfnt(
            [
                (
                    b"name",
                    name_table(
                        [
                            (3, 1, 1, "W".encode("utf-16-be")),
                            (1, 0, 1, b"M"),
                            (0, 3, 1, "U1".encode("utf-16-be")),
                            (0, 3, 1, "U2".encode("utf-16-be")),
                        ]
                    ),
                )
            ]
        ),
        "mac over windows": sfnt(
            [
                (
                    b"name",
                    name_table([(3, 1, 1, "W".encode("utf-16-be")), (1, 0, 1, b"M")]),
                )
            ]
        ),
        "no family": sfnt([(b"name", name_table([(3, 1, 2, b"\0x")]))]),
        "later table": sfnt([(b"name", family("A")), (b"name", family("B"))]),
        "later head": sfnt(
            [(b"name", named), (b"head", head_table(1)), (b"head", head_table(2))]
        ),
    }
    for label, data in cases.items():
        with scratch() as top:
            write(top, "a.ttf", data)
            m.record(label, outcome(lambda: listed(cls, top), top))


@scenario
def scn_font_file_walk(m, out):
    cls = font_files(m)
    good = styled("Fam", 0)
    with scratch() as top:
        for name in (
            "z.ttf",
            "A.OTF",
            "b.TtF",
            ".ttf",
            "c.woff",
            "..x.ttf",
            "ttf",
            "d.ttf.bak",
        ):
            write(top, f"walk/{name}", good)
        write(top, "walk/sub/s.ttf", good)
        write(top, "walk/sub/deeper/t.otf", good)
        write(top, "walk/dir.ttf/in.ttf", good)
        write(top, "real/r.ttf", good)
        walk = os.path.join(top, "walk")
        if hasattr(os, "symlink") and sys.platform != "win32":
            os.symlink("../real", os.path.join(walk, "sub", "link"))
        m.record("walk", outcome(lambda: listed(cls, top, walk), top))
        m.record(
            "unnormalised",
            outcome(lambda: listed(cls, top, walk + "/sub/.././/"), top),
        )
        m.record("missing", outcome(lambda: listed(cls, top, walk + "/no"), top))
        m.record("a file", outcome(lambda: listed(cls, top, walk + "/z.ttf"), top))
        m.record("bytes", outcome(lambda: listed(cls, top, os.fsencode(walk)), top))
        m.record("none", outcome(lambda: listed(cls, top, 5), top))
        with contextlib.chdir(top) if hasattr(contextlib, "chdir") else _chdir(top):
            m.record("relative", outcome(lambda: listed(cls, top, "walk/sub"), top))
        if sys.platform != "win32":
            os.symlink("nowhere", os.path.join(top, "real", "broken.ttf"))
            m.record(
                "broken link",
                outcome(lambda: listed(cls, top, os.path.join(top, "real")), top),
            )
        lazy = outcome(lambda: type(iter(cls._iter_font_files_in(top + "/no"))), top)
        m.record("iterates", lazy[0])


@scenario
def scn_font_directory_protocol(m, out):
    """`os.walk` and `os.path.join` call a directory's own methods."""
    cls = font_files(m)
    log: list = []

    class Folder(str):
        def encode(self, *args, **kwargs):
            log.append("encode")
            raise RuntimeError("encode")

        def endswith(self, *args):
            log.append("endswith")
            return super().endswith(*args)

        def startswith(self, *args):
            log.append("startswith")
            return super().startswith(*args)

    with scratch() as top:
        write(top, "walk/a.ttf", styled("Fam", 0))
        write(top, "walk/sub/b.ttf", styled("Fam", 1))
        for label, directory in (
            ("plain", Folder(os.path.join(top, "walk"))),
            ("slash", Folder(os.path.join(top, "walk") + "/")),
        ):
            log.clear()
            m.record(label, outcome(lambda d=directory: listed(cls, top, d), top))
            m.record(f"{label} called", list(log))


@contextlib.contextmanager
def _chdir(path):
    before = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(before)


@scenario
def scn_font_directories(m, out):
    cls = font_files(m)
    real = sys.platform
    try:
        for platform in ("darwin", "darwinX", "win32", "linux", "cygwin", "aix"):
            sys.platform = platform
            for home in ("/h", "/h/", "", None):
                with environment(HOME=home):
                    m.attempt(f"{platform} {home!r}", cls._font_directories)
        sys.platform = "linux"
        with cache(cls, None):
            m.attempt("find on linux", cls.find, "Arial", False, False)
            m.record("nothing cached", cls._font_files)
    finally:
        sys.platform = real
    with environment(HOME="/h"):
        m.attempt("os x", cls._os_x_font_directories)
        m.attempt("windows", cls._windows_font_directories)

    class Own(cls):
        @classmethod
        def _os_x_font_directories(sub):
            return ["mine"]

        @classmethod
        def _windows_font_directories(sub):
            return ["theirs"]

    try:
        for platform in ("darwin", "win32"):
            sys.platform = platform
            m.attempt(f"override {platform}", Own._font_directories)
    finally:
        sys.platform = real


@scenario
def scn_fontfiles_installed(m, out):
    """The catalogue of this machine's fonts; where upstream has no folders, its error."""
    cls = font_files(m)
    with cache(cls, None):
        m.attempt(
            "installed",
            lambda: sorted(
                (list(map(str, key)), path)
                for key, path in cls._installed_fonts().items()
            ),
        )
        m.attempt("absent family", cls.find, "NoSuchFamilyXYZ", False, False)
        m.record("cached", type(cls._font_files).__name__)
