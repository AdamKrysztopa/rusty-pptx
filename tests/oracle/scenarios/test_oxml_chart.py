"""The hand-written members of the `pptx.oxml.chart` element classes, driven through the chart space
of a deck's chart and through trees built from text. Every failing call follows a successful one on
the same tree; each scenario records the XML after the calls that change it.

Probes of python-pptx 1.0.2 (CPython 3.13, 2026-11-24) behind the generator scenario:
  xChart.iter_sers() sorts by c:order when called; the generator walks that snapshot
    (removing a c:ser or changing a c:order after the first next() does not change what follows).
  plotArea.iter_sers() steps xCharts with lxml iterchildren: the next xChart is kept when the
    current one is yielded (removing it afterwards still yields its series), each xChart's c:ser
    snapshot is taken when the outer step reaches it, an xChart appended after the first next() is
    reached.
  send(5) after the first next() and send(None) return the next item; send(5) before the first
    next() is TypeError "can't send non-None value to a just-started generator"; throw() ends the
    generator, a later next() is StopIteration; close() then next() is StopIteration.
  names: iter_sers / CT_PlotArea.iter_sers, <genexpr> / BaseChartElement.iter_sers.<locals>.<genexpr>,
  iter_xCharts / CT_PlotArea.iter_xCharts.
"""

# ruff: noqa: B023
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

from tests.oracle.chart_kit import kids, parse_c, xml
from tests.oracle.harness import scenario

CHARTS = "cht-charts.pptx"


class Opaque:
    """A value no conversion accepts, with a repr that is the same in every run."""

    def __repr__(self):
        return "Opaque()"


OBJ = Opaque()

PLOT_AREA = (
    "<c:plotArea {ns}><c:barChart/><c:catAx/>"
    '<c:lineChart><c:ser><c:idx val="4"/><c:order val="7"/></c:ser></c:lineChart>'
    "<c:fooChart/>"
    '<c:barChart><c:ser><c:idx val="1"/><c:order val="3"/></c:ser>'
    '<c:ser><c:idx val="9"/><c:order val="1"/></c:ser>'
    '<c:ser><c:idx val="2"/><c:order val="1"/></c:ser></c:barChart></c:plotArea>'
)
BAR = (
    "<c:barChart {ns}>"
    '<c:ser><c:idx val="0"/><c:order val="3"/><c:cat><c:strRef><c:strCache><c:ptCount val="4"/>'
    '<c:pt idx="0"><c:v>a</c:v></c:pt><c:pt idx="2"><c:v>c</c:v></c:pt>'
    '<c:pt idx="2"><c:v>c2</c:v></c:pt><c:pt idx="7"><c:v>z</c:v></c:pt>'
    "</c:strCache></c:strRef></c:cat></c:ser>"
    '<c:ser><c:idx val="1"/><c:order val="1"/><c:cat><c:strRef><c:strCache><c:ptCount val="9"/>'
    "</c:strCache></c:strRef></c:cat></c:ser></c:barChart>"
)


def show(value):
    """What a result is, as text both sides agree on (elements as XML, containers by type)."""
    if hasattr(value, "tag") and hasattr(value, "xml"):
        return xml(value)
    if isinstance(value, (list, tuple)):
        return [type(value).__name__, [show(v) for v in value]]
    if type(value).__name__ == "generator":
        return "generator"
    return value


def idx_of(ser):
    """The `c:idx/@val` of a series element as an int."""
    return int(str(ser.xpath("string(c:idx/@val)")))


def factory(m, module, cls):
    """The element class the declaration module `pptx.oxml.chart.<module>` names `cls`."""
    return getattr(m.imp("oxml.chart." + module), cls)


def chart_space(m, name=CHARTS):
    prs = m.root.Presentation(m.fixture(name))
    for slide in prs.slides:
        for shape in slide.shapes:
            if type(shape).__name__ == "GraphicFrame" and shape.has_chart:
                return prs, shape.chart._chartSpace
    raise AssertionError(name)


def step(m, label, fn, *args):
    return m.attempt(label, lambda: show(fn(*args)))


def read_all(m, label, el, names):
    for name in names:
        step(m, f"{label} {name}", lambda n=name: getattr(el, n))


