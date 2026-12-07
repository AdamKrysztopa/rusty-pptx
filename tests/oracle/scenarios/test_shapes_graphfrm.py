"""`pptx.shapes.graphfrm.GraphicFrame`: what a frame holds (table, chart, OLE object, other), its `table` and the errors for the
wrong kind, `SlideShapes.add_table` and `TablePlaceholder.insert_table`."""

# ruff: noqa: B023
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

import atexit
import hashlib
import io
import os
import re
import shutil
import tempfile
import zipfile

from tests.oracle import images
from tests.oracle.harness import scenario

SHAPES = "shp-shapes.pptx"
CHART = "shp-access-chart.pptx"
OLE = "shp-access-ole-object.pptx"
PLACEHOLDERS = "ph-unpopulated-placeholders.pptx"
CELLS = "tbl-cell.pptx"


def graphic_frames(prs):
    for s_idx, slide in enumerate(prs.slides):
        for i, shape in enumerate(slide.shapes):
            if type(shape).__name__ == "GraphicFrame":
                yield s_idx, i, shape


def dims(shape):
    return [shape.left, shape.top, shape.width, shape.height]


@scenario
def scn_graphic_frame_kinds(m, out):
    MSO_SHAPE_TYPE = m.imp("enum.shapes").MSO_SHAPE_TYPE
    for name in (SHAPES, CHART, OLE, CELLS):
        prs = m.root.Presentation(m.fixture(name))
        for s_idx, i, shape in graphic_frames(prs):
            label = f"{name} {s_idx}.{i}"
            m.record(
                label,
                [
                    type(shape),
                    shape.has_chart,
                    shape.has_table,
                    shape.shape_type,
                    shape.shape_type == MSO_SHAPE_TYPE.TABLE,
                    shape.name,
                    shape.shape_id,
                    dims(shape),
                    shape.has_text_frame,
                    shape.is_placeholder,
                    shape._graphicFrame is shape._element,
                    shape.element is shape._element,
                ],
            )
            m.attempt(
                label + " table",
                lambda s=shape: [
                    type(s.table),
                    s.table is s.table,
                    s.table._graphic_frame is s,
                    s.table._tbl is s._graphicFrame.xpath(".//a:tbl")[0],
                ],
            )
            if not shape.has_chart:
                m.attempt(label + " chart", lambda s=shape: s.chart)
            m.attempt(label + " shadow", lambda s=shape: s.shadow)
            m.attempt(label + " shadow twice", lambda s=shape: s.shadow)
            m.attempt(label + " part", lambda s=shape: s.part is s._parent.part)
            m.attempt(
                label + " eq",
                lambda s=shape: [
                    s == s._parent,
                    s != s._parent,
                    s == 1,
                    s != 1,
                    s == type(s)(s._element, s._parent),
                ],
            )
            m.attempt(label + " hash", hash, shape)
    prs = m.root.Presentation(m.fixture(SHAPES))
    shape = next(s for _, _, s in graphic_frames(prs))
    frame_cls = type(shape)
    m.attempt(
        "init",
        lambda: [
            type(frame_cls(shape._element, shape._parent)),
            frame_cls(shape._element, shape._parent) == shape,
        ],
    )
    m.attempt(
        "init kw",
        lambda: type(frame_cls(graphicFrame=shape._element, parent=shape._parent)),
    )
    m.attempt("init few", frame_cls, shape._element)
    m.attempt(
        "init attrs",
        lambda: sorted(
            set(vars(frame_cls(shape._element, shape._parent)))
            & {"_element", "_parent", "_graphicFrame"}
        ),
    )
    m.attempt(
        "init wrong element",
        lambda: frame_cls(prs.slides[0].shapes[0]._element, shape._parent).has_table,
    )
    gd = shape._element.xpath("a:graphic/a:graphicData")[0]
    for uri in ("foobar", "", None):
        if uri is None:
            del gd.attrib["uri"]
        else:
            gd.set("uri", uri)
        m.attempt(
            f"uri {uri!r}", lambda: [shape.has_chart, shape.has_table, shape.shape_type]
        )
        m.attempt(f"uri {uri!r} table", lambda: shape.table)
        m.attempt(f"uri {uri!r} chart", lambda: shape.chart)
    gf = shape._element
    for graphic in gf.xpath("a:graphic"):
        gf.remove(graphic)
    m.attempt("no graphic", lambda: shape.has_table)
    m.attempt("no graphic shape_type", lambda: shape.shape_type)
    m.record("completed", True)


