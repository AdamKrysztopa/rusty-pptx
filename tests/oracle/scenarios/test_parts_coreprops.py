"""`pptx.parts.coreprops.CorePropertiesPart` and `Package.core_properties`: every core
property read, written, validated and saved, with and without a core properties part."""

import datetime as dt
import io
import os

from tests.oracle import decks
from tests.oracle.harness import scenario

DECK = "minimal.pptx"
CORE_NS = (
    'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:dcmitype="http://purl.org/dc/dcmitype/" '
    'xmlns:dcterms="http://purl.org/dc/terms/" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
)
TEXT = (
    "author",
    "category",
    "comments",
    "content_status",
    "identifier",
    "keywords",
    "language",
    "last_modified_by",
    "subject",
    "title",
    "version",
)
STAMPS = ("created", "last_printed", "modified")
ALL = (*TEXT, *STAMPS, "revision")


def loaded(m, body=""):
    pkg = m.imp("opc.package")
    del pkg
    xml = f"<cp:coreProperties {CORE_NS}>{body}</cp:coreProperties>\n"
    return m.imp("parts.coreprops").CorePropertiesPart.load(None, None, None, xml)


def values(part):
    return {name: getattr(part, name) for name in ALL}


def fresh(m, out, name="no-core.pptx"):
    path = os.path.join(out, name)
    decks.without_core_properties(m.fixture(DECK), path)
    return path


@scenario
def scn_core_props_read(m, out):
    Presentation = m.root.Presentation
    for name in (
        DECK,
        "test.pptx",
        "act-props.pptm",
        "prs-properties.pptx",
        "sld-slides.pptx",
        "shp-shapes.pptx",
    ):
        props = Presentation(m.fixture(name)).core_properties
        m.record_clock(name, values(props))
        m.record(f"{name} types", {n: type(getattr(props, n)) for n in ALL})
        m.record(f"{name} partname", [str(props.partname), props.content_type])
    props = Presentation(m.fixture(DECK)).core_properties
    m.record("class", [type(props), type(props).__mro__])
    m.record("identity", props is Presentation(m.fixture(DECK)).core_properties)


@scenario
def scn_core_props_text_values(m, out):
    props = loaded(
        m,
        "<dc:creator>python-pptx</dc:creator><cp:category/><dc:description>"
        "</dc:description><cp:contentStatus>DRAFT</cp:contentStatus>"
        "<dc:identifier>GXS 10.2.1ab</dc:identifier><cp:keywords>foo bar baz</cp:keywords>"
        "<dc:language>US-EN</dc:language><cp:lastModifiedBy>Steve Canny</cp:lastModifiedBy>"
        "<dc:subject>Spam</dc:subject><dc:title>Présentation ☃</dc:title>"
        "<cp:version>1.2.88</cp:version>",
    )
    m.record("text", {n: getattr(props, n) for n in TEXT})
    nested = loaded(m, "<dc:title>a<b/>c</dc:title><dc:subject><!--x-->y</dc:subject>")
    m.record("title with children", [nested.title, nested.subject])
    m.record("empty part", values(loaded(m)))


