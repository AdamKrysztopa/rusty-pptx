"""Module names and the class a missing attribute names."""

from tests.oracle.harness import scenario
from tests.oracle.parity_kit import said

NOWHERE = "zz_nope"


@scenario(owner="T30")
def scn_axis_orientation_values(m, out):
    oxml_axis = m.imp("oxml.chart.axis")
    chart_axis = m.imp("chart.axis")
    values = oxml_axis.ST_Orientation
    m.record(
        "values",
        [
            values.__name__,
            values.MAX_MIN,
            values.MIN_MAX,
            list(values._members),
            values is chart_axis.ST_Orientation,
        ],
    )


def instances(m):
    package = m.imp("opc.package")
    pack_uri = m.imp("opc.packuri").PackURI
    serialized = m.imp("opc.serialized")
    writer = m.imp("chart.xmlwriter")
    data = m.imp("chart.data").CategoryChartData()
    data.categories = ["a"]
    data.add_series("s", (1,))
    kinds = m.imp("enum.chart").XL_CHART_TYPE
    prs = m.root.Presentation()
    part = package.Part(pack_uri("/a.bin"), "x/y", prs.part.package, b"1")
    xml_part = package.XmlPart(
        pack_uri("/a.xml"), "x/y", prs.part.package, m.imp("oxml").parse_xml("<a/>")
    )
    embedded = m.imp("parts.embeddedpackage")
    yield "part", part
    yield "xml part", xml_part
    yield "presentation part", prs.part
    yield "package", prs.part.package
    yield "opc package", package.OpcPackage("x")
    for name in (
        "EmbeddedPackagePart",
        "EmbeddedXlsxPart",
        "EmbeddedDocxPart",
        "EmbeddedPptxPart",
    ):
        cls = getattr(embedded, name)
        yield name, cls(pack_uri("/e.bin"), "x/y", prs.part.package, b"1")
    prs.core_properties.title = "t"
    yield (
        "core properties part",
        prs.part.package.part_related_by(
            m.imp("opc.constants").RELATIONSHIP_TYPE.CORE_PROPERTIES
        ),
    )
    yield "relationship", next(iter(prs.part.rels.values()))
    yield "loader", package._PackageLoader("x", prs.part.package)
    yield "content type map", package._ContentTypeMap({}, {})
    yield "package writer", serialized.PackageWriter("x", None, [])
    yield "content types item", serialized._ContentTypesItem([])
    yield "zip writer", serialized._ZipPkgWriter("x")
    for kind in (
        kinds.AREA,
        kinds.BAR_CLUSTERED,
        kinds.DOUGHNUT,
        kinds.LINE,
        kinds.PIE,
        kinds.RADAR,
    ):
        yield f"writer {kind.name}", writer.ChartXmlWriter(kind, data)
    for name, kind in (("xy", kinds.XY_SCATTER), ("bubble", kinds.BUBBLE)):
        points = (
            m.imp("chart.data").XyChartData()
            if name == "xy"
            else m.imp("chart.data").BubbleChartData()
        )
        yield f"writer {name}", writer.ChartXmlWriter(kind, points)
    yield "base writer", writer._BaseChartXmlWriter(kinds.PIE, data)


@scenario(owner="T30", min_results=20)
def scn_a_missing_attribute_names_the_class(m, out):
    for label, value in instances(m):
        m.record(
            label,
            [
                said(m, lambda v=value: getattr(v, NOWHERE)),
                said(m, lambda v=value: v[0]),
                said(m, lambda v=value: len(v)),
                said(m, lambda v=value: v()),
            ],
        )
    base = m.imp("parts.embeddedpackage").EmbeddedPackagePart

    class Package:
        def next_partname(self, template):
            return template

    m.record("new on the base class", said(m, lambda: base.new(b"x", Package())))
