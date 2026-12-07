"""`pptx.Presentation`, `pptx.api` and `pptx.presentation.Presentation`: opening, saving and
the slide size."""

import io
import os
import pathlib
import shutil
from typing import ClassVar

from tests.oracle import decks
from tests.oracle.harness import scenario

DECK = "minimal.pptx"


def describe(prs):
    return [
        type(prs),
        prs.slide_width,
        prs.slide_height,
        str(prs.part.partname),
        prs.part.content_type,
    ]


def scratch(out, name):
    """A path in the job's output directory for an input the scenario removes afterwards, so
    no stray file is left to be taken for a saved package."""
    return os.path.join(out, name)


def remove(*paths):
    for path in paths:
        if os.path.isdir(path):
            shutil.rmtree(path)
        elif os.path.exists(path):
            os.remove(path)


class WriteOnly:
    """A stream with `write` and nothing else, as a socket wrapper might be."""

    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(bytes(data))
        return len(data)

    def flush(self):
        pass


class Failing:
    def __init__(self, after):
        self.after = after
        self.sent = 0
        self.closed = False

    def close(self):
        self.closed = True

    def write(self, data):
        self.sent += len(data)
        if self.sent > self.after:
            raise OSError("disk full")
        return len(data)

    def flush(self):
        pass


@scenario
def scn_open_targets(m, out):
    Presentation = m.root.Presentation
    path = m.fixture(DECK)
    m.record("default", describe(Presentation()))
    m.record("None", describe(Presentation(None)))
    m.record("keyword", describe(Presentation(pptx=path)))
    m.record("str", describe(Presentation(path)))
    m.record("Path", describe(Presentation(pathlib.Path(path))))
    with open(path, "rb") as f:
        m.record("binary file", describe(Presentation(f)))
        m.record("file stays open", not f.closed)
    with open(path, "rb") as f:
        data = f.read()
    stream = io.BytesIO(data)
    m.record("stream", describe(Presentation(stream)))
    m.record("stream stays open", not stream.closed)
    positioned = io.BytesIO(data)
    positioned.seek(300)
    m.record("positioned stream", describe(Presentation(positioned)))
    folder = scratch(out, "extracted")
    decks.extracted(path, folder)
    try:
        m.record("directory", describe(Presentation(folder)))
        prs = Presentation(folder)
        prs.save(f"{out}/from-directory.pptx")
    finally:
        remove(folder)
    for label, source in (("default", None), ("str", path)):
        Presentation(source).save(f"{out}/open-{label}.pptx")
    m.record("macro-enabled", describe(Presentation(m.fixture("act-props.pptm"))))


@scenario
def scn_missing_str_path(m, out):
    Presentation = m.root.Presentation
    path = m.fixture(DECK)
    m.attempt("missing", Presentation, path + ".missing")
    m.attempt("missing relative", Presentation, "no/such/deck.pptx")
    m.attempt("empty string", Presentation, "")
    m.attempt("directory without package", Presentation, out)
    m.attempt("bytes path", Presentation, path.encode())
    m.attempt("int", Presentation, 7)


@scenario
def scn_missing_path_obj(m, out):
    Presentation = m.root.Presentation
    path = m.fixture(DECK)
    m.attempt("missing Path", Presentation, pathlib.Path(path + ".missing"))
    m.attempt("Path of directory", Presentation, pathlib.Path(out))