@scenario
def scn_oxml_chart_plot_area(m, out):
    pa = parse_c(m, PLOT_AREA)
    read_all(m, "multi", pa, ("sers", "xCharts", "last_ser", "next_idx", "next_order"))
    step(m, "multi sers idx", lambda: [idx_of(s) for s in pa.sers])
    step(m, "multi xChart tags", lambda: [x.tag.split("}")[1] for x in pa.xCharts])
    empty = parse_c(m, "<c:plotArea {ns}/>")
    read_all(m, "empty", empty, ("sers", "xCharts", "next_idx", "next_order"))
    step(m, "empty last_ser", lambda: empty.last_ser)
    no_order = parse_c(
        m,
        '<c:plotArea {ns}><c:barChart><c:ser><c:idx val="0"/></c:ser></c:barChart></c:plotArea>',
    )
    step(m, "missing order sers", lambda: no_order.sers)
    step(m, "missing order next_idx", lambda: no_order.next_idx)
    bad = parse_c(
        m,
        '<c:plotArea {ns}><c:barChart><c:ser><c:idx val="0"/><c:order val="x"/></c:ser></c:barChart></c:plotArea>',
    )
    step(m, "bad order sers", lambda: bad.sers)
    empty_last = parse_c(
        m,
        "<c:plotArea {ns}><c:lineChart><c:ser><c:idx val='3'/><c:order val='0'/></c:ser></c:lineChart><c:barChart/></c:plotArea>",
    )
    step(m, "last_ser empty last xChart", lambda: empty_last.last_ser)
    unregistered = parse_c(
        m,
        '<c:plotArea {ns}><c:barChart><c:ser><c:idx val="0"/><c:order val="0"/></c:ser></c:barChart><c:pie3DChart/></c:plotArea>',
    )
    step(
        m, "pie3D xCharts", lambda: [x.tag.split("}")[1] for x in unregistered.xCharts]
    )
    read_all(m, "pie3D", unregistered, ("sers", "next_idx"))
    step(m, "pie3D iter_sers", lambda: list(unregistered.iter_sers()))
    huge = parse_c(
        m,
        '<c:plotArea {ns}><c:barChart><c:ser><c:idx val="99999999999999999999999"/><c:order val="1"/></c:ser></c:barChart></c:plotArea>',
    )
    read_all(m, "huge", huge, ("next_idx", "next_order"))
    _prs, space = chart_space(m)
    chart_pa = space.plotArea
    read_all(
        m,
        "fixture",
        chart_pa,
        ("sers", "xCharts", "last_ser", "next_idx", "next_order"),
    )
    m.record("fixture xml", xml(chart_pa)[:400])


@scenario
def scn_oxml_chart_base_chart_element(m, out):
    bar = parse_c(m, BAR)
    read_all(m, "bar", bar, ("cat", "cat_pt_count", "cat_pts", "grouping_val", "sers"))
    step(m, "bar sers idx", lambda: [idx_of(s) for s in bar.sers])
    step(m, "bar new dLbls", lambda: bar._new_dLbls())
    step(m, "bar kids", lambda: kids(bar))
    for text, label in (
        ("<c:barChart {ns}/>", "bar none"),
        ("<c:barChart {ns}><c:grouping/></c:barChart>", "bar bare grouping"),
        ('<c:barChart {ns}><c:grouping val="stacked"/></c:barChart>', "bar stacked"),
        ("<c:lineChart {ns}/>", "line none"),
        (
            '<c:lineChart {ns}><c:grouping val="percentStacked"/></c:lineChart>',
            "line percentStacked",
        ),
        ("<c:pieChart {ns}/>", "pie none"),
        ("<c:areaChart {ns}/>", "area none"),
    ):
        step(
            m,
            label + " grouping_val",
            lambda t=text: parse_c(m, t).grouping_val,
        )
    multi = parse_c(
        m,
        "<c:barChart {ns}><c:ser><c:idx val='0'/><c:order val='0'/><c:cat><c:multiLvlStrRef><c:multiLvlStrCache>"
        "<c:ptCount val='2'/><c:lvl><c:pt idx='0'><c:v>L0a</c:v></c:pt><c:pt idx='1'><c:v>L0b</c:v></c:pt></c:lvl>"
        "<c:lvl><c:pt idx='0'><c:v>L1</c:v></c:pt></c:lvl>"
        "</c:multiLvlStrCache></c:multiLvlStrRef></c:cat></c:ser></c:barChart>",
    )
    read_all(m, "multi", multi, ("cat_pt_count", "cat_pts"))
    step(m, "multi lvls", lambda: multi.cat.lvls)
    no_val = parse_c(
        m,
        "<c:barChart {ns}><c:ser><c:idx val='0'/><c:order val='0'/><c:cat><c:strRef><c:strCache><c:ptCount/></c:strCache></c:strRef></c:cat></c:ser></c:barChart>",
    )
    step(m, "ptCount without val", lambda: no_val.cat_pt_count)
    step(m, "ptCount without val cat_pts", lambda: no_val.cat_pts)
    none = parse_c(m, "<c:barChart {ns}/>")
    read_all(m, "no ser", none, ("cat", "cat_pt_count", "cat_pts", "sers"))
    step(
        m,
        "iter_sers types",
        lambda: [
            type(bar.iter_sers()).__name__,
            list(bar.iter_sers()) == list(bar.sers),
        ],
    )