@scenario
def scn_core_props_text_set(m, out):
    Presentation = m.root.Presentation
    prs = Presentation(m.fixture(DECK))
    props = prs.core_properties
    for name in TEXT:
        setattr(props, name, f"{name} value åß∂")
        m.record(f"set {name}", getattr(props, name))
    for label, value in (
        ("empty", ""),
        ("exactly 255", "x" * 255),
        ("255 non-ASCII", "å" * 255),
        ("256", "x" * 256),
        ("256 non-ASCII", "å" * 256),
        ("int", 42),
        ("float", 1.5),
        ("None", None),
        ("bool", True),
        ("bytes", b"bytes"),
        ("list", [1, "a"]),
        ("tuple", (1, 2)),
        ("object", object),
        ("NUL", "a\x00b"),
        ("control", "a\x01b"),
        ("lone surrogate", "a\ud800b"),
        ("newline and tab", "a\nb\tc"),
        ("space only", "  "),
        ("255 then surrogate", "x" * 255 + "\ud800"),
        ("254 then surrogate", "x" * 254 + "\ud800"),
    ):
        for name in ("title", "author", "version"):
            m.attempt(f"{name} = {label}", setattr, props, name, value)
            m.record(f"{name} after {label}", getattr(props, name))
    m.record("xml", str(props._element.xml))
    prs.save(f"{out}/text.pptx")
    again = Presentation(f"{out}/text.pptx").core_properties
    m.record("reopened", {n: getattr(again, n) for n in TEXT})

    for name in ("author", "subject"):
        part = loaded(m)
        m.attempt(f"fresh {name} surrogate", setattr, part, name, "q\ud800")
        m.record(f"fresh {name} xml", str(part._element.xml))
        m.attempt(f"fresh {name} too long", setattr, part, name, "z" * 256 + "\ud800")
        part = loaded(m, "<dc:creator>kept</dc:creator><dc:subject>kept</dc:subject>")
        m.attempt(f"kept {name} surrogate", setattr, part, name, "q\ud800")
        m.record(f"kept {name}", [part.author, part.subject])

    class Str:
        def __str__(self):
            raise RuntimeError("no str")

    m.attempt("str raises", setattr, props, "category", Str())
    m.record("category after the failing str", props.category)

    class Longer:
        def __str__(self):
            return "y" * 300

    m.attempt("str too long", setattr, props, "category", Longer())
    m.record("category after too long", props.category)


@scenario
def scn_core_props_absent(m, out):
    Presentation = m.root.Presentation
    path = fresh(m, out)
    try:
        prs = Presentation(path)
        pkg = prs.part.package
        before = [(k, r.reltype) for k, r in pkg._rels.items()]
        m.record("rels before", before)
        props = prs.core_properties
        m.record_clock("defaults", values(props))
        m.record("part", [str(props.partname), props.content_type, type(props)])
        m.record("again", props is prs.core_properties)
        m.record("rels after", [(k, r.reltype) for k, r in pkg._rels.items()])
        m.record(
            "related",
            pkg.part_related_by(
                m.imp("opc.constants").RELATIONSHIP_TYPE.CORE_PROPERTIES
            )
            is props,
        )
        m.record(
            "xml", str(props._element.xml.replace(props.modified.isoformat(), "T"))
        )
        props.author = "Creator"
        prs.save(f"{out}/added-core.pptx")
        again = Presentation(f"{out}/added-core.pptx").core_properties
        m.record_clock("saved values", values(again))
    finally:
        os.remove(path)


@scenario
def scn_core_props_default_part(m, out):
    part_cls = m.imp("parts.coreprops").CorePropertiesPart
    CT = m.imp("opc.constants").CONTENT_TYPE
    props = part_cls.default(None)
    m.record_clock("values", values(props))
    m.record(
        "part",
        [
            type(props),
            str(props.partname),
            props.partname == "/docProps/core.xml",
            props.content_type is CT.OPC_CORE_PROPERTIES,
            props.package,
        ],
    )
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    m.record("modified is recent", now - props.modified < dt.timedelta(seconds=5))
    m.record("microseconds dropped", props.modified.microsecond)
    m.record("blob", props.blob.replace(b"\n", b"|")[:60])
    other = part_cls._new(None)
    m.record_clock("new values", values(other))
    m.record("new is a new part", other is not part_cls._new(None))
    m.attempt("default no argument", part_cls.default)
    m.attempt("default two arguments", part_cls.default, None, None)
    m.attempt("default int", part_cls.default, 7)
    m.attempt("construct", part_cls)
    m.attempt("construct short", part_cls, None, None, None)
    m.record("sub", type(type("S", (part_cls,), {}).default(None)))


