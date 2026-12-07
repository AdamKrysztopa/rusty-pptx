"""`pptx.parts.chart.ChartPart` as a deck's chart parts read it: the class, partname and content
type of the part, the `Chart` and `ChartWorkbook` it holds and their identity, before and after a
save and a reopen."""

from tests.oracle.chart_kit import embedded_workbooks, reopen
from tests.oracle.harness import scenario

CHART_DECKS = (
    "cht-axis-props.pptx",
    "cht-category-access.pptx",
    "cht-chart-props.pptx",
    "cht-chart-type.pptx",
    "cht-charts.pptx",
    "cht-datalabels.pptx",
    "cht-gridlines-props.pptx",
    "cht-legend-props.pptx",
    "cht-legend.pptx",
    "cht-marker-props.pptx",
    "cht-plot-props.pptx",
    "cht-point-access.pptx",
    "cht-point-props.pptx",
    "cht-replace-data.pptx",
    "cht-series.pptx",
    "cht-ticklabels-props.pptx",
)


def chart_frames(prs):
    for s_idx, slide in enumerate(prs.slides):
        for i, shape in enumerate(slide.shapes):
            if type(shape).__name__ == "GraphicFrame" and shape.has_chart:
                yield s_idx, i, shape


def read_model(m, label, prs):
    for s_idx, i, frame in chart_frames(prs):
        key = f"{label} {s_idx}.{i}"
        part = frame.chart_part
        m.record(
            key + " part",
            [
                type(part).__name__,
                str(part.partname),
                part.content_type,
                type(part.chart).__name__,
                type(part.chart_workbook).__name__,
                part.partname_template,
            ],
        )
        m.record(
            key + " identity",
            [
                part.chart is part.chart,
                part.chart_workbook is part.chart_workbook,
                frame.chart is frame.chart,
                frame.chart_part is frame.chart_part,
                frame.chart._workbook is part.chart_workbook,
                part.chart._element is part._element,
                part.chart.part is part,
            ],
        )


@scenario
def scn_chart_part_read_model(m, out):
    for name in CHART_DECKS:
        prs = m.root.Presentation(m.fixture(name))
        read_model(m, name, prs)
        read_model(m, name + " again", prs)
        again = reopen(m, prs, out, name.removesuffix(".pptx"))
        read_model(m, name + " reopened", again)
    template = m.root.Presentation(m.fixture("cht-charts.pptx"))
    cls = type(next(f for _, _, f in chart_frames(template)).chart_part)
    m.record(
        "class",
        [cls.__name__, [c.__name__ for c in cls.__mro__], cls.partname_template],
    )
    m.attempt(
        "hash", hash, next(f for _, _, f in chart_frames(template)).chart_part.chart
    )


@scenario
def scn_chart_outlives_presentation(m, out):
    import gc

    prs = m.root.Presentation(m.fixture("cht-charts.pptx"))
    frame = next(f for _, _, f in chart_frames(prs))
    chart = frame.chart
    m.record(
        "before", [type(chart._workbook).__name__, chart._workbook is chart._workbook]
    )
    del frame, prs
    gc.collect()
    m.attempt(
        "after",
        lambda: [type(chart._workbook).__name__, chart._workbook is chart._workbook],
    )
    m.attempt("part", lambda: [type(chart.part).__name__, str(chart.part.partname)])
    m.attempt("chart_space", lambda: chart._chartSpace.tag)


def parts_named(prs, *needles):
    return sorted(
        str(p.partname)
        for p in prs.part.package.iter_parts()
        if any(n in str(p.partname) for n in needles)
    )


def rel_rows(part):
    return [
        [rel.rId, rel.reltype.rsplit("/", 1)[1], str(rel.target_part.partname)]
        for rel in part.rels.values()
        if not rel.is_external
    ]