@scenario
def scn_oxml_chart_chart(m, out):
    _prs, space = chart_space(m)
    chart = space.xpath("c:chart")[0]
    step(m, "has_legend", lambda: chart.has_legend)
    for value in (1, "x", True, 0, None, [], 2.5, {}):

        def set_value(v=value):
            chart.has_legend = v
            return [xml(chart)[:200], chart.has_legend]

        step(m, f"has_legend = {value!r}", set_value)
    step(m, "get_or_add_title", lambda: space.get_or_add_title())
    step(m, "chart kids", lambda: kids(chart))
    step(m, "_new_title", lambda: chart._new_title())
    tree = parse_c(m, "<c:chart {ns}><c:plotArea/></c:chart>")
    step(m, "tree has_legend", lambda: tree.has_legend)
    tree.has_legend = True
    step(m, "tree after set", lambda: xml(tree))
    tree.has_legend = False
    step(m, "tree after clear", lambda: xml(tree))
    step(m, "new_chart", lambda: factory(m, "chart", "CT_Chart").new_chart("rId1"))
    for rid in ("rId1", None, 7, 'a"b', "x&y", "<"):
        step(
            m,
            f"new_chart {rid!r}",
            lambda r=rid: xml(factory(m, "chart", "CT_Chart").new_chart(r)),
        )

    class Fmt:
        def __format__(self, spec):
            return "rId7"

    class Bad:
        def __format__(self, spec):
            raise RuntimeError("fmt")

    step(
        m,
        "new_chart custom __format__",
        lambda: xml(factory(m, "chart", "CT_Chart").new_chart(Fmt())),
    )
    step(
        m,
        "new_chart raising __format__",
        lambda: factory(m, "chart", "CT_Chart").new_chart(Bad()),
    )


@scenario
def scn_oxml_chart_chart_space(m, out):
    _prs, space = chart_space(m)
    read_all(
        m,
        "fixture",
        space,
        (
            "plotArea",
            "catAx_lst",
            "dateAx_lst",
            "valAx_lst",
            "date_1904",
            "xlsx_part_rId",
        ),
    )
    step(
        m,
        "fixture types",
        lambda: [
            type(space.catAx_lst).__name__,
            type(space.dateAx_lst).__name__,
            type(space.valAx_lst).__name__,
        ],
    )
    for text, label in (
        (
            "<c:chartSpace {ns}><c:chart><c:plotArea><c:dateAx/><c:catAx/><c:valAx/><c:valAx/></c:plotArea></c:chart></c:chartSpace>",
            "axes",
        ),
        (
            "<c:chartSpace {ns}><c:chart><c:plotArea/></c:chart><c:date1904/></c:chartSpace>",
            "date1904 bare",
        ),
        (
            '<c:chartSpace {ns}><c:chart><c:plotArea/></c:chart><c:date1904 val="0"/></c:chartSpace>',
            "date1904 off",
        ),
        ("<c:chartSpace {ns}/>", "no chart"),
        ("<c:chartSpace {ns}><c:chart/></c:chartSpace>", "no plotArea"),
        (
            '<c:chartSpace {ns}><c:chart><c:plotArea/></c:chart><c:externalData r:id="rId1"/></c:chartSpace>',
            "externalData",
        ),
    ):
        tree = parse_c(m, text)
        read_all(
            m,
            label,
            tree,
            (
                "catAx_lst",
                "dateAx_lst",
                "valAx_lst",
                "date_1904",
                "xlsx_part_rId",
                "plotArea",
            ),
        )
    tree = parse_c(
        m, "<c:chartSpace {ns}><c:chart><c:plotArea/></c:chart></c:chartSpace>"
    )
    step(m, "get_or_add_title", lambda: tree.get_or_add_title())
    step(m, "after title", lambda: xml(tree))
    step(m, "get_or_add_title again", lambda: tree.get_or_add_title())
    step(m, "_add_externalData", lambda: tree._add_externalData())
    step(m, "after externalData", lambda: xml(tree))
    step(m, "_new_txPr", lambda: tree._new_txPr())
    step(
        m,
        "get_or_add_title without chart",
        lambda: parse_c(m, "<c:chartSpace {ns}/>").get_or_add_title(),
    )