@scenario
def scn_add_table_to_slides_and_groups(m, out):
    prs = m.root.Presentation(m.fixture(SHAPES))
    slide = prs.slides[0]
    before = [s.shape_id for s in slide.shapes]
    shape = slide.shapes.add_table(2, 2, 100, 200, 300, 400)
    m.record(
        "added",
        [
            type(shape),
            shape.shape_id,
            shape.name,
            dims(shape),
            len(slide.shapes) - len(before),
            shape.table.cell(0, 0).text,
        ],
    )
    again = slide.shapes.add_table(1, 1, 1, 2, 3, 4)
    m.record("second", [again.shape_id, again.name, dims(again)])
    m.record("sequence", [s.name for s in slide.shapes][-3:])
    layout = prs.slide_layouts[0]
    m.attempt("layout add_table", lambda: layout.shapes.add_table(1, 1, 1, 2, 3, 4))
    m.attempt(
        "master add_table", lambda: prs.slide_master.shapes.add_table(1, 1, 1, 2, 3, 4)
    )
    group = slide.shapes.add_group_shape()
    m.attempt("group add_table", lambda: group.shapes.add_table(1, 1, 1, 2, 3, 4))
    m.attempt("shapes with table index", lambda: slide.shapes.index(shape))
    m.attempt("turbo", lambda: setattr(slide.shapes, "turbo_add_enabled", True))
    t1 = slide.shapes.add_table(1, 1, 1, 2, 3, 4)
    t2 = slide.shapes.add_table(1, 1, 1, 2, 3, 4)
    m.record("turbo ids", [t1.shape_id, t2.shape_id])
    class_probe = type(slide.shapes)
    m.attempt(
        "unbound via instance",
        lambda: class_probe.add_table(slide.shapes, 1, 1, 1, 2, 3, 4).shape_id,
    )
    prs.save(f"{out}/add-table-slides.pptx")
    again_prs = m.root.Presentation(f"{out}/add-table-slides.pptx")
    last = [s for s in again_prs.slides[0].shapes if s.has_table]
    m.record(
        "reopened", [[s.name for s in last], [s.table.cell(0, 0).text for s in last]]
    )
    empty = m.root.Presentation()
    blank = empty.slides.add_slide(empty.slide_layouts[6])
    blank.shapes.add_table(3, 3, 0, 0, 900, 900).table.cell(1, 1).text = "x"
    empty.save(f"{out}/add-table-blank.pptx")
    m.record("completed", True)


@scenario
def scn_table_placeholder_insert_table(m, out):
    prs = m.root.Presentation(m.fixture(PLACEHOLDERS))
    found = []
    for s_idx, slide in enumerate(prs.slides):
        for shape in slide.shapes:
            if shape.is_placeholder:
                found.append((s_idx, shape))
    tables = [(s, p) for s, p in found if type(p).__name__ == "TablePlaceholder"]
    m.record("placeholders", [[type(p) for _, p in found], len(tables)])
    for s_idx, placeholder in tables:
        placeholder.name = "Totals {Y}{X}"
        label = f"slide {s_idx} {placeholder.name}"
        before = [
            placeholder.shape_id,
            placeholder.name,
            dims(placeholder),
            placeholder.element.tag,
        ]
        for args in ((0, 3), (2, 0), (2.0, 3), ("2", 3), (None, 3), (2,)):
            m.attempt(
                f"{label} bad {args}", lambda a=args: placeholder.insert_table(*a)
            )
            m.record(
                f"{label} bad {args} state",
                [placeholder.element is not None, len(prs.slides[s_idx].shapes)],
            )
        frame = placeholder.insert_table(2, 3)
        m.record(
            label,
            [
                type(frame),
                before,
                [frame.shape_id, frame.name, dims(frame)],
                frame.has_table,
                frame.shape_type,
                len(frame.table.rows),
                len(frame.table.columns),
                frame.is_placeholder,
                frame.placeholder_format.type,
                frame.placeholder_format.idx,
            ],
        )
        m.record(label + " xml", str(frame.element.xml))
        m.attempt(label + " replaced element", lambda: placeholder.element)
        m.attempt(label + " replaced name", lambda: placeholder.name)
        m.attempt(label + " insert again", lambda: placeholder.insert_table(1, 1))
    prs.save(f"{out}/insert-table.pptx")
    again = m.root.Presentation(f"{out}/insert-table.pptx")
    m.record("reopened", [[type(s) for s in slide.shapes] for slide in again.slides])
    m.record("completed", True)