@scenario
def scn_bad_zip_bytesio(m, out):
    Presentation = m.root.Presentation
    with open(m.fixture(DECK), "rb") as f:
        data = f.read()
    m.attempt("not a zip", Presentation, io.BytesIO(b"this is not a zip file"))
    m.attempt("empty stream", Presentation, io.BytesIO())
    m.attempt("truncated", Presentation, io.BytesIO(data[: len(data) // 2]))
    m.attempt("head only", Presentation, io.BytesIO(data[:30]))
    text = scratch(out, "text.pptx")
    with open(text, "w") as f:
        f.write("plain text")
    try:
        m.attempt("text file", Presentation, text)
    finally:
        remove(text)


@scenario
def scn_not_presentation(m, out):
    Presentation = m.root.Presentation
    word = scratch(out, "word.docx")
    decks.docx(word)
    try:
        m.attempt("docx path", Presentation, word)
        m.attempt("docx Path", Presentation, pathlib.Path(word))
        with open(word, "rb") as f:
            blob = f.read()
        m.attempt("docx stream", Presentation, io.BytesIO(blob))
    finally:
        remove(word)


@scenario
def scn_main_part_types(m, out):
    Presentation = m.root.Presentation
    src = m.fixture(DECK)
    made = []
    try:
        for label, content_type in (
            ("template", decks.TEMPLATE_CT),
            ("slideshow", decks.SLIDESHOW_CT),
            ("word", decks.WORD_CT),
            ("made up", "application/x-made-up"),
        ):
            path = scratch(out, f"{label.replace(' ', '-')}.pptx")
            made.append(path)
            decks.with_main_type(src, path, content_type)
            m.attempt(label, Presentation, path)
        m.record("macro-enabled", describe(Presentation(m.fixture("act-props.pptm"))))
    finally:
        remove(*made)


@scenario
def scn_save_targets(m, out):
    Presentation = m.root.Presentation
    prs = Presentation(m.fixture(DECK))
    prs.save(f"{out}/to-str.pptx")
    prs.save(pathlib.Path(out) / "to-path.pptx")
    stream = io.BytesIO()
    m.record("save returns", prs.save(stream))
    m.record("stream stays open", not stream.closed)
    m.record("stream position at end", stream.tell() == len(stream.getvalue()))
    pathlib.Path(f"{out}/to-bytesio.pptx").write_bytes(stream.getvalue())
    again = io.BytesIO()
    prs.save(again)
    m.record("second save", len(again.getvalue()) == len(stream.getvalue()))
    writer = WriteOnly()
    prs.save(writer)
    pathlib.Path(f"{out}/to-write-only.pptx").write_bytes(b"".join(writer.chunks))
    prefix = io.BytesIO(b"HEAD")
    prefix.seek(0, 2)
    prs.save(prefix)
    m.record("stream with content before", prefix.getvalue()[:4])
    with open(f"{out}/to-open-file.pptx", "wb") as f:
        prs.save(f)
        m.record("open file stays open", not f.closed)
    same = f"{out}/same-path.pptx"
    shutil.copy(m.fixture(DECK), same)
    reopened = Presentation(same)
    reopened.save(same)
    m.record("same path", describe(Presentation(same)))
    reopened.save(same)
    m.record("same path twice", describe(Presentation(same)))
    m.attempt("save None", prs.save, None)
    m.attempt("save int", prs.save, 7)
    m.attempt("save no argument", prs.save)
    m.attempt("save keyword", prs.save, file=f"{out}/by-keyword.pptx")
    m.attempt("save to object without write", prs.save, object())


@scenario
def scn_save_after_failure(m, out):
    Presentation = m.root.Presentation
    prs = Presentation(m.fixture(DECK))
    m.attempt("missing directory", prs.save, f"{out}/no/such/dir/x.pptx")
    m.attempt("directory", prs.save, out)
    failing = Failing(2000)
    m.attempt("failing stream", prs.save, failing)
    m.record("failing stream stays open", not failing.closed)
    m.attempt("failing at once", prs.save, Failing(0))
    prs.save(f"{out}/after-failure.pptx")
    m.record("still reads", describe(prs))
    stream = io.BytesIO()
    prs.save(stream)
    pathlib.Path(f"{out}/after-failure-stream.pptx").write_bytes(stream.getvalue())


@scenario
def scn_slide_size_read(m, out):
    Presentation = m.root.Presentation
    for name in (
        DECK,
        "test.pptx",
        "prs-properties.pptx",
        "sld-slides.pptx",
        "act-props.pptm",
    ):
        prs = Presentation(m.fixture(name))
        width, height = prs.slide_width, prs.slide_height
        m.record(name, [type(width), width, type(height), height])
        m.record(
            f"{name} again", [prs.slide_width is prs.slide_width, width == 9144000]
        )
    path = scratch(out, "no-size.pptx")
    decks.drop_slide_size(m.fixture(DECK), path)
    try:
        prs = Presentation(path)
        m.record("no sldSz", [prs.slide_width, prs.slide_height])
    finally:
        remove(path)


@scenario
def scn_slide_size_write(m, out):
    Presentation = m.root.Presentation
    util = m.imp("util")
    prs = Presentation(m.fixture(DECK))
    for label, value in (
        ("lower bound", 914400),
        ("upper bound", 51206400),
        ("Inches", util.Inches(4)),
        ("Emu", util.Emu(5143500)),
        ("Pt", util.Pt(720)),
        ("bool-like", 914400),
    ):
        prs.slide_width = value
        prs.slide_height = value
        m.record(label, [type(prs.slide_width), prs.slide_width, prs.slide_height])
    for label, value in (
        ("below", 914399),
        ("above", 51206401),
        ("zero", 0),
        ("negative", -1),
        ("2**63", 2**63),
        ("10**30", 10**30),
        ("float", 914400.0),
        ("fractional", 1.5),
        ("str", "914400"),
        ("bytes", b"914400"),
        ("None", None),
        ("True", True),
        ("list", []),
        ("tuple", (914400,)),
        ("Length subclass", util.Length(914399)),
    ):
        m.attempt(f"width {label}", setattr, prs, "slide_width", value)
        m.attempt(f"height {label}", setattr, prs, "slide_height", value)
        m.record(f"after {label}", [prs.slide_width, prs.slide_height])

    class Counted(int):
        calls: ClassVar[list] = []

        def __int__(self):
            Counted.calls.append("int")
            raise RuntimeError("int must not be called")

        def __index__(self):
            Counted.calls.append("index")
            return int(self.real)

    for label, value in (("in range", Counted(914400)), ("below", Counted(5))):
        m.attempt(f"width {label} with __int__", setattr, prs, "slide_width", value)
        m.record(f"callbacks {label}", [list(Counted.calls), prs.slide_width])
        Counted.calls.clear()
    prs.slide_width = util.Inches(4)
    prs.slide_height = util.Inches(3)
    prs.save(f"{out}/resized.pptx")
    m.record("reopened", describe(Presentation(f"{out}/resized.pptx")))


@scenario
def scn_slide_size_missing_element(m, out):
    Presentation = m.root.Presentation
    util = m.imp("util")
    path = scratch(out, "no-size.pptx")
    decks.drop_slide_size(m.fixture(DECK), path)
    try:
        prs = Presentation(path)
        m.attempt(
            "invalid width on a deck without sldSz", setattr, prs, "slide_width", 5
        )
        m.attempt(
            "element added by the failed assignment", getattr, prs, "slide_height"
        )
        prs = Presentation(path)
        prs.slide_height = util.Inches(2)
        m.attempt("height only", lambda: [prs.slide_width, prs.slide_height])
        prs.save(f"{out}/height-only.pptx")
        prs = Presentation(path)
        prs.slide_width = util.Inches(3)
        prs.slide_height = util.Inches(3)
        m.record("both", [prs.slide_width, prs.slide_height])
        prs.save(f"{out}/both.pptx")
    finally:
        remove(path)


@scenario
def scn_slide_size_damaged(m, out):
    Presentation = m.root.Presentation
    made = []
    try:
        for label, attrs in (
            ("no cx", 'cy="6858000"'),
            ("no cy", 'cx="9144000"'),
            ("text", 'cx="wide" cy="6858000"'),
            ("float text", 'cx="9144000.5" cy="6858000"'),
            ("negative", 'cx="-5" cy="6858000"'),
            ("zero", 'cx="0" cy="0"'),
            ("huge", f'cx="{10**30}" cy="6858000"'),
            ("spaces", 'cx=" 914400 " cy="1_000_000"'),
            ("empty", 'cx="" cy=""'),
            ("4300 digits", f'cx="{"1" * 4300}" cy="6858000"'),
            ("4301 digits", f'cx="{"1" * 4301}" cy="6858000"'),
            ("4301 digits with zeros", f'cx="{"0" * 4300}1" cy="6858000"'),
            ("4300 digits with zeros", f'cx="{"0" * 4299}1" cy="{"0" * 4301}7"'),
            ("unicode digits", f'cx="{chr(0x661) * 4301}" cy="6858000"'),
            ("underscores", f'cx="{"1_" * 2200}1" cy="6858000"'),
        ):
            path = scratch(out, f"{label.replace(' ', '-')}.pptx")
            made.append(path)
            decks.slide_size_attrs(m.fixture(DECK), path, attrs)
            prs = Presentation(path)
            m.attempt(f"{label} width", getattr, prs, "slide_width")
            m.attempt(f"{label} height", getattr, prs, "slide_height")
            m.attempt(f"{label} set width", setattr, prs, "slide_width", 914400)
            m.attempt(f"{label} width after set", getattr, prs, "slide_width")
    finally:
        remove(*made)


@scenario
def scn_presentation_object(m, out):
    Presentation = m.root.Presentation
    shared = m.imp("shared")
    oxml = m.imp("oxml")
    klass = m.imp("presentation").Presentation
    prs = Presentation(m.fixture(DECK))
    m.record("class", [type(prs), type(prs).__mro__])
    m.record("class is module class", type(prs) is klass)
    m.record("factory is API", m.root.Presentation is m.imp("api").Presentation)
    m.record("__all__", m.root.__all__)
    m.record("part", [type(prs.part), prs.part is prs.part])
    m.record("presentation of part is itself", prs.part.presentation is prs)
    m.record(
        "element", [prs.element is prs._element, prs._element is prs.part._element]
    )
    m.record("core_properties cached", prs.core_properties is prs.core_properties)
    m.record(
        "core_properties is the package's",
        prs.core_properties is prs.part.core_properties,
    )
    other = klass(prs._element, prs.part)
    m.relate("same element, other proxy", prs, other)
    m.relate("same object", prs, prs)
    stranger = Presentation(m.fixture(DECK))
    m.relate("other deck", prs, stranger)
    m.record("eq non-proxy", [prs == 1, prs != 1, prs == None, prs != None])
    element = oxml.parse_xml(
        '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldSz cx="914400" cy="1828800"/></p:presentation>'
    )
    bare = klass(element, None)
    m.record(
        "bare",
        [bare.slide_width, bare.slide_height, bare.part, bare._element is element],
    )
    bare.slide_width = 1828800
    m.record("bare set", str(element.xml))
    m.attempt("bare core_properties", getattr, bare, "core_properties")
    m.attempt("bare save", bare.save, io.BytesIO())
    m.attempt("construct without arguments", klass)
    m.attempt("construct with one argument", klass, element)
    m.attempt("construct with three arguments", klass, element, None, None)
    unbuilt = klass.__new__(klass)
    m.attempt("element before init", getattr, unbuilt, "_element")
    m.attempt("part before init", getattr, unbuilt, "part")
    m.attempt("width before init", getattr, unbuilt, "slide_width")
    m.attempt("eq before init", lambda: unbuilt == prs)
    proxy = shared.PartElementProxy(element, "part")
    m.record(
        "PartElementProxy", [proxy.part, proxy.element is element, type(proxy).__mro__]
    )
    m.attempt("PartElementProxy one argument", shared.PartElementProxy, element)
    plain = shared.ElementProxy(element)
    m.record("ElementProxy", [plain.element is element, plain == proxy, plain != proxy])
    m.attempt("ElementProxy none", shared.ElementProxy)
    m.attempt("unhashable", hash, prs)
    m.record(
        "hash attribute",
        [
            type(prs).__hash__ is None,
            klass.__hash__ is None,
            shared.PartElementProxy.__hash__ is None,
            shared.ElementProxy.__hash__ is None,
            isinstance(prs, __import__("collections.abc").abc.Hashable),
        ],
    )
    m.record(
        "names",
        [
            klass.__name__,
            klass.__module__.split(".", 1)[1],
            shared.ElementProxy.__name__,
        ],
    )
    m.attempt("unexpected keyword before count", klass, None, None, None, unknown=1)
    m.attempt("multiple values before count", klass, None, None, None, part=None)
    m.attempt("keyword for a positional", klass, None, element=None)
    m.attempt("unexpected keyword", klass, None, None, unknown=1)
    m.attempt("proxy unexpected keyword", shared.ElementProxy, None, unknown=1)
    m.attempt("proxy too many", shared.ElementProxy, None, None, unknown=1)
    m.attempt("proxy multiple values", shared.ElementProxy, None, element=None)

    class Masked(klass):
        _element = property(lambda self: None, lambda self, value: None)

    class Echo(klass):
        @property
        def _element(self):
            Echo.log.append("get")
            return self.__dict__["_x"]

        @_element.setter
        def _element(self, value):
            self.__dict__["_x"] = value

        log: ClassVar[list] = []

    token = object()
    m.record("masked eq", [Masked(None, None) == Masked(object(), None)])
    m.record("masked ne", [Masked(None, None) != Masked(object(), None)])
    a, b = Echo(token, None), Echo(token, None)
    m.record("override eq", [a == b, a != b, list(Echo.log)])
    m.record(
        "override against plain", [a == klass(token, None), klass(token, None) == a]
    )
    sub = type("Sub", (klass,), {})(element, None)
    m.record("subclass", [sub.slide_width, sub == bare])
    sub.extra = sub
    m.record("instance attributes", sub.extra is sub)
    m.record("weakref", __import__("weakref").ref(prs)() is prs)
    m.record("Emu width type", type(prs.slide_width) is m.imp("util").Emu)


@scenario
def scn_factory_arguments(m, out):
    Presentation = m.root.Presentation
    path = m.fixture(DECK)
    m.attempt("two arguments", Presentation, path, path)
    m.attempt("unknown keyword", Presentation, name=path)
    m.attempt("positional and keyword", Presentation, path, pptx=path)
    m.record("same presentation twice", Presentation(path) is Presentation(path))
    prs = Presentation(path)
    m.record("package identity", prs.part.package is prs.part.package)
    m.record("package class", type(prs.part.package))
    m.record("main document part", prs.part.package.presentation_part is prs.part)
    parameters = __import__("inspect").signature(Presentation).parameters.values()
    m.record("API parameters", [(p.name, p.kind.name, p.default) for p in parameters])


@scenario
def scn_packuri_of_parts(m, out):
    Presentation = m.root.Presentation
    packuri = m.imp("opc.packuri").PackURI
    prs = Presentation(m.fixture(DECK))
    for label, part in (("presentation", prs.part), ("core", prs.core_properties)):
        uri = part.partname
        m.record(
            f"{label} partname",
            [
                type(uri),
                type(uri).__mro__,
                uri,
                uri.baseURI,
                uri.ext,
                uri.filename,
                uri.idx,
                uri.membername,
                uri.rels_uri,
                uri.relative_ref("/ppt"),
                uri == str(uri),
                hash(uri) == hash(str(uri)),
            ],
        )
    m.record("made", [packuri("/ppt/slides/slide12.xml").idx, packuri("/a.xml").idx])
    m.attempt("no slash", packuri, "ppt/x.xml")
    m.record("part class", [type(prs.part), type(prs.part).__mro__])


@scenario(owner="T15")
def scn_type_names_in_messages(m, out):
    Presentation = m.root.Presentation
    util = m.imp("util")
    parts = m.imp("parts.coreprops")

    class Meta(type):
        def __str__(cls):
            return "user type <class 'rusty_pptx.example'>"

    class Value(metaclass=Meta):
        pass

    class Hidden(metaclass=Meta):
        pass

    Hidden.__module__ = chr(0xD800)

    class Own(util.Length):
        pass

    class Plain:
        pass

    prs = Presentation(m.fixture(DECK))
    core = parts.CorePropertiesPart._new(None)
    for name in ("slide_width", "slide_height"):
        for label, value in (
            ("package abc instance", prs.part.rels),
            ("metaclass text", Value()),
            ("metaclass text, surrogate module", Hidden()),
            ("package class", util.Pt),
            ("package instance", util.Pt(1)),
            ("own subclass", Own(5)),
            ("plain", Plain()),
            ("string", "rusty_pptx"),
        ):
            m.attempt(f"{name} {label}", setattr, prs, name, value)
    for name in ("created", "modified", "last_printed"):
        for label, value in (
            ("package abc instance", prs.part.rels),
            ("metaclass text", Value()),
            ("metaclass text, surrogate module", Hidden()),
            ("package class", util.Pt),
            ("package instance", util.Pt(1)),
            ("own subclass", Own(5)),
            ("plain", Plain()),
            ("string", "rusty_pptx"),
        ):
            m.attempt(f"{name} {label}", setattr, core, name, value)