@scenario
def scn_oxml_chart_shared(m, out):
    flag = parse_c(m, "<c:autoTitleDeleted {ns}/>")
    step(m, "bool_explicit default", lambda: flag.val)
    for value in (True, False, 0, "0", "", None, "x", 2.5, [], [1], object):

        def set_value(v=value):
            flag.val = v
            return [xml(flag), flag.val]

        step(m, f"bool_explicit set {value!r}", set_value)
    for text in (
        '<c:autoTitleDeleted {ns} val="foo"/>',
        '<c:autoTitleDeleted {ns} val="true"/>',
    ):
        step(m, "bool_explicit get " + text[-12:], lambda t=text: parse_c(m, t).val)
    layout = parse_c(m, "<c:layout {ns}/>")
    step(m, "layout horz get", lambda: layout.horz_offset)
    for value in (0.25, 0, -0.0, 1, True, 2, "0.5", None):

        def set_layout(v=value):
            layout.horz_offset = v
            return [xml(layout), layout.horz_offset]

        step(m, f"layout horz set {value!r}", set_layout)
    manual = parse_c(m, "<c:manualLayout {ns}/>")
    step(m, "manual horz get", lambda: manual.horz_offset)
    for text, label in (
        ("<c:manualLayout {ns}><c:x val='0.5'/></c:manualLayout>", "no mode"),
        (
            "<c:manualLayout {ns}><c:xMode val='edge'/><c:x val='0.5'/></c:manualLayout>",
            "edge",
        ),
        (
            "<c:manualLayout {ns}><c:xMode/><c:x val='0.3'/></c:manualLayout>",
            "default mode",
        ),
    ):
        step(m, "manual " + label, lambda t=text: parse_c(m, t).horz_offset)
    step(
        m,
        "manual set 0.25",
        lambda: [setattr(manual, "horz_offset", 0.25), xml(manual)][1],
    )
    step(m, "manual set '0.5'", lambda: setattr(manual, "horz_offset", "0.5"))
    step(m, "manual after failure", lambda: xml(manual))
    title = parse_c(m, "<c:title {ns}/>")
    step(m, "title tx_rich none", lambda: title.tx_rich)
    step(m, "title get_or_add_tx_rich", lambda: title.get_or_add_tx_rich())
    step(m, "title tx_rich", lambda: title.tx_rich)
    step(m, "title xml", lambda: xml(title))
    step(m, "new_title", lambda: xml(factory(m, "shared", "CT_Title").new_title()))
    tx = parse_c(m, "<c:tx {ns}/>")
    step(m, "tx _new_rich", lambda: tx._new_rich())


@scenario
def scn_oxml_chart_series(m, out):
    ser = parse_c(
        m,
        "<c:ser {ns}><c:idx val='0'/><c:order val='0'/>"
        "<c:cat><c:strRef><c:strCache><c:ptCount val='3'/></c:strCache></c:strRef></c:cat>"
        "<c:val><c:numRef><c:numCache><c:ptCount val='3'/>"
        "<c:pt idx='0'><c:v>4</c:v></c:pt><c:pt idx='2'><c:v>6</c:v></c:pt></c:numCache></c:numRef></c:val></c:ser>",
    )
    read_all(
        m,
        "ser",
        ser,
        (
            "cat_ptCount_val",
            "xVal_ptCount_val",
            "yVal_ptCount_val",
            "bubbleSize_ptCount_val",
        ),
    )
    step(m, "ptCount_val", lambda: ser.xpath("c:val")[0].ptCount_val)
    for idx in (0, 2, 1, 1.9, True, False, -1, 10**30, "1", None):
        step(m, f"pt_v {idx!r}", lambda i=idx: ser.xpath("c:val")[0].pt_v(i))
    step(m, "pt_v no arg", lambda: ser.xpath("c:val")[0].pt_v())
    step(m, "pt_v keyword", lambda: ser.xpath("c:val")[0].pt_v(idx=0))
    for text in ("3.0", " 3 ", "0x3", "-1", "99999999999999999999999"):
        cnt = parse_c(
            m,
            f"<c:val {{ns}}><c:numRef><c:numCache><c:ptCount val='{text}'/></c:numCache></c:numRef></c:val>",
        )
        step(m, f"val ptCount_val {text!r}", lambda c=cnt: c.ptCount_val)
    for text in ("abc", "", " 1.5 ", "1_0", "nan", "1e400", "١"):
        pt = parse_c(m, f"<c:pt {{ns}} idx='0'><c:v>{text}</c:v></c:pt>")
        step(m, f"value {text!r}", lambda p=pt: p.value)
    step(
        m, "value empty v", lambda: parse_c(m, "<c:pt {ns} idx='0'><c:v/></c:pt>").value
    )
    step(m, "value no v", lambda: parse_c(m, "<c:pt {ns} idx='0'/>").value)
    step(m, "dPt add 2", lambda: xml(ser.get_or_add_dPt_for_point(2)))
    for idx in (2.0, 2.7, True, "2", -1, 10**30, None):
        step(m, f"dPt {idx!r}", lambda i=idx: xml(ser.get_or_add_dPt_for_point(i)))
        step(m, f"dPt after {idx!r}", lambda: [xml(d) for d in ser.xpath("c:dPt")])
    for idx in (5, 2, 9, 2):
        step(
            m, f"get_or_add_dLbl {idx}", lambda i=idx: xml(ser.get_or_add_dLbl(i))[:120]
        )
    step(m, "dLbl order", lambda: [idx_of(d) for d in ser.xpath("c:dLbls/c:dLbl")])
    step(m, "get_or_add_dLbl 3.5", lambda: ser.get_or_add_dLbl(3.5))
    step(m, "get_or_add_dLbl '1'", lambda: ser.get_or_add_dLbl("1"))
    step(m, "get_dLbl", lambda: show(ser.get_dLbl(5)) is not None)
    step(m, "get_dLbl missing", lambda: ser.get_dLbl(77))
    fresh = parse_c(m, "<c:ser {ns}><c:idx val='0'/><c:order val='0'/></c:ser>")
    step(m, "get_dLbl no dLbls", lambda: fresh.get_dLbl(1))
    step(m, "_new_dPt", lambda: xml(fresh._new_dPt()))
    step(m, "_new_dLbls", lambda: xml(fresh._new_dLbls()))
    step(m, "new_dPt", lambda: xml(factory(m, "series", "CT_DPt").new_dPt()))
    step(m, "ax lvls", lambda: len(parse_c(m, "<c:cat {ns}/>").lvls))
    step(m, "ser kids", lambda: kids(ser))