@scenario
def scn_core_props_dates(m, out):
    Presentation = m.root.Presentation
    prs = Presentation(m.fixture(DECK))
    props = prs.core_properties
    for name in STAMPS:
        for label, value in (
            ("naive", dt.datetime(2013, 6, 15, 12, 34, 56)),
            ("microseconds", dt.datetime(2013, 6, 15, 12, 34, 56, 789012)),
            ("aware", dt.datetime(2013, 6, 15, 12, 34, 56, tzinfo=dt.timezone.utc)),
            (
                "offset",
                dt.datetime(
                    2013,
                    6,
                    15,
                    12,
                    34,
                    56,
                    tzinfo=dt.timezone(dt.timedelta(hours=-7)),
                ),
            ),
            ("min", dt.datetime(1, 1, 1)),
            ("year 999", dt.datetime(999, 12, 31, 23, 59, 59)),
            ("max", dt.datetime(9999, 12, 31, 23, 59, 59)),
            ("date", dt.date(2013, 6, 15)),
            ("str", "2013-06-15"),
            ("int", 20130615),
            ("None", None),
            ("time", dt.time(12, 0)),
        ):
            m.attempt(f"{name} = {label}", setattr, props, name, value)
            m.record(f"{name} after {label}", getattr(props, name))
    m.record("xml", str(props._element.xml))

    class Stamp(dt.datetime):
        def strftime(self, fmt):
            return "2001-02-03T04:05:06Z"

    props.created = Stamp(2013, 1, 1)
    m.record("subclass strftime", props.created)

    class Broken(dt.datetime):
        def strftime(self, fmt):
            raise RuntimeError("broken")

    m.attempt("strftime raises", setattr, props, "last_printed", Broken(2013, 1, 1))
    m.record("last_printed after raise", props.last_printed)

    class Nothing(dt.datetime):
        def strftime(self, fmt):
            return None

    fresh_part = loaded(m)
    for name in ("created", "last_printed", "modified"):
        m.attempt(
            f"{name} strftime None", setattr, fresh_part, name, Nothing(2013, 1, 1)
        )
        m.record(f"{name} after None", getattr(fresh_part, name))
    m.record("xml after None", str(fresh_part._element.xml))
    m.attempt("Length value", setattr, props, "created", m.imp("util").Pt(1))
    m.attempt(
        "Length value on printed", setattr, props, "last_printed", m.imp("util").Emu(1)
    )

    class Odd(dt.datetime):
        def strftime(self, fmt):
            return 5

    m.attempt("strftime returns int", setattr, props, "last_printed", Odd(2013, 1, 1))
    prs.save(f"{out}/dates.pptx")
    again = Presentation(f"{out}/dates.pptx").core_properties
    m.record("reopened", {n: getattr(again, n) for n in STAMPS})


STAMP_TEXTS = (
    "2003",
    "2003-12",
    "2003-12-31",
    "2003-12-31T10:14:55Z",
    "2003-12-31T10:14:55-08:00",
    "2003-12-31T10:14:55+05:30",
    "2003-1-1T1:2:3",
    "2003-12-31t10:14:55",
    "2003-02-30",
    "2003-12-31T24:00:00",
    "2003-12-31T10:14:60",
    "2003-12-31T10:14:61Z",
    "0000",
    "0001-01-01T00:00:00+01:00",
    "9999-12-31T23:59:59-01:00",
    "2000-03-01T00:30:00+01:00",
    "2003-12-31T10:14:55.123Z",
    "2003-12-31T10:14:55+5:30",
    "2003-12-31T10:14:55+05:3x",
    "2003-12-31T10:14:55+٠٥:٣٠",
    "٢٠٠٣",
    " 2003",
    "2003 ",
    "2003-12-31T10:14:55 +05:30",
    "2003-12- 5",
    "2003-12-31 10:14:55",
    "",
    "x",
    "2003-12-31T10:14:5",
    "2003-12-31T1:14:55Z",
    "2004-02-29",
    "2003-02-29",
    "2003-12-31T10:14:55 +05:30",
    "20031231",
    "2003-12-31T10:14",
    "2003-12-31T10:14:55+05:30:00",
)


@scenario
def scn_core_props_timestamp_texts(m, out):
    for text in STAMP_TEXTS:
        body = f"<dcterms:created>{text}</dcterms:created><cp:lastPrinted>{text}</cp:lastPrinted>"
        props = loaded(m, body)
        m.attempt(f"created {text!r}", getattr, props, "created")
        m.attempt(f"last_printed {text!r}", getattr, props, "last_printed")
    m.record("empty element", loaded(m, "<dcterms:modified/>").modified)
    m.record("missing element", loaded(m).modified)
    m.record(
        "element with child",
        loaded(m, "<dcterms:modified><b/>2003</dcterms:modified>").modified,
    )