def chart_part_facts(frame):
    part = frame.chart_part
    return [
        type(part).__name__,
        str(part.partname),
        part.content_type,
        part is frame.chart_part,
        part.chart is frame.chart,
        part.chart_workbook is part.chart_workbook,
    ]


@scenario
def scn_frame_chart_part_each_kind(m, out):
    qn = m.imp("oxml.ns").qn
    for name in (CHART, SHAPES, OLE, CELLS):
        prs = m.root.Presentation(m.fixture(name))
        for s_idx, i, shape in graphic_frames(prs):
            label = f"{name} {s_idx}.{i}"
            m.record(label + " frame", [shape.has_chart, shape._graphicFrame.chart_rId])
            m.attempt(label + " chart_part", chart_part_facts, shape)
            m.attempt(label + " chart_part again", chart_part_facts, shape)
            m.attempt(label + " chart", lambda s=shape: type(s.chart).__name__)
            m.attempt(label + " chart again", lambda s=shape: s.chart is s.chart)
            m.attempt(label + " has_chart", lambda s=shape: s.has_chart)

    prs = m.root.Presentation(m.fixture(CHART))
    chart_frame = next(s for _, _, s in graphic_frames(prs) if s.has_chart)
    table_prs = m.root.Presentation(m.fixture(CELLS))
    table_frame = next(s for _, _, s in graphic_frames(table_prs) if not s.has_chart)
    frame_cls = type(chart_frame)

    def failing_part(self):
        raise RuntimeError("part read")

    class Stub:
        def related_part(self, r_id):
            return ("stub", r_id)

    for label, base in (("chart", chart_frame), ("table", table_frame)):
        guarded = type("Guarded", (frame_cls,), {"part": property(failing_part)})
        stubbed = type("Stubbed", (frame_cls,), {"part": property(lambda self: Stub())})
        m.attempt(
            f"{label} part raises",
            lambda b=base, g=guarded: g(b._element, b._parent).chart_part,
        )
        m.attempt(
            f"{label} part overridden",
            lambda b=base, s=stubbed: s(b._element, b._parent).chart_part,
        )
        m.attempt(
            f"{label} chart through overridden part",
            lambda b=base, s=stubbed: s(b._element, b._parent).chart,
        )

    m.attempt("chart_part before dangling", chart_part_facts, chart_frame)
    chart_frame._graphicFrame.xpath(".//c:chart")[0].set(qn("r:id"), "rId99")
    m.attempt("chart_part dangling", lambda: chart_frame.chart_part)
    m.attempt("chart dangling", lambda: chart_frame.chart)
    m.record("dangling has_chart", chart_frame.has_chart)
    chart_frame._graphicFrame.xpath(".//c:chart")[0].set(qn("r:id"), "rId2")
    m.attempt("chart_part restored", chart_part_facts, chart_frame)


@scenario
def scn_added_chart_frame(m, out):
    """The frame `add_chart` returns reads as a chart frame and keeps its chart through a reopen."""
    from tests.oracle.chart_kit import chart, embedded_workbooks

    embedded_workbooks(m)
    prs, _ = chart(m, "COLUMN_CLUSTERED")
    slide = prs.slides[0]
    frame = next(iter(slide.shapes))
    m.record(
        "frame",
        [
            type(frame),
            frame.has_chart,
            frame.has_table,
            frame.shape_type,
            frame.name,
            frame.shape_id,
            dims(frame),
            frame.chart is frame.chart,
            frame.chart_part is frame.chart_part,
            frame.chart.part is frame.chart_part,
            str(frame.chart_part.partname),
        ],
    )
    m.attempt("table", lambda: frame.table)
    prs.save(f"{out}/added-chart-frame.pptx")
    again = m.root.Presentation(f"{out}/added-chart-frame.pptx")
    frames = [f for _, _, f in graphic_frames(again)]
    m.record(
        "reopened",
        [
            [f.has_chart for f in frames],
            [str(f.chart_part.partname) for f in frames],
            [type(f.chart_part).__name__ for f in frames],
        ],
    )


