"""`pptx.parts.embeddedpackage`: the embedded-package part classes, the part `factory` makes for
each `PROG_ID` and for anything else, partname numbering across related and unrelated parts, and
`new` on each class."""

# ruff: noqa: BLE001

import inspect

from tests.oracle.chart_kit import reopen
from tests.oracle.harness import scenario


def deck(m):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    return prs, slide, prs.part.package


def describe(part):
    return [
        type(part).__name__,
        str(part.partname),
        part.content_type,
        part.blob,
        [c.__name__ for c in type(part).__mro__],
    ]


@scenario
def scn_embedded_package_factory_each_prog_id(m, out):
    ep = m.imp("parts.embeddedpackage")
    PROG_ID = m.imp("enum.shapes").PROG_ID
    RT = m.imp("opc.constants").RELATIONSHIP_TYPE
    prs, slide, pk = deck(m)
    base = ep.EmbeddedPackagePart
    for name in (
        "EmbeddedPackagePart",
        "EmbeddedDocxPart",
        "EmbeddedPptxPart",
        "EmbeddedXlsxPart",
    ):
        cls = getattr(ep, name)
        m.record(
            name,
            [
                [k.__name__ for k in cls.__mro__],
                vars(cls).get("partname_template"),
                vars(cls).get("content_type"),
                list(inspect.signature(cls.factory).parameters),
                list(inspect.signature(cls.new).parameters),
            ],
        )
    m.record(
        "members",
        [
            (p.name, p.value, p.progId, p.icon_filename, p.width, p.height)
            for p in PROG_ID
        ],
    )
    keep = []
    for pid in (
        PROG_ID.XLSX,
        PROG_ID.DOCX,
        PROG_ID.PPTX,
        "Foo.Bar",
        42,
        None,
        "Excel.Sheet.12",
        PROG_ID.XLSX.progId,
        4.5,
        b"x",
    ):
        label = f"factory {pid!r}"
        m.attempt(label, lambda pid=pid: describe(base.factory(pid, b"blob", pk)))
        m.attempt(
            label + " again",
            lambda pid=pid: str(base.factory(pid, b"blob", pk).partname),
        )
    # parts nobody relates are not reachable, so their names are free again
    for step, pid in enumerate(
        (PROG_ID.XLSX, PROG_ID.XLSX, PROG_ID.DOCX, "a", PROG_ID.XLSX)
    ):
        part = base.factory(pid, b"blob %d" % step, pk)
        m.record(f"related {step}", describe(part))
        rt = RT.PACKAGE if hasattr(pid, "progId") else RT.OLE_OBJECT
        m.record(f"rId {step}", slide.part.relate_to(part, rt))
        keep.append(part)
    for cls in (ep.EmbeddedXlsxPart, ep.EmbeddedDocxPart, ep.EmbeddedPptxPart):
        m.attempt(f"{cls.__name__}.new", lambda cls=cls: describe(cls.new(b"n", pk)))
    m.record("base new", raised_type(lambda: base.new(b"n", pk)))
    for blob in (b"", b"ab"):
        m.attempt(
            f"blob {blob!r}",
            lambda blob=blob: describe_blob(ep.EmbeddedXlsxPart.new(blob, pk)),
        )
    m.attempt("factory no args", base.factory)
    m.attempt("factory one arg", base.factory, PROG_ID.XLSX)
    m.attempt("factory too many", base.factory, 1, b"x", pk, 4)
    m.attempt(
        "factory keywords",
        lambda: describe(
            base.factory(prog_id=PROG_ID.XLSX, object_blob=b"k", package=pk)
        ),
    )
    m.attempt(
        "factory bad keyword",
        lambda: base.factory(PROG_ID.XLSX, b"k", package=pk, extra=1),
    )
    m.attempt(
        "new keywords", lambda: describe(ep.EmbeddedXlsxPart.new(blob=b"k", package=pk))
    )
    m.attempt("new no args", ep.EmbeddedXlsxPart.new)
    m.attempt("no package", ep.EmbeddedXlsxPart.new, b"x", None)
    m.attempt("no package factory", base.factory, PROG_ID.XLSX, b"x", object())
    again = reopen(m, prs, out, "embedded-factory")
    parts = [
        [type(p).__name__, str(p.partname)]
        for p in again.part.package.iter_parts()
        if "embeddings" in str(p.partname)
    ]
    m.record("reopened", sorted(parts))


def raised_type(fn):
    """The exception class: the message CPython words for the native base class differs
    (tests/test_t26b_divergences.py)."""
    try:
        fn()
    except BaseException as error:
        return type(error).__name__
    return "no error"


def describe_blob(part):
    return [type(part.blob).__name__, str(part.partname)]


@scenario
def scn_embedded_new_passes_a_custom_attribute_error(m, out):
    ep = m.imp("parts.embeddedpackage")
    missing = []

    class Meta(type):
        def __getattribute__(cls, name):
            if name in missing:
                raise AttributeError("custom " + name)
            if missing and name in ("__module__", "__qualname__"):
                raise RuntimeError("extra " + name)
            return super().__getattribute__(name)

    class Custom(ep.EmbeddedPackagePart, metaclass=Meta):
        partname_template = "/ppt/embeddings/custom%d.bin"
        content_type = "application/custom"

    class Package:
        def next_partname(self, template):
            return template

    for name in ("partname_template", "content_type"):
        missing[:] = [name]
        m.attempt("custom " + name, lambda: Custom.new(b"x", Package()))
        missing[:] = []

    class Bare(ep.EmbeddedPackagePart):
        pass

    m.attempt("subclass without a template", lambda: Bare.new(b"x", Package()))