@scenario
def scn_core_props_revision(m, out):
    for text in (
        "42",
        "",
        "foobar",
        "-17",
        "32.7",
        " 7 ",
        "1_0",
        "+5",
        "0",
        "00012",
        "٤٢",
        str(2**70),
        "1e3",
        "0x10",
        "-0",
        "1" * 4300,
        "1" * 4301,
        "0" * 4300 + "1",
        "0" * 4299 + "1",
        " " + "1" * 4300 + " ",
        "+" + "1" * 4301,
        "1_" * 2000 + "1",
        "\u0661" * 4301,
    ):
        props = loaded(m, f"<cp:revision>{text}</cp:revision>")
        m.record(f"revision {text!r}", props.revision)
    m.record("no revision", loaded(m).revision)
    m.record("empty element", loaded(m, "<cp:revision/>").revision)
    props = loaded(m)
    for label, value in (
        ("1", 1),
        ("42", 42),
        ("2**63", 2**63),
        ("10**30", 10**30),
        ("True", True),
        ("0", 0),
        ("-1", -1),
        ("float", 3.0),
        ("str", "3"),
        ("None", None),
        ("bytes", b"3"),
        ("list", []),
        ("tuple of one", (1,)),
        ("tuple of two", (1, 2)),
        ("bool False", False),
        ("user text", "rusty_pptx"),
        ("lone surrogate", "a\ud800b"),
        ("surrogate and format", "%s\ud800"),
        ("Length", m.imp("util").Pt(0)),
    ):
        m.attempt(f"set {label}", setattr, props, "revision", value)
        m.record(f"after {label}", props.revision)
    m.record("xml", str(props._element.xml))

    class Big(int):
        def __str__(self):
            return "7"

    props.revision = Big(99)
    m.record("int subclass", [props.revision, str(props._element.xml)[-40:]])

    class Fussy(int):
        def __str__(self):
            raise RuntimeError("no str")

    fresh_props = loaded(m)
    m.attempt("str of the int raises", setattr, fresh_props, "revision", Fussy(5))
    m.record("revision after the failing str", fresh_props.revision)
    m.record("xml after", str(fresh_props._element.xml))

    class Lone(int):
        def __str__(self):
            return "a\ud800b"

    kept = loaded(m, "<cp:revision>7</cp:revision>")
    m.attempt("str with a lone surrogate", setattr, kept, "revision", Lone(5))
    m.record("revision after the lone surrogate", kept.revision)
    m.record("xml after the lone surrogate", str(kept._element.xml))
    bare = loaded(m)
    m.attempt("str with a lone surrogate, fresh", setattr, bare, "revision", Lone(5))
    m.record("fresh xml after the lone surrogate", str(bare._element.xml))


@scenario
def scn_core_props_xml_shape(m, out):
    part_cls = m.imp("parts.coreprops").CorePropertiesPart
    props = part_cls._new(None)
    m.record("empty", str(props._element.xml))
    props.title = "T"
    props.author = "A"
    props.revision = 3
    props.created = dt.datetime(2001, 2, 3, 4, 5, 0)
    m.record("created last", str(props._element.xml))
    props.modified = dt.datetime(2005, 4, 3, 2, 1, 0)
    props.last_printed = dt.datetime(2014, 6, 4, 4, 0, 0)
    props.keywords = "k"
    m.record("all", str(props._element.xml))
    props.created = dt.datetime(2002, 2, 3, 4, 5, 0)
    m.record("created again", str(props._element.xml))
    m.record("blob", props.blob)
    other = part_cls._new(None)
    other.modified = dt.datetime(2005, 4, 3, 2, 1, 0)
    other.last_printed = dt.datetime(2014, 6, 4, 4, 0, 0)
    m.record("modified then printed", str(other._element.xml))