LINKED_OLE = (
    '<p:graphicFrame xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    '<p:nvGraphicFramePr><p:cNvPr id="%d" name="Linked"/><p:cNvGraphicFramePr/><p:nvPr/>'
    '</p:nvGraphicFramePr><p:xfrm><a:off x="0" y="0"/><a:ext cx="10" cy="10"/></p:xfrm>'
    '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/presentationml/2006/ole">'
    '<p:oleObj name="Linked" r:id="%s" progId="Excel.Sheet.12" %s>'
    '<p:link updateAutomatic="1"/></p:oleObj></a:graphicData></a:graphic></p:graphicFrame>'
)


def ole_facts(frame):
    ole = frame.ole_format
    blob = ole.blob
    return [
        type(ole).__name__,
        [c.__name__ for c in type(ole).__mro__],
        ole.prog_id,
        ole.show_as_icon,
        None if blob is None else [len(blob), hashlib.sha1(blob).hexdigest()],
        ole is frame.ole_format,
        ole.part is frame.part,
        ole.parent is frame._parent,
        ole._graphicData is frame._graphicFrame.graphicData,
    ]


@scenario
def scn_ole_blob_equality_and_shared_object(m, out):
    MSO_SHAPE_TYPE = m.imp("enum.shapes").MSO_SHAPE_TYPE
    prs = m.root.Presentation(m.fixture(OLE))
    slide = prs.slides[0]
    frame = next(s for _, _, s in graphic_frames(prs))
    m.record(
        "frame",
        [
            frame.shape_type,
            frame.shape_type == MSO_SHAPE_TYPE.EMBEDDED_OLE_OBJECT,
            frame.has_chart,
            frame.has_table,
        ],
    )
    m.record("ole format", ole_facts(frame))
    m.record(
        "a new object on every read",
        [frame.ole_format is frame.ole_format, frame.ole_format == frame.ole_format],
    )
    m.record(
        "blob is the part's blob",
        frame.ole_format.blob == slide.part.related_part("rId3").blob,
    )
    for name in ("prog_id", "show_as_icon", "blob"):
        m.attempt(f"assign {name}", setattr, frame.ole_format, name, 1)
    m.attempt("assign ole_format", setattr, frame, "ole_format", 1)
    m.attempt("hash", hash, frame.ole_format)
    ole_class = type(frame.ole_format)
    direct = ole_class(frame._graphicFrame.graphicData, frame._parent)
    m.record(
        "constructed directly",
        [
            direct.prog_id,
            direct.show_as_icon,
            len(direct.blob),
            direct.part is frame.part,
        ],
    )
    m.attempt("construct without arguments", ole_class)
    m.attempt("construct with one argument", ole_class, frame._graphicFrame.graphicData)
    m.attempt(
        "construct with a parent that has no part",
        lambda: ole_class(frame._graphicFrame.graphicData, object()).blob,
    )
    for name in (SHAPES, CHART, CELLS):
        other = m.root.Presentation(m.fixture(name))
        for s_idx, i, shape in graphic_frames(other):
            m.attempt(f"{name} {s_idx}.{i} ole_format", getattr, shape, "ole_format")
    xml = str(frame._element.xml)
    shown = {}
    for label, attrs in (
        ("icon off", 'showAsIcon="0"'),
        ("icon absent", ""),
        ("icon on", 'showAsIcon="1"'),
    ):
        link = m.imp("oxml").parse_xml(LINKED_OLE % (90 + len(shown), "rId3", attrs))
        slide.shapes._spTree.append(link)
        shown[label] = slide.shapes[len(slide.shapes) - 1]
        m.record(
            label,
            [
                type(shown[label]).__name__,
                shown[label].shape_type,
                shown[label].ole_format.show_as_icon,
                shown[label].ole_format.blob is None,
                shown[label].ole_format.prog_id,
            ],
        )
    m.record(
        "linked frame kinds",
        [
            shown[label].shape_type == MSO_SHAPE_TYPE.LINKED_OLE_OBJECT
            for label in shown
        ],
    )
    embedded_xml = (
        (LINKED_OLE % (99, "rId77", ""))
        .replace("<p:link", "<p:embed")
        .replace(' updateAutomatic="1"', "")
    )
    noid = m.imp("oxml").parse_xml(embedded_xml)
    slide.shapes._spTree.append(noid)
    embedded_missing = slide.shapes[len(slide.shapes) - 1]
    m.record(
        "embedded with an unknown rId",
        [embedded_missing.shape_type, embedded_missing.ole_format.prog_id],
    )
    m.attempt("blob of an unknown rId", lambda: embedded_missing.ole_format.blob)
    slide.shapes._spTree.remove(noid)
    m.record("removed again", len(slide.shapes))
    twin = m.imp("oxml").parse_xml(xml)
    slide.shapes._spTree.append(twin)
    second = slide.shapes[len(slide.shapes) - 1]
    m.record(
        "two frames share one part",
        [
            ole_facts(second)[:5],
            second.ole_format.blob == frame.ole_format.blob,
            slide.part.related_part("rId3") is slide.part.related_part("rId3"),
        ],
    )
    m.record(
        "related part is a plain part", type(slide.part.related_part("rId3")).__name__
    )
    path = os.path.join(out, "ole-shared.pptx")
    prs.save(path)
    reopened = m.root.Presentation(path)
    frames = [s for _, _, s in graphic_frames(reopened)]
    m.record(
        "reopened",
        [
            ole_facts(f)[:5]
            for f in frames
            if f.has_chart is False
            and f.has_table is False
            and f._graphicFrame.has_oleobj
        ],
    )
    m.record(
        "reopened part", type(reopened.slides[0].part.related_part("rId3")).__name__
    )