@scenario
def scn_chart_workbook_get_set_update(m, out):
    from tests.oracle.chart_kit import chart, xml

    embedded_workbooks(m)

    prs, ch = chart(m, "COLUMN_CLUSTERED")
    part = ch.part
    wb = part.chart_workbook
    xlsx = wb.xlsx_part
    m.record(
        "attached",
        [
            type(xlsx).__name__,
            str(xlsx.partname),
            xlsx.content_type,
            xlsx.blob[:2],
            wb.xlsx_part is xlsx,
            rel_rows(part),
            sorted(vars(wb)),
        ],
    )
    m.record(
        "update existing",
        [
            wb.update_from_xlsx_blob(b"NEW"),
            wb.xlsx_part is xlsx,
            xlsx.blob,
            str(xlsx.partname),
            rel_rows(part),
        ],
    )
    m.attempt("update no args", wb.update_from_xlsx_blob)
    m.attempt("update keyword", lambda: wb.update_from_xlsx_blob(xlsx_blob=b"K"))
    m.record("after keyword", xlsx.blob)

    pk = prs.part.package
    CT = m.imp("opc.constants").CONTENT_TYPE
    ChartPart = m.imp("parts.chart").ChartPart
    data = m.imp("chart.data")
    cd = data.CategoryChartData()
    cd.categories = ["a"]
    cd.add_series("S", (1,))
    bare = ChartPart.load(
        pk.next_partname(ChartPart.partname_template),
        CT.DML_CHART,
        pk,
        cd.xml_bytes(m.imp("enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED),
    )
    bwb = bare.chart_workbook
    m.record(
        "bare before",
        [bwb.xlsx_part, rel_rows(bare), xml(bare._element).count("externalData")],
    )
    bwb.update_from_xlsx_blob(b"ONE")
    new = bwb.xlsx_part
    m.record(
        "bare after",
        [
            type(new).__name__,
            str(new.partname),
            new.blob,
            rel_rows(bare),
            xml(bare._element)[xml(bare._element).index("<c:externalData") :],
        ],
    )
    other = m.imp("parts.embeddedpackage").EmbeddedXlsxPart.new(b"TWO", pk)
    bwb.xlsx_part = other
    m.record(
        "set again",
        [
            bwb.xlsx_part is other,
            rel_rows(bare),
            xml(bare._element).count("externalData"),
        ],
    )
    m.attempt("set none", lambda: setattr(bwb, "xlsx_part", None))
    m.attempt("delete", lambda: delattr(bwb, "xlsx_part"))
    text = (
        cd.xml_bytes(m.imp("enum.chart").XL_CHART_TYPE.PIE)
        .decode()
        .replace(
            "</c:chartSpace>",
            '<c:externalData r:id="rId9"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>',
        )
    )
    dangling = ChartPart.load(
        pk.next_partname(ChartPart.partname_template), CT.DML_CHART, pk, text.encode()
    )
    m.attempt("dangling", lambda: dangling.chart_workbook.xlsx_part)

    class Space:
        xlsx_part_rId = "rId7"

        def __init__(self):
            self.calls = []

        def get_or_add_externalData(self):
            self.calls.append("get_or_add_externalData")
            return self

    class Owner:
        package = pk

        def __init__(self):
            self.calls = []

        def related_part(self, rId):
            self.calls.append(("related_part", rId))
            return ("part", rId)

        def relate_to(self, part, reltype):
            self.calls.append(("relate_to", part, reltype.rsplit("/", 1)[1]))
            return "rId42"

    space, owner = Space(), Owner()
    fake = m.imp("parts.chart").ChartWorkbook(space, owner)
    m.record("mock get", [fake.xlsx_part, owner.calls])
    fake.xlsx_part = "PART"
    m.record("mock set", [owner.calls, space.calls, getattr(space, "rId", None)])
    space2 = Space()
    space2.xlsx_part_rId = None
    fake2 = m.imp("parts.chart").ChartWorkbook(space2, Owner())
    m.record("mock none", fake2.xlsx_part)
    out_path = f"{out}/workbook.pptx"
    prs.save(out_path)
    again = m.root.Presentation(out_path)
    frame = next(f for _, _, f in chart_frames(again))
    wb2 = frame.chart_part.chart_workbook
    m.record(
        "reopened",
        [
            type(wb2.xlsx_part).__name__,
            str(wb2.xlsx_part.partname),
            wb2.xlsx_part.blob,
            wb2.xlsx_part is wb2.xlsx_part,
        ],
    )


@scenario
def scn_attached_chart_graph_after_reopen(m, out):
    from tests.oracle.chart_kit import chart

    embedded_workbooks(m)

    for kind in (
        "COLUMN_CLUSTERED",
        "PIE",
        "XY_SCATTER",
        "BUBBLE",
        "LINE_MARKERS",
        "RADAR",
        "AREA",
        "DOUGHNUT",
    ):
        prs, ch = chart(m, kind, cats=4, series=2)
        slide = prs.slides[0]
        second = slide.shapes.add_chart(
            getattr(m.imp("enum.chart").XL_CHART_TYPE, kind),
            100,
            100,
            200,
            200,
            _same_data(m, kind),
        )
        label = kind
        m.record(
            label + " graph",
            [
                parts_named(prs, "chart", "embeddings"),
                rel_rows(slide.part),
                rel_rows(ch.part),
                rel_rows(second.chart_part),
                [
                    str(p.partname) + " " + p.content_type
                    for p in (ch.part, second.chart_part)
                ],
                [f.name for f in slide.shapes],
                [f.shape_id for f in slide.shapes],
            ],
        )
        path = f"{out}/{kind}.pptx"
        prs.save(path)
        again = m.root.Presentation(path)
        frames = [f for _, _, f in chart_frames(again)]
        m.record(
            label + " reopened",
            [
                [type(f.chart_part).__name__ for f in frames],
                [str(f.chart_part.partname) for f in frames],
                [type(f.chart_part.chart_workbook.xlsx_part).__name__ for f in frames],
                [str(f.chart_part.chart_workbook.xlsx_part.partname) for f in frames],
                [rel_rows(f.chart_part) for f in frames],
                parts_named(again, "chart", "embeddings"),
            ],
        )
        again.save(f"{out}/{kind}-again.pptx")
        third = m.root.Presentation(f"{out}/{kind}-again.pptx")
        m.record(label + " again", parts_named(third, "chart", "embeddings"))


def _same_data(m, kind):
    from tests.oracle.chart_kit import BUBBLE, KINDS, XY

    data = m.imp("chart.data")
    shape = KINDS[kind]
    if shape == "category":
        cd = data.CategoryChartData()
        cd.categories = ["x", "y"]
        cd.add_series("T", (1, 2))
        return cd
    cd = data.XyChartData() if shape == XY else data.BubbleChartData()
    s = cd.add_series("T")
    if shape == BUBBLE:
        s.add_data_point(1, 2, 3)
    else:
        s.add_data_point(1, 2)
    return cd


def state(prs, slide):
    pk = prs.part.package
    return [
        len(slide.shapes),
        parts_named(prs, "chart", "embeddings"),
        rel_rows(slide.part),
        str(pk.next_partname("/ppt/charts/chart%d.xml")),
        str(pk.next_partname("/ppt/embeddings/Microsoft_Excel_Sheet%d.xlsx")),
    ]


@scenario
def scn_add_chart_failure_leaves_no_part(m, out):
    embedded_workbooks(m)
    data = m.imp("chart.data")
    enum = m.imp("enum.chart").XL_CHART_TYPE
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    good = data.CategoryChartData()
    good.categories = ["a", "b"]
    good.add_series("S", (1, 2))
    slide.shapes.add_chart(enum.PIE, 0, 0, 100, 100, good)
    m.record("first", state(prs, slide))

    def attempt(label, chart_type, cd, *geometry):
        geometry = geometry or (0, 0, 100, 100)
        m.attempt(label, lambda: slide.shapes.add_chart(chart_type, *geometry, cd))
        m.record(label + " state", state(prs, slide))

    attempt("unsupported", enum.THREE_D_AREA, good)
    attempt("unsupported str", "x", good)
    attempt("none type", None, good)
    bad = data.CategoryChartData()
    bad.categories = ["a"]
    bad.add_series("n", (object(),))
    attempt("object value", enum.PIE, bad)
    amp = data.CategoryChartData(number_format="0&0")
    amp.categories = ["a"]
    amp.add_series("n", (1,))
    attempt("ampersand format", enum.COLUMN_CLUSTERED, amp)

    class NoBlob(data.CategoryChartData):
        @property
        def xlsx_blob(self):
            raise RuntimeError("no workbook")

    nb = NoBlob()
    nb.categories = ["a"]
    nb.add_series("n", (1,))
    attempt("xlsx_blob raises", enum.COLUMN_CLUSTERED, nb)

    class NoXml(data.CategoryChartData):
        def xml_bytes(self, chart_type):
            raise RuntimeError("no xml")

    nx = NoXml()
    nx.categories = ["a"]
    nx.add_series("n", (1,))
    attempt("xml_bytes raises", enum.COLUMN_CLUSTERED, nx)
    attempt("str position", enum.PIE, good, "a", 0, 100, 100)
    attempt("none data", enum.PIE, None)
    attempt("wrong data kind", enum.XY_SCATTER, good)
    m.attempt("arity", slide.shapes.add_chart, enum.PIE, 0, 0, 100, 100)
    m.attempt(
        "keywords",
        lambda: slide.shapes.add_chart(
            chart_type=enum.PIE, x=0, y=0, cx=1, cy=1, chart_data=good
        ),
    )
    m.record("keywords state", state(prs, slide))
    part = slide.part
    m.attempt("add_chart_part no args", part.add_chart_part)
    m.attempt("add_chart_part one", part.add_chart_part, enum.PIE)
    m.attempt("add_chart_part too many", part.add_chart_part, enum.PIE, good, 3)
    m.attempt(
        "add_chart_part keyword", lambda: part.add_chart_part(chart_data=good, extra=1)
    )
    chart_part = m.imp("parts.chart").ChartPart
    m.attempt("ChartPart.new two", chart_part.new, enum.PIE, good)
    m.attempt("ChartPart.new four", chart_part.new, enum.PIE, good, prs.part.package, 1)
    m.attempt(
        "ChartPart.new keywords",
        lambda: str(
            chart_part.new(
                chart_type=enum.PIE, chart_data=good, package=prs.part.package
            ).partname
        ),
    )
    m.record("after arity", state(prs, slide))
    attempt("after failures", enum.DOUGHNUT, good)
    prs.save(f"{out}/failures.pptx")