@scenario
def scn_package_core_properties(m, out):
    Presentation = m.root.Presentation
    package_cls = m.imp("package").Package
    RT = m.imp("opc.constants").RELATIONSHIP_TYPE
    util = m.imp("util")
    pkg = package_cls.open(m.fixture(DECK))
    props = pkg.core_properties
    m.record("part", [type(props), props is pkg.core_properties])
    m.record("related", props is pkg.part_related_by(RT.CORE_PROPERTIES))
    m.record("cached in instance dict", pkg.__dict__.get("core_properties") is props)
    descriptor = package_cls.__dict__["core_properties"]
    m.record(
        "descriptor",
        [
            type(descriptor),
            descriptor.__name__,
            package_cls.core_properties is descriptor,
        ],
    )
    m.attempt("assign", setattr, pkg, "core_properties", 1)
    m.record(
        "instances",
        package_cls.core_properties
        is util.lazyproperty.__get__(descriptor, None, package_cls),
    )
    path = fresh(m, out)
    try:
        bare = package_cls.open(path)
        m.record("rels before", [(k, r.reltype) for k, r in bare._rels.items()])
        added = bare.core_properties
        m.record_clock("added", values(added))
        m.record("rels after", [(k, r.reltype) for k, r in bare._rels.items()])
        buffer = io.BytesIO()
        bare.save(buffer)
        m.record("saved has core part", b"docProps/core.xml" in buffer.getvalue())
        again = Presentation(io.BytesIO(buffer.getvalue()))
        m.record_clock("reopened", values(again.core_properties))
        m.record("same part type", type(again.core_properties) is type(added))
    finally:
        os.remove(path)
    m.record("presentation_part", pkg.presentation_part is pkg.main_document_part)


ELEMENT_BODIES = (
    "",
    (
        "<dc:creator>Ann</dc:creator><cp:category/><dc:description></dc:description>"
        "<cp:contentStatus>DRAFT</cp:contentStatus><dc:identifier>GXS 10.2.1ab</dc:identifier>"
        "<cp:keywords>foo bar baz</cp:keywords><dc:language>US-EN</dc:language>"
        "<cp:lastModifiedBy>Steve</cp:lastModifiedBy><dc:subject>Spam</dc:subject>"
        "<dc:title>Présentation ☃</dc:title><cp:version>1.2.88</cp:version>"
    ),
    "<dc:title>a<b/>c</dc:title><dc:subject><!--x-->y</dc:subject><cp:revision> 7 </cp:revision>",
    (
        "<dcterms:created>2013-12-23T23:15:00Z</dcterms:created>"
        "<dcterms:modified>2003-12-31T10:14:55-08:00</dcterms:modified>"
        "<cp:lastPrinted>2003-12-31T10:14:55+05:30</cp:lastPrinted><cp:revision>12</cp:revision>"
    ),
    (
        "<dcterms:created>2003</dcterms:created><dcterms:modified>2003-12</dcterms:modified>"
        "<cp:lastPrinted>2003-12-31</cp:lastPrinted><cp:revision>-4</cp:revision>"
    ),
    (
        "<dcterms:created>nonsense</dcterms:created><dcterms:modified/>"
        "<cp:lastPrinted>2003-12-31T10:14:55-0800</cp:lastPrinted><cp:revision>x</cp:revision>"
    ),
    (
        "<dcterms:created>2003-12-31T10:14:55.5Z</dcterms:created>"
        "<dcterms:modified>2003-12-31T10:14:55+99:99</dcterms:modified>"
        "<cp:lastPrinted> 2003-12-31T10:14:55Z</cp:lastPrinted><cp:revision>0</cp:revision>"
    ),
)
ELEMENT_TEXT = (
    "author_text",
    "category_text",
    "comments_text",
    "contentStatus_text",
    "identifier_text",
    "keywords_text",
    "language_text",
    "lastModifiedBy_text",
    "subject_text",
    "title_text",
    "version_text",
)
ELEMENT_STAMPS = ("created_datetime", "lastPrinted_datetime", "modified_datetime")
ELEMENT_NAMES = (
    "creator",
    "category",
    "description",
    "contentStatus",
    "identifier",
    "keywords",
    "language",
    "lastModifiedBy",
    "subject",
    "title",
    "version",
    "created",
    "modified",
    "lastPrinted",
    "revision",
    "tag",
    "nope",
)