def _traced(blob):
    log = []

    class Trace(io.BytesIO):
        def read(self, *a):
            log.append(("read", a))
            return super().read(*a)

        def seek(self, *a):
            log.append(("seek", a))
            return super().seek(*a)

    return Trace(blob), log


def _rels(part):
    return [
        [
            r.rId,
            r.reltype.rsplit("/", 1)[1],
            str(r.target_part.partname),
            r.target_part.content_type,
        ]
        for r in part.rels.values()
        if not r.is_external
    ]


def _frame(frame):
    return [
        type(frame).__name__,
        frame.name,
        frame.shape_id,
        frame.shape_type,
        [frame.left, frame.top, frame.width, frame.height],
        [type(frame.width).__name__, type(frame.left).__name__],
        frame.has_chart,
        frame.has_table,
        ole_facts(frame)[2:5],
    ]


def _blank(m):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    return prs, slide


@scenario
def scn_embed_docx_pptx_xlsx_custom_progid_icon(m, out):
    PROG_ID = m.imp("enum.shapes").PROG_ID
    prs, slide = _blank(m)
    for member in (PROG_ID.XLSX, PROG_ID.DOCX, PROG_ID.PPTX):
        stream, log = _traced(b"BYTES-" + member.name.encode())
        frame = slide.shapes.add_ole_object(stream, member, 0, 0)
        m.record(
            f"member {member.name}",
            [log, _frame(frame), _rels(slide.part)[-2:], str(frame._element.xml)],
        )
    base = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, base, ignore_errors=True)
    paths = {}
    for kind in ("docx", "pptx", "xlsx"):
        paths[kind] = os.path.join(base, f"embedded.{kind}")
        with open(paths[kind], "wb") as f:
            f.write(b"PK\x03\x04" + kind.encode() * 20)
    for kind, member in (
        ("docx", PROG_ID.DOCX),
        ("pptx", PROG_ID.PPTX),
        ("xlsx", PROG_ID.XLSX),
    ):
        frame = slide.shapes.add_ole_object(paths[kind], member, 1, 2, 3, 4)
        m.record(f"file {kind}", [_frame(frame), _rels(slide.part)[-2:]])
    frame = slide.shapes.add_ole_object(io.BytesIO(b"B"), "Foo.Bar.1", 1, 2)
    m.record("str progId", [_frame(frame), _rels(slide.part)[-2:]])
    frame = slide.shapes.add_ole_object(io.BytesIO(b"C"), 42, 1, 2)
    m.record(
        "int progId",
        [_frame(frame), _rels(slide.part)[-2:], str(frame._element.xml)[-700:]],
    )
    frame = slide.shapes.add_ole_object(io.BytesIO(b"D"), None, 1, 2)
    m.record("none progId", [frame.ole_format.prog_id, _rels(slide.part)[-2:]])
    same = slide.shapes.add_ole_object(io.BytesIO(b"B"), "Foo.Bar.1", 1, 2)
    m.record(
        "the same blob twice is not shared", [_frame(same), _rels(slide.part)[-2:]]
    )
    png = images.png(20, 10)
    icon_path = os.path.join(base, "icon.png")
    with open(icon_path, "wb") as f:
        f.write(png)
    custom = slide.shapes.add_ole_object(
        io.BytesIO(b"F"), PROG_ID.DOCX, 1, 2, 111, 222, None, 333, 444
    )
    m.record("custom sizes", [_frame(custom), str(custom._element.xml)[-1500:]])
    by_path = slide.shapes.add_ole_object(
        io.BytesIO(b"G"),
        PROG_ID.PPTX,
        1,
        2,
        icon_file=icon_path,
        icon_width=50,
        icon_height=60,
    )
    m.record("custom icon by path", [_frame(by_path), _rels(slide.part)[-2:]])
    by_stream = slide.shapes.add_ole_object(
        io.BytesIO(b"H"), PROG_ID.XLSX, 1, 2, icon_file=io.BytesIO(png)
    )
    m.record(
        "custom icon by stream shares the part",
        [_frame(by_stream), _rels(slide.part)[-2:]],
    )
    for w, h in ((None, None), (7, None), (None, 9), (0, 0)):
        got = slide.shapes.add_ole_object(io.BytesIO(b"S"), "x.y", 1, 2, w, h)
        m.record(f"size {w} {h}", [got.width, got.height])
    big = slide.shapes.add_ole_object(io.BytesIO(b"BIG"), "x.y", 10**30, -5, 10**20)
    m.record(
        "huge geometry",
        [[big.left, big.top, big.width, big.height], str(big._element.xml)[-1100:]],
    )
    keyword = slide.shapes.add_ole_object(
        object_file=io.BytesIO(b"K"),
        prog_id=PROG_ID.XLSX,
        left=1,
        top=2,
        icon_height=77,
    )
    m.record("keywords", [_frame(keyword), str(keyword._element.xml)[-500:]])
    group = slide.shapes.add_group_shape()
    inside = group.shapes.add_ole_object(io.BytesIO(b"I"), PROG_ID.XLSX, 5, 6)
    m.record(
        "in a group",
        [
            inside.name,
            inside.shape_id,
            group.left,
            group.top,
            group.width,
            group.height,
            _rels(slide.part)[-2:],
        ],
    )
    m.record(
        "the slide shapes",
        [[type(s).__name__, s.name, s.shape_id] for s in slide.shapes],
    )
    path = os.path.join(out, "embed-ole.pptx")
    prs.save(path)
    with zipfile.ZipFile(path) as z:
        names = sorted(
            n for n in z.namelist() if n.startswith(("ppt/embeddings", "ppt/media"))
        )
        m.record("members", names)
        m.record("blobs", [[n, hashlib.sha1(z.read(n)).hexdigest()[:8]] for n in names])
        content_types = z.read("[Content_Types].xml").decode()
        m.record(
            "content types",
            sorted(
                re.findall(
                    r'<(?:Default Extension|Override PartName)="([^"]+)" ContentType="([^"]+)"',
                    content_types,
                )
            ),
        )
    reopened = m.root.Presentation(path)
    rslide = reopened.slides[0]
    m.record(
        "reopened",
        [
            [
                type(s).__name__,
                s.name,
                s.shape_type,
                s.ole_format.prog_id,
                s.ole_format.blob[:8],
            ]
            for s in rslide.shapes
            if type(s).__name__ == "GraphicFrame"
        ],
    )
    m.record("reopened rels", _rels(rslide.part))
    m.record(
        "reopened part classes",
        sorted(
            {
                type(rslide.part.related_part(r.rId)).__name__
                for r in rslide.part.rels.values()
                if r.reltype.endswith("/package")
            }
        ),
    )
    extra = rslide.shapes.add_ole_object(io.BytesIO(b"AFTER"), PROG_ID.XLSX, 0, 0)
    m.record("reopened add", [_frame(extra), _rels(rslide.part)[-2:]])