@scenario
def scn_oxml_chart_marker(m, out):
    for text, label in (
        ("<c:marker {ns}><c:symbol val='circle'/><c:size val='7'/></c:marker>", "full"),
        ("<c:marker {ns}/>", "empty"),
        ("<c:marker {ns}><c:size/></c:marker>", "size without val"),
        ("<c:marker {ns}><c:size val=' 7 '/></c:marker>", "size padded"),
        ("<c:marker {ns}><c:symbol val='bogus'/></c:marker>", "unknown symbol"),
        ("<c:marker {ns}><c:symbol/></c:marker>", "symbol without val"),
    ):
        marker = parse_c(m, text)
        read_all(m, label, marker, ("size_val", "symbol_val"))
        step(m, label + " kids", lambda mk=marker: kids(mk))


@scenario
def scn_oxml_chart_axis(m, out):
    ax = parse_c(
        m,
        "<c:valAx {ns}><c:axId val='1'/><c:scaling><c:orientation val='minMax'/><c:max val='5'/></c:scaling><c:delete val='0'/></c:valAx>",
    )
    scaling = ax.xpath("c:scaling")[0]
    step(m, "maximum", lambda: scaling.maximum)
    step(m, "minimum", lambda: scaling.minimum)
    for value in (7, 2.5, None, True, float("nan"), 3, 0, 10**400, "3", [], OBJ):

        def set_max(v=value):
            scaling.maximum = v
            return [xml(scaling), scaling.maximum]

        step(m, f"maximum = {value!r}", set_max)
        step(m, f"scaling after {value!r}", lambda: xml(scaling))
    for value in (1, 1.5, None, "1"):

        def set_min(v=value):
            scaling.minimum = v
            return xml(scaling)

        step(m, f"minimum = {value!r}", set_min)
    step(m, "orientation", lambda: ax.orientation)
    for value in ("maxMin", "minMax", "bogus", None, 3, ["maxMin"]):

        def set_orientation(v=value):
            ax.orientation = v
            return [xml(ax.xpath("c:scaling")[0]), ax.orientation]

        step(m, f"orientation = {value!r}", set_orientation)
    step(m, "orientation no scaling", lambda: parse_c(m, "<c:valAx {ns}/>").orientation)
    step(
        m,
        "orientation set no scaling",
        lambda: setattr(parse_c(m, "<c:valAx {ns}/>"), "orientation", "maxMin"),
    )
    step(m, "defRPr", lambda: xml(ax.defRPr))
    step(m, "after defRPr", lambda: kids(ax))
    step(m, "defRPr again", lambda: xml(ax.defRPr))
    step(m, "_new_title", lambda: xml(ax._new_title()))
    step(m, "_new_txPr", lambda: xml(ax._new_txPr()))
    cat = parse_c(m, "<c:catAx {ns}><c:axId val='1'/><c:delete val='0'/></c:catAx>")
    step(m, "catAx defRPr", lambda: xml(cat.defRPr))
    step(m, "catAx kids", lambda: kids(cat))