def element_of(m, body):
    return loaded(m, body)._element


@scenario(owner="T30")
def scn_core_props_element_members_read(m, out):
    for index, body in enumerate(ELEMENT_BODIES):
        el = element_of(m, body)
        for name in (*ELEMENT_TEXT, *ELEMENT_STAMPS, "revision_number"):
            m.attempt(f"body {index} {name}", getattr, el, name)
        for name in ELEMENT_NAMES:
            m.attempt(
                f"body {index} _text_of_element({name})", el._text_of_element, name
            )
            m.attempt(
                f"body {index} _datetime_of_element({name})",
                el._datetime_of_element,
                name,
            )
        m.record(f"body {index} xml after reads", str(el.xml))
    el = element_of(m, "")
    for call in ("_text_of_element", "_datetime_of_element"):
        m.attempt(f"{call}()", getattr(el, call))
        m.attempt(f"{call}(1)", getattr(el, call), 1)
        m.attempt(f"{call}(None)", getattr(el, call), None)
        m.attempt(f"{call}(a, b)", getattr(el, call), "title", "x")
        m.attempt(f"{call}(property_name=)", getattr(el, call), property_name="title")
        m.attempt(f"{call}(name=)", getattr(el, call), name="title")


@scenario(owner="T30")
def scn_core_props_element_members_write(m, out):
    values = (
        "x",
        "",
        "å" * 255,
        "å" * 256,
        42,
        1.5,
        None,
        True,
        b"bytes",
        [1, "a"],
        "a\x00b",
        "a\ud800b",
        "a\nb",
    )
    for index, body in enumerate(ELEMENT_BODIES[:3]):
        for name in ELEMENT_TEXT:
            for value in values:
                el = element_of(m, body)
                m.attempt(f"body {index} {name} = {value!r}", setattr, el, name, value)
                m.record(f"body {index} {name} = {value!r} xml", str(el.xml))
                m.attempt(f"body {index} {name} after", getattr, el, name)
    stamps = (
        dt.datetime(2001, 2, 3, 4, 5, 6),
        dt.datetime(2001, 2, 3, 4, 5, 6, 789),
        dt.datetime(1, 1, 1),
        dt.datetime(2001, 2, 3, 4, 5, 6, tzinfo=dt.timezone(dt.timedelta(hours=5))),
        dt.date(2001, 2, 3),
        "2001-02-03T04:05:06Z",
        42,
        None,
    )
    for index, body in enumerate(ELEMENT_BODIES):
        for name in ELEMENT_STAMPS:
            for value in stamps:
                el = element_of(m, body)
                m.attempt(f"body {index} {name} = {value!r}", setattr, el, name, value)
                m.record(f"body {index} {name} = {value!r} xml", str(el.xml))
                m.attempt(f"body {index} {name} after", getattr, el, name)
        for value in (1, 5, 10**30, 0, -1, True, 2.5, "3", None, [1]):
            el = element_of(m, body)
            m.attempt(
                f"body {index} revision_number = {value!r}",
                setattr,
                el,
                "revision_number",
                value,
            )
            m.record(f"body {index} revision_number = {value!r} xml", str(el.xml))
            m.attempt(
                f"body {index} revision_number after", getattr, el, "revision_number"
            )
    el = element_of(m, "")
    m.attempt("text", el._set_element_text, "title", "t")
    m.attempt("text bad name", el._set_element_text, "nope", "t")
    m.attempt("text no value", el._set_element_text, "title")
    m.attempt("text keyword", el._set_element_text, prop_name="subject", value="s")
    m.attempt("text too long", el._set_element_text, "title", "z" * 256)
    m.attempt("text surrogate", el._set_element_text, "version", "a\ud800")
    m.attempt("datetime", el._set_element_datetime, "created", dt.datetime(2002, 1, 1))
    m.attempt(
        "datetime modified",
        el._set_element_datetime,
        "modified",
        dt.datetime(2002, 1, 1),
    )
    m.attempt(
        "datetime printed",
        el._set_element_datetime,
        "lastPrinted",
        dt.datetime(2002, 1, 1),
    )
    m.attempt(
        "datetime on title", el._set_element_datetime, "title", dt.datetime(2002, 1, 1)
    )
    m.attempt("datetime bad value", el._set_element_datetime, "created", "x")
    m.attempt(
        "datetime bad name", el._set_element_datetime, "nope", dt.datetime(2002, 1, 1)
    )
    m.attempt(
        "datetime keyword",
        el._set_element_datetime,
        prop_name="created",
        value=dt.datetime(2003, 1, 1),
    )
    m.attempt("get_or_add", lambda: el._get_or_add("title").tag)
    m.attempt("get_or_add revision", lambda: el._get_or_add("revision").tag)
    m.attempt("get_or_add bad", el._get_or_add, "nope")
    m.attempt("get_or_add keyword", lambda: el._get_or_add(prop_name="version").tag)
    m.attempt("get_or_add none", el._get_or_add)
    m.record("xml", str(el.xml))


