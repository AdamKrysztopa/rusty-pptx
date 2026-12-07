"""`pptx.oxml.shapes.graphfrm`: the graphic-frame factories (table, chart, OLE object), the members that read a frame's
graphic data, the OLE-object members, and `CT_GroupShape.add_table`."""

# (the lambdas handed to `m.attempt` run inside the loop that makes them)

from tests.oracle.harness import scenario

SHAPES = "shp-shapes.pptx"
CHART = "shp-access-chart.pptx"
OLE = "shp-access-ole-object.pptx"
NS = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
)


def tools(m):
    return (
        m.imp("oxml").parse_xml,
        m.imp("oxml.shapes.graphfrm").CT_GraphicalObjectFrame,
        m.imp("oxml.shapes.groupshape").CT_GroupShape,
    )


def norm(value):
    if isinstance(value, (list, tuple)):
        return [norm(v) for v in value]
    if hasattr(value, "xpath") and hasattr(value, "tag"):
        return ["element", value.tag]
    return value


def frames(prs):
    for s_idx, slide in enumerate(prs.slides):
        for i, shape in enumerate(slide.shapes):
            if shape.element.tag.endswith("}graphicFrame"):
                yield f"slide {s_idx} shape {i}", shape.element


def frame_xml(data_attrs="", data="", extra=""):
    return (
        f'<p:graphicFrame {NS}><p:nvGraphicFramePr><p:cNvPr id="2" name="F"/><p:cNvGraphicFramePr/><p:nvPr/>'
        f'</p:nvGraphicFramePr><p:xfrm><a:off x="1" y="2"/><a:ext cx="3" cy="4"/></p:xfrm>'
        f"<a:graphic><a:graphicData{data_attrs}>{data}</a:graphicData></a:graphic>{extra}</p:graphicFrame>"
    )