@scenario
def scn_oxml_chart_datalabel(m, out):
    dlbls = parse_c(
        m,
        "<c:dLbls {ns}><c:dLbl><c:idx val='4'/></c:dLbl><c:dLbl><c:idx val='1'/></c:dLbl><c:showVal val='1'/></c:dLbls>",
    )
    for idx in (3, True, 9, 3.0, "3", None, -1, 10**30):
        step(
            m,
            f"get_or_add_dLbl_for_point {idx!r}",
            lambda i=idx: xml(dlbls.get_or_add_dLbl_for_point(i))[:90],
        )
        step(
            m,
            f"dLbl order after {idx!r}",
            lambda: [str(d.xpath("string(c:idx/@val)")) for d in dlbls.xpath("c:dLbl")],
        )
    for idx in (4, 3, 8, 3.5, "1", None):
        step(
            m,
            f"get_dLbl_for_point {idx!r}",
            lambda i=idx: show(dlbls.get_dLbl_for_point(i)) is not None,
        )
    step(
        m,
        "_insert_dLbl_in_sequence 2",
        lambda: xml(dlbls._insert_dLbl_in_sequence(2))[:90],
    )
    step(
        m,
        "_insert_dLbl_in_sequence True",
        lambda: xml(dlbls._insert_dLbl_in_sequence(True))[:90],
    )
    step(
        m, "_insert_dLbl_in_sequence None", lambda: dlbls._insert_dLbl_in_sequence(None)
    )
    step(m, "defRPr", lambda: xml(dlbls.defRPr))
    step(m, "kids", lambda: kids(dlbls))
    step(m, "_new_dLbl", lambda: xml(dlbls._new_dLbl())[:80])
    step(m, "_new_txPr", lambda: xml(dlbls._new_txPr()))
    for name in (
        "showCatName",
        "showLegendKey",
        "showPercent",
        "showSerName",
        "showVal",
    ):
        step(m, f"_new_{name}", lambda n=name: xml(getattr(dlbls, f"_new_{n}")()))
    step(m, "new_dLbls", lambda: xml(factory(m, "datalabel", "CT_DLbls").new_dLbls()))
    dlbl = parse_c(m, "<c:dLbl {ns}><c:idx val='3'/></c:dLbl>")
    step(m, "idx_val", lambda: dlbl.idx_val)
    step(m, "get_or_add_rich", lambda: xml(dlbl.get_or_add_rich()))
    step(m, "after rich", lambda: xml(dlbl))
    step(m, "remove_tx_rich", lambda: dlbl.remove_tx_rich())
    step(m, "after remove", lambda: xml(dlbl))
    step(m, "remove_tx_rich again", lambda: dlbl.remove_tx_rich())
    step(m, "get_or_add_tx_rich", lambda: xml(dlbl.get_or_add_tx_rich()))
    step(m, "get_or_add_tx_rich again", lambda: xml(dlbl.get_or_add_tx_rich()))
    step(m, "_new_txPr", lambda: xml(dlbl._new_txPr()))
    step(m, "new_dLbl", lambda: xml(factory(m, "datalabel", "CT_DLbl").new_dLbl()))
    step(m, "idx_val missing", lambda: parse_c(m, "<c:dLbl {ns}/>").idx_val)
    legend = parse_c(m, "<c:legend {ns}><c:legendPos val='r'/></c:legend>")
    step(m, "legend horz", lambda: legend.horz_offset)
    for value in (0.2, 0, "0.5", None):

        def set_legend(v=value):
            legend.horz_offset = v
            return [xml(legend), legend.horz_offset]

        step(m, f"legend horz = {value!r}", set_legend)
    step(m, "legend defRPr", lambda: xml(legend.defRPr))
    step(m, "legend _new_txPr", lambda: xml(legend._new_txPr()))