@scenario(owner="T30")
def scn_core_props_element_class_members(m, out):
    cls = m.imp("oxml.coreprops").CT_CoreProperties
    for text in (
        "2003",
        "2003-12",
        "2003-12-31",
        "2003-12-31T10:14:55",
        "2003-12-31T10:14:55Z",
        "2003-12-31T10:14:55-08:00",
        "2003-12-31T10:14:55+05:30",
        "2003-12-31T10:14:55-0800",
        "2003-12-31T10:14:55.123Z",
        "2003-12-31T10:14:55+00:00",
        "2003-12-31T10:14:55+99:99",
        "2003-12-31T10:14:55+ab:cd",
        "20031231",
        "",
        "x",
        " 2003",
        "2003-13-01",
        "0000",
        "9999-12-31T23:59:59-23:59",
        "0001-01-01T00:00:00+23:59",
        "٢٠٠٣-١٢-٣١T١٠:١٤:٥٥",
    ):
        m.attempt(f"parse {text!r}", cls._parse_W3CDTF_to_datetime, text)
    for value in (None, 5, b"2003", ["2003"]):
        m.attempt(f"parse {value!r}", cls._parse_W3CDTF_to_datetime, value)
    m.attempt("parse ()", cls._parse_W3CDTF_to_datetime)
    stamp = dt.datetime(2003, 12, 31, 10, 14, 55)
    for text in (
        "-07:00",
        "+07:00",
        "+05:30",
        "",
        "x",
        "07:00",
        "+7:00",
        "-07:00x",
        "+99:99",
        "٠٠",
    ):
        m.attempt(f"offset {text!r}", cls._offset_dt, stamp, text)
    m.attempt("offset max", cls._offset_dt, dt.datetime.max, "-01:00")
    m.attempt("offset min", cls._offset_dt, dt.datetime.min, "+01:00")
    m.attempt("offset non-datetime", cls._offset_dt, 5, "-01:00")
    m.attempt("offset non-str", cls._offset_dt, stamp, 5)
    m.attempt("offset ()", cls._offset_dt)
    fresh = cls.new_coreProperties()
    m.record("new", [type(fresh), str(fresh.xml), fresh.tag, fresh.nsmap])
    m.attempt("new(1)", cls.new_coreProperties, 1)
    m.record("template", [cls._coreProperties_tmpl, cls._offset_pattern.pattern])
    el = element_of(m, "")
    m.record(
        "via instance",
        [el.new_coreProperties().tag, el._parse_W3CDTF_to_datetime("2003")],
    )
    m.record("via instance offset", el._offset_dt(stamp, "-07:00"))
    m.record(
        "class attributes",
        {
            name: type(cls.__dict__.get(name)).__name__
            for name in (
                "new_coreProperties",
                "_offset_dt",
                "_parse_W3CDTF_to_datetime",
                "_coreProperties_tmpl",
                "_offset_pattern",
            )
        },
    )