@scenario
def scn_graphic_frame_factories(m, out):
    parse_xml, Frame, _ = tools(m)
    for args in (
        (2, "Name", 1, 2, 3, 4),
        (1, "{X}-{CY}", 11, 22, 33, 44),
        (1, "Totals {Y}{NAME}{ID}", 11, 22, 33, 44),
        ("{NAME}", "n", "{X}", "{Y}", "{CX}", "{CY}"),
        (1, "A & B", 1, 2, 3, 4),
        (1, "A<B", 1, 2, 3, 4),
        ("x", "y", "1", "2", "3", "4"),
        (1.5, 2, 3.5, 4, 5, 6),
        (10**30, "n", -(10**30), 0, 1, 2),
        (None, None, None, None, None, None),
        (True, False, True, False, True, False),
        (1, 'quo"te', 1, 2, 3, 4),
        (1, "é" + chr(0x2028), 1, 2, 3, 4),
        (1, "n", 1, 2, 3),
    ):
        m.attempt(
            f"new_graphicFrame{args}",
            lambda a=args: str(Frame.new_graphicFrame(*a).xml),
        )
    m.attempt(
        "new_graphicFrame via instance",
        lambda: str(parse_xml(frame_xml()).new_graphicFrame(1, "n", 1, 2, 3, 4).xml),
    )
    m.attempt(
        "new_graphicFrame kw",
        lambda: str(Frame.new_graphicFrame(id_=1, name="n", x=1, y=2, cx=3, cy=4).xml),
    )
    for args in (
        (1, "Table 1", 2, 3, 10, 20, 300, 100),
        (1, "T", 1, 1, 0, 0, 0, 0),
        (1, "T", 3, 3, 1, 2, 2, 2),
        (1, "T", 0, 3, 1, 2, 30, 40),
        (1, "T", 3, 0, 1, 2, 30, 40),
        (1, "T", 2.0, 3, 1, 2, 30, 40),
        (1, "T", 2, 3, 1, 2, 10**30, 40),
        (1, "T", 2, 3, 1, 2, 30, -9),
        (1, "T", "2", 3, 1, 2, 30, 40),
        (1, "A&B", 2, 2, 1, 2, 30, 40),
        (1, "{CY}{X}", 2, 2, 1, 2, 30, 40),
        (1, "T", 2, 2, 1, 2, 30),
    ):
        m.attempt(
            f"new_table_graphicFrame{args}",
            lambda a=args: str(Frame.new_table_graphicFrame(*a).xml),
        )
    m.attempt(
        "new_table_graphicFrame via instance",
        lambda: str(
            parse_xml(frame_xml()).new_table_graphicFrame(1, "n", 1, 1, 1, 2, 3, 4).xml
        ),
    )
    m.attempt(
        "new_table_graphicFrame kw",
        lambda: str(
            Frame.new_table_graphicFrame(
                id_=1, name="n", rows=1, cols=1, x=1, y=2, cx=3, cy=4
            ).xml
        ),
    )
    for args in (
        (3, "Chart 2", "rId7", 1, 2, 300, 100),
        (3, "C", "r&Id", 1, 2, 3, 4),
        (3, "C", 'r"Id', 1, 2, 3, 4),
        (3, "C", None, 1, 2, 3, 4),
        (3, "C", 5, 1, 2, 3, 4),
        (3, "C", "rId1", 1, 2, 3),
    ):
        m.attempt(
            f"new_chart_graphicFrame{args}",
            lambda a=args: str(Frame.new_chart_graphicFrame(*a).xml),
        )
    m.attempt(
        "new_chart_graphicFrame via instance",
        lambda: str(
            parse_xml(frame_xml())
            .new_chart_graphicFrame(1, "n", "rId1", 1, 2, 3, 4)
            .xml
        ),
    )
    for args in (
        (4, "Object 3", "rId2", "Excel.Sheet.12", "rId3", 10, 20, 30, 40, 50, 60),
        (4, "O", "r&", "Prog<ID", "rI'", 1, 2, 3, 4, 5, 6),
        (4, "O", None, None, None, None, None, None, None, None, None),
        (4, "O", "rId2", "P", "rId3", 1, 2, 3, 4, 5),
    ):
        m.attempt(
            f"new_ole_object_graphicFrame{args}",
            lambda a=args: str(Frame.new_ole_object_graphicFrame(*a).xml),
        )
    m.attempt(
        "new_ole kw",
        lambda: str(
            Frame.new_ole_object_graphicFrame(
                id_=1,
                name="n",
                ole_object_rId="a",
                progId="b",
                icon_rId="c",
                x=1,
                y=2,
                cx=3,
                cy=4,
                imgW=5,
                imgH=6,
            ).xml
        ),
    )
    m.attempt(
        "new_ole via instance",
        lambda: str(
            parse_xml(frame_xml())
            .new_ole_object_graphicFrame(1, "n", "a", "b", "c", 1, 2, 3, 4, 5, 6)
            .xml
        ),
    )
    made = Frame.new_table_graphicFrame(1, "T", 2, 2, 1, 2, 30, 40)
    m.record(
        "made members",
        [
            made.graphicData_uri,
            made.has_oleobj,
            made.is_embedded_ole_obj,
            made.chart_rId,
            norm(made.chart),
            norm(made.graphicData),
            made.get_or_add_xfrm().tag,
        ],
    )
    chart = Frame.new_chart_graphicFrame(3, "C", "rId9", 1, 2, 3, 4)
    m.record(
        "chart members",
        [chart.graphicData_uri, chart.chart_rId, norm(chart.chart), chart.has_oleobj],
    )
    ole = Frame.new_ole_object_graphicFrame(
        4, "O", "rId2", "Excel.Sheet.12", "rId3", 1, 2, 3, 4, 5, 6
    )
    data = ole.xpath("a:graphic/a:graphicData")[0]
    m.record(
        "ole members",
        [
            ole.graphicData_uri,
            ole.has_oleobj,
            ole.is_embedded_ole_obj,
            data.blob_rId,
            data.progId,
            data.showAsIcon,
        ],
    )
    m.record("completed", True)


@scenario
def scn_group_shape_add_table(m, out):
    parse_xml, _, _ = tools(m)
    nsd = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    tree = parse_xml(
        f'<p:spTree {nsd}><p:nvGrpSpPr><p:cNvPr id="1" name="G"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree>'
    )
    added = tree.add_table(2, "Table 1", 2, 3, 10, 20, 300, 100)
    m.record("added", [added.tag, [c.tag for c in tree], str(tree.xml)])
    with_ext = parse_xml(
        f'<p:spTree {nsd}><p:nvGrpSpPr><p:cNvPr id="1" name="G"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/><p:extLst/></p:spTree>'
    )
    with_ext.add_table(2, "T", 1, 1, 1, 2, 3, 4)
    m.record("before extLst", [c.tag for c in with_ext])
    for args in (
        (2, "T", 0, 3, 1, 2, 30, 40),
        (2, "T", 3, 3, 1, 2, 10**30, 40),
        (2, "T", 3, 3, 1, 2, 30),
        (2, "T", "a", 3, 1, 2, 30, 40),
    ):
        before = len(tree)
        m.attempt(f"add_table{args}", lambda a=args: norm(tree.add_table(*a)))
        m.record(f"add_table{args} after", len(tree) - before)
    m.attempt(
        "add_table kw",
        lambda: norm(
            tree.add_table(id_=5, name="n", rows=1, cols=1, x=1, y=2, cx=3, cy=4)
        ),
    )
    grp = parse_xml(
        f'<p:grpSp {nsd}><p:nvGrpSpPr><p:cNvPr id="1" name="G"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:grpSp>'
    )
    m.record(
        "group", [norm(grp.add_table(7, "T", 1, 1, 1, 2, 3, 4)), [c.tag for c in grp]]
    )
    m.record("final", str(tree.xml))
    m.record("completed", True)