@scenario
def scn_oxml_chart_generators(m, out):
    def sers_idx(it):
        return [idx_of(s) for s in it]

    def build():
        return parse_c(
            m,
            "<c:plotArea {ns}><c:barChart>"
            "<c:ser><c:idx val='0'/><c:order val='3'/></c:ser>"
            "<c:ser><c:idx val='1'/><c:order val='1'/></c:ser>"
            "<c:ser><c:idx val='2'/><c:order val='2'/></c:ser>"
            "</c:barChart><c:lineChart><c:ser><c:idx val='5'/><c:order val='0'/></c:ser></c:lineChart></c:plotArea>",
        )

    def tags(it):
        return [x.tag.split("}")[1] for x in it]

    def order(pa, i, v):
        pa.xCharts[0].xpath("c:ser")[i].find(
            "{http://schemas.openxmlformats.org/drawingml/2006/chart}order"
        ).set("val", v)

    step(
        m,
        "types",
        lambda: [
            type(build().iter_sers()).__name__,
            type(build().iter_xCharts()).__name__,
            type(build().xCharts[0].iter_sers()).__name__,
        ],
    )

    pa = build()
    x = pa.xCharts[0]
    g = x.iter_sers()
    first = idx_of(next(g))
    x.remove(x.xpath("c:ser")[2])
    step(m, "xChart remove after first", lambda: [first, sers_idx(g)])
    pa = build()
    g = pa.xCharts[0].iter_sers()
    first = idx_of(next(g))
    order(pa, 0, "9")
    step(m, "xChart order change after first", lambda: [first, sers_idx(g)])
    pa = build()
    g = pa.xCharts[0].iter_sers()
    order(pa, 0, "9")
    step(m, "xChart order change before first", lambda: sers_idx(g))

    pa = build()
    g = pa.iter_sers()
    first = idx_of(next(g))
    later = pa.xCharts[1]
    later.remove(later.xpath("c:ser")[0])
    step(m, "plotArea remove ser of later xChart", lambda: [first, sers_idx(g)])
    pa = build()
    g = pa.iter_sers()
    first = idx_of(next(g))
    pa.remove(pa.xCharts[1])
    step(m, "plotArea remove later xChart", lambda: [first, sers_idx(g)])
    pa = build()
    g = pa.iter_sers()
    first = idx_of(next(g))
    order(pa, 1, "7")
    step(m, "plotArea order change in current xChart", lambda: [first, sers_idx(g)])
    pa = build()
    g = pa.iter_sers()
    order(pa, 1, "7")
    step(m, "plotArea order change before first next", lambda: sers_idx(g))
    pa = build()
    g = pa.iter_sers()
    first = idx_of(next(g))
    pa.append(
        parse_c(
            m,
            "<c:barChart {ns}><c:ser><c:idx val='8'/><c:order val='0'/></c:ser></c:barChart>",
        )
    )
    step(m, "plotArea append xChart after first", lambda: [first, sers_idx(g)])

    pa = build()
    g = pa.iter_xCharts()
    a = tags([next(g)])
    pa.remove(pa.xCharts[1])
    step(m, "iter_xCharts remove next", lambda: [a, tags(g)])
    pa = build()
    g = pa.iter_xCharts()
    cur = next(g)
    cur.addnext(parse_c(m, "<c:areaChart {ns}/>"))
    step(m, "iter_xCharts addnext after yield", lambda: [tags([cur]), tags(g)])
    pa = build()
    g = pa.iter_xCharts()
    cur = next(g)
    pa.remove(cur)
    step(m, "iter_xCharts remove current", lambda: tags(g))

    makers = (
        ("plotArea.iter_sers", lambda pa: pa.iter_sers()),
        ("xChart.iter_sers", lambda pa: pa.xCharts[0].iter_sers()),
        ("iter_xCharts", lambda pa: pa.iter_xCharts()),
    )
    for name, make in makers:
        g = make(build())
        step(m, name + " send before start", lambda: g.send(1))
        g = make(build())
        step(m, name + " send None", lambda: g.send(None) is not None)
        step(m, name + " send 5 after start", lambda: g.send(5) is not None)
        g = make(build())
        next(g)
        step(m, name + " throw", lambda: g.throw(ValueError("boom")))
        step(m, name + " next after throw", lambda: next(g))
        g = make(build())
        next(g)
        step(m, name + " close", lambda: g.close())
        step(m, name + " next after close", lambda: next(g))
        g = make(build())
        step(m, name + " throw before start", lambda: g.throw(KeyError("k")))
        g = make(build())
        step(m, name + " names", lambda: [g.__name__, g.__qualname__])
        g = make(build())
        list(g)
        step(m, name + " exhausted", lambda: next(g))
        g = make(build())
        step(m, name + " iter is self", lambda: iter(g) is g)
        step(m, name + " next(g, default)", lambda: next(g, "d") is not None)


@scenario
def scn_oxml_chart_generated_members(m, out):
    """The members xmlchemy generates for the chart classes, reached directly (review I1)."""
    space = parse_c(
        m, "<c:chartSpace {ns}><c:chart><c:plotArea/></c:chart></c:chartSpace>"
    )
    step(m, "space.chart", lambda: space.chart)
    step(m, "chart.plotArea", lambda: space.chart.plotArea)
    step(m, "chart.legend none", lambda: space.chart.legend)
    step(m, "chart.autoTitleDeleted none", lambda: space.chart.autoTitleDeleted)
    step(m, "get_or_add_legend", lambda: space.chart.get_or_add_legend())
    step(m, "legend again", lambda: space.chart.get_or_add_legend())
    step(m, "_add_autoTitleDeleted", lambda: space.chart._add_autoTitleDeleted())
    step(m, "_add_autoTitleDeleted twice", lambda: space.chart._add_autoTitleDeleted())
    step(m, "_remove_legend", lambda: space.chart._remove_legend())
    step(m, "chart xml", lambda: xml(space))
    step(m, "_remove_legend args", lambda: space.chart._remove_legend(1))
    step(m, "get_or_add_legend args", lambda: space.chart.get_or_add_legend(1))
    step(m, "_new_legend kw", lambda: space.chart._new_legend(a=1))
    step(m, "_insert_legend none", lambda: space.chart._insert_legend())
    step(m, "_insert_legend 2 args", lambda: space.chart._insert_legend(1, 2))
    step(m, "chart read-only", lambda: setattr(space, "chart", None))
    ser = parse_c(m, '<c:ser {ns}><c:idx val="1"/><c:order val="2"/></c:ser>')
    step(m, "ser.idx", lambda: ser.idx)
    step(m, "ser.idx.val", lambda: ser.idx.val)
    step(m, "ser.order.val", lambda: ser.order.val)
    step(m, "ser.idx.val = 5", lambda: [setattr(ser.idx, "val", 5), xml(ser)][1])
    step(m, "ser.idx.val = -1", lambda: setattr(ser.idx, "val", -1))
    step(m, "ser.idx.val = 'x'", lambda: setattr(ser.idx, "val", "x"))
    step(m, "ser.val none", lambda: ser.val)
    step(m, "ser.val _add_ kw", lambda: ser._add_tx(foo=1))
    step(m, "ser._add_dPt()", lambda: xml(ser._add_dPt()))
    step(m, "ser.dPt_lst", lambda: ser.dPt_lst)
    step(m, "ser xml", lambda: xml(ser))
    ax = parse_c(m, "<c:valAx {ns}><c:axId val='1'/></c:valAx>")
    step(m, "ax.scaling none", lambda: ax.scaling)
    step(m, "ax.get_or_add_scaling", lambda: ax.get_or_add_scaling())
    step(m, "scaling.orientation", lambda: ax.scaling.get_or_add_orientation().val)
    step(m, "ax.axId.val", lambda: ax.axId.val)
    step(m, "ax xml", lambda: xml(ax))
    marker = parse_c(m, "<c:marker {ns}/>")
    step(m, "marker.size none", lambda: marker.size)
    step(m, "marker._add_size val", lambda: marker._add_size(val=7))
    step(m, "marker.size.val", lambda: marker.size.val)
    step(m, "marker xml", lambda: xml(marker))