@scenario
def scn_ole_failure_states(m, out):
    PROG_ID = m.imp("enum.shapes").PROG_ID
    _prs, slide = _blank(m)
    first = slide.shapes.add_ole_object(io.BytesIO(b"FIRST"), PROG_ID.XLSX, 0, 0)
    state = lambda: [len(slide.shapes), _rels(slide.part)]
    m.record("after the first", [_frame(first), state()])
    m.attempt(
        "quote in the progId",
        slide.shapes.add_ole_object,
        io.BytesIO(b"Q"),
        'a"b',
        1,
        2,
    )
    m.record("after the quote", state())
    m.attempt(
        "angle bracket in the progId",
        slide.shapes.add_ole_object,
        io.BytesIO(b"Q2"),
        "a<b",
        1,
        2,
    )
    m.record("after the bracket", state())
    m.attempt(
        "ampersand in the progId",
        slide.shapes.add_ole_object,
        io.BytesIO(b"Q3"),
        "a&b",
        1,
        2,
    )
    m.record("after the ampersand", state())
    m.attempt(
        "bad icon",
        slide.shapes.add_ole_object,
        io.BytesIO(b"G"),
        PROG_ID.PPTX,
        1,
        2,
        icon_file=io.BytesIO(b"bad"),
    )
    m.record("after the bad icon", state())
    m.attempt(
        "missing icon path",
        slide.shapes.add_ole_object,
        io.BytesIO(b"G2"),
        PROG_ID.PPTX,
        1,
        2,
        icon_file="/nonexistent/icon.png",
    )
    m.record("after the missing icon", state())
    m.attempt(
        "missing path",
        slide.shapes.add_ole_object,
        "/nonexistent/x.xlsx",
        PROG_ID.XLSX,
        1,
        2,
    )
    m.attempt("directory", slide.shapes.add_ole_object, "/", PROG_ID.XLSX, 1, 2)
    m.attempt(
        "no seek attribute", slide.shapes.add_ole_object, object(), PROG_ID.XLSX, 1, 2
    )
    # the text stream case is a strict xfail in tests/test_ole_text_stream.py
    m.record("after the file errors", state())

    class NoSeek:
        seek = None

        def read(self):
            return b"NS"

    shape = slide.shapes.add_ole_object(NoSeek(), "x", 1, 2)
    m.record("seek is None", [shape.ole_format.blob, shape.name])
    m.attempt(
        "size is a string",
        slide.shapes.add_ole_object,
        io.BytesIO(b"S"),
        PROG_ID.XLSX,
        "a",
        2,
    )
    m.record("after the size", state())
    m.attempt(
        "icon size is a string",
        slide.shapes.add_ole_object,
        io.BytesIO(b"S2"),
        PROG_ID.XLSX,
        1,
        2,
        icon_width="w",
    )
    m.record("after the icon size", state())
    m.attempt("no progId", slide.shapes.add_ole_object, io.BytesIO(b"x"), 1)
    m.attempt(
        "too many arguments",
        slide.shapes.add_ole_object,
        *([io.BytesIO(b"x"), "p", 1, 2] + [None] * 6),
    )
    m.attempt(
        "unknown keyword",
        slide.shapes.add_ole_object,
        io.BytesIO(b"x"),
        "p",
        1,
        2,
        name="n",
    )
    table = slide.shapes.add_table(1, 1, 1, 2, 3, 4)
    m.attempt("table ole_format", getattr, table, "ole_format")
    m.record("final", [state(), [s.name for s in slide.shapes]])