@scenario
def scn_graphic_data_members(m, out):
    parse_xml, _, _ = tools(m)
    for name in (SHAPES, CHART, OLE):
        prs = m.root.Presentation(m.fixture(name))
        for label, el in frames(prs):
            tag = f"{name} {label}"
            graphic = el.xpath("a:graphic")[0]
            data = graphic.xpath("a:graphicData")[0]
            m.record(
                tag,
                [
                    el.graphicData_uri,
                    el.chart_rId,
                    norm(el.chart),
                    norm(el.graphicData),
                    el.has_oleobj,
                    el.is_embedded_ole_obj,
                    norm(graphic.chart),
                    data.blob_rId,
                    data.progId,
                    data.showAsIcon,
                    data.is_embedded_ole_obj,
                    norm(data._oleObj),
                    el.get_or_add_xfrm().tag,
                ],
            )
    cases = {
        "ole embed": frame_xml(
            ' uri="http://schemas.openxmlformats.org/presentationml/2006/ole"',
            '<p:oleObj r:id="rId2" progId="P" showAsIcon="1"><p:embed/></p:oleObj>',
        ),
        "ole link": frame_xml(
            ' uri="http://schemas.openxmlformats.org/presentationml/2006/ole"',
            '<p:oleObj r:id="rId2" progId="P"><p:link/></p:oleObj>',
        ),
        "ole neither": frame_xml(
            ' uri="http://schemas.openxmlformats.org/presentationml/2006/ole"',
            "<p:oleObj/>",
        ),
        "ole none": frame_xml(
            ' uri="http://schemas.openxmlformats.org/presentationml/2006/ole"', ""
        ),
        "ole alternate": frame_xml(
            ' uri="http://schemas.openxmlformats.org/presentationml/2006/ole"',
            '<mc:AlternateContent><mc:Choice Requires="v"><p:oleObj r:id="rId1" progId="A"><p:embed/></p:oleObj></mc:Choice>'
            '<mc:Fallback><p:oleObj r:id="rId2" progId="B"><p:link/></p:oleObj></mc:Fallback></mc:AlternateContent>',
        ),
        "ole nested": frame_xml(
            ' uri="http://schemas.openxmlformats.org/presentationml/2006/ole"',
            '<p:oleObj r:id="rId1" progId="A"><p:embed/><p:oleObj r:id="rId9" progId="Z"><p:link/></p:oleObj></p:oleObj>',
        ),
        "ole bad bool": frame_xml(
            ' uri="http://schemas.openxmlformats.org/presentationml/2006/ole"',
            '<p:oleObj showAsIcon="maybe"/>',
        ),
        "chart rid": frame_xml(
            ' uri="http://schemas.openxmlformats.org/drawingml/2006/chart"',
            '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" r:id="rId5"/>',
        ),
        "chart no rid": frame_xml(
            ' uri="http://schemas.openxmlformats.org/drawingml/2006/chart"',
            '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"/>',
        ),
        "chart absent": frame_xml(
            ' uri="http://schemas.openxmlformats.org/drawingml/2006/chart"', ""
        ),
        "table": frame_xml(
            ' uri="http://schemas.openxmlformats.org/drawingml/2006/table"', "<a:tbl/>"
        ),
        "no uri": frame_xml("", ""),
        "no graphic": f'<p:graphicFrame {NS}><p:nvGraphicFramePr><p:cNvPr id="2" name="F"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm/></p:graphicFrame>',
        "no graphicData": f'<p:graphicFrame {NS}><p:nvGraphicFramePr><p:cNvPr id="2" name="F"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm/><a:graphic/></p:graphicFrame>',
    }
    for label, xml in cases.items():
        el = parse_xml(xml)
        for member in (
            "graphicData_uri",
            "chart_rId",
            "chart",
            "graphicData",
            "has_oleobj",
            "is_embedded_ole_obj",
        ):
            m.attempt(f"{label} {member}", lambda e=el, n=member: norm(getattr(e, n)))
        m.attempt(f"{label} get_or_add_xfrm", lambda e=el: norm(e.get_or_add_xfrm()))
        graphics = el.xpath("a:graphic")
        if graphics:
            m.attempt(f"{label} graphic.chart", lambda g=graphics[0]: norm(g.chart))
            datas = graphics[0].xpath("a:graphicData")
            if datas:
                for member in (
                    "blob_rId",
                    "progId",
                    "showAsIcon",
                    "is_embedded_ole_obj",
                    "_oleObj",
                ):
                    m.attempt(
                        f"{label} data.{member}",
                        lambda d=datas[0], n=member: norm(getattr(d, n)),
                    )
                for ole in datas[0].xpath(".//p:oleObj"):
                    m.attempt(f"{label} ole.is_embedded", lambda o=ole: o.is_embedded)
    m.record("completed", True)