@scenario
def scn_oxml_chart_round1_calls(m, out):
    """Index formatting, comparison hooks and iterator overrides (review I2-I6)."""

    class IntHook:
        def __int__(self):
            raise RuntimeError("int hook")

        def __index__(self):
            raise RuntimeError("index hook")

    class EqualZero:
        def __eq__(self, other):
            return other == 0.0

        __hash__ = None

    class BadEq:
        def __eq__(self, other):
            raise RuntimeError("eq hook")

        __hash__ = None

    class Tagless:
        @property
        def tag(self):
            raise RuntimeError("tag hook")

    val = parse_c(
        m,
        "<c:val {ns}><c:numRef><c:numCache><c:ptCount val='3'/></c:numCache></c:numRef></c:val>",
    )
    for idx in ((1,), (), (1, 2), IntHook(), 2.7, "1"):
        step(m, f"pt_v {type(idx).__name__} {idx!r}"[:40], lambda i=idx: val.pt_v(i))
    ser = parse_c(m, "<c:ser {ns}><c:idx val='0'/><c:order val='0'/></c:ser>")
    for idx in ((1,), IntHook(), 2.7):
        step(
            m,
            f"dPt {type(idx).__name__}",
            lambda i=idx: ser.get_or_add_dPt_for_point(i),
        )
        step(m, "ser after", lambda: xml(ser))
    dlbls = parse_c(m, "<c:dLbls {ns}><c:dLbl><c:idx val='4'/></c:dLbl></c:dLbls>")
    for idx in ((1,), IntHook(), 2):
        step(
            m,
            f"for_point {type(idx).__name__}",
            lambda i=idx: dlbls.get_or_add_dLbl_for_point(i),
        )
        step(m, "dlbls after", lambda: xml(dlbls))
    layout = parse_c(m, "<c:layout {ns}><c:manualLayout/></c:layout>")
    step(m, "layout = EqualZero", lambda: setattr(layout, "horz_offset", EqualZero()))
    step(m, "layout xml", lambda: xml(layout))
    layout = parse_c(m, "<c:layout {ns}><c:manualLayout/></c:layout>")
    step(m, "layout = BadEq", lambda: setattr(layout, "horz_offset", BadEq()))
    step(m, "layout xml 2", lambda: xml(layout))
    ax = parse_c(
        m,
        "<c:valAx {ns}><c:scaling><c:orientation val='maxMin'/></c:scaling></c:valAx>",
    )
    step(m, "orientation = BadEq", lambda: setattr(ax, "orientation", BadEq()))
    step(m, "ax xml", lambda: xml(ax))
    pa = parse_c(m, "<c:plotArea {ns}><c:barChart/></c:plotArea>")
    bar = pa[0]
    pa.iterchildren = lambda: [bar]
    g = pa.iter_xCharts()
    step(m, "list iterchildren", lambda: next(g))
    step(m, "list then end", lambda: next(g))
    pa.iterchildren = lambda: iter([Tagless()])
    g = pa.iter_xCharts()
    step(m, "tagless", lambda: next(g))
    step(m, "tagless next", lambda: next(g))
    g = pa.iter_sers()
    step(m, "iter_sers tagless", lambda: next(g))
    step(m, "iter_sers tagless next", lambda: next(g))
