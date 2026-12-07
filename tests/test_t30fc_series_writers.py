"""Series writer parity against python-pptx 1.0.2 for chart creation and data replacement."""

import datetime
import importlib
import io
import zipfile

import pptx
import pytest
import rusty_pptx
from lxml import etree

LIBS = (pptx, rusty_pptx)
CLASSES = (
    "_BaseSeriesXmlWriter",
    "_CategorySeriesXmlWriter",
    "_XySeriesXmlWriter",
    "_BubbleSeriesXmlWriter",
)


def mod(lib, name):
    return importlib.import_module(f"{lib.__name__}.{name}")


def category_series(lib, kind):
    data = mod(lib, "chart.data").CategoryChartData()
    if kind == "text":
        data.categories = ["a", "b<"]
    elif kind == "numeric":
        data.categories = [1.5, 2.5]
    elif kind == "dates":
        data.categories = [datetime.date(2020, 1, 1), datetime.date(2021, 2, 3)]
    else:
        group = data.add_category("Group")
        group.add_sub_category("x")
        group.add_sub_category("y")
    data.add_series("S & <1>", (1, None))
    return data._series[0]


def xy_series(lib, bubble):
    cls = (
        mod(lib, "chart.data").BubbleChartData
        if bubble
        else mod(lib, "chart.data").XyChartData
    )
    data = cls()
    series = data.add_series("pts")
    for point in ((1, 2, 3), (4, 5, 6)):
        series.add_data_point(*point) if bubble else series.add_data_point(*point[:2])
    return data._series[0]


def text_members(lib, writer):
    cls_name = type(writer).__name__
    names = {
        "_BaseSeriesXmlWriter": ("tx_xml", "name", "_tx_tmpl"),
        "_CategorySeriesXmlWriter": (
            "tx_xml",
            "name",
            "_tx_tmpl",
            "cat_xml",
            "val_xml",
            "_cat_pt_xml",
            "_val_pt_xml",
            "_cat_tmpl",
            "_multiLvl_cat_tmpl",
            "_numRef_cat_tmpl",
            "_val_tmpl",
        ),
        "_XySeriesXmlWriter": (
            "tx_xml",
            "name",
            "xVal_xml",
            "yVal_xml",
            "_xVal_tmpl",
            "_yVal_tmpl",
        ),
        "_BubbleSeriesXmlWriter": (
            "tx_xml",
            "name",
            "xVal_xml",
            "yVal_xml",
            "bubbleSize_xml",
            "_bubbleSize_tmpl",
        ),
    }[cls_name]
    out = {}
    for name in names:
        try:
            out[name] = getattr(writer, name)
        except Exception as exc:  # noqa: BLE001
            out[name] = (type(exc).__name__, str(exc))
    return out


def serialize(element):
    lxml = importlib.import_module("lxml.etree")
    return (
        lxml.tostring(element).decode() if not hasattr(element, "xml") else element.xml
    )


def test_the_classes_and_their_members_are_upstreams():
    for name in CLASSES:
        theirs = getattr(mod(pptx, "chart.xmlwriter"), name)
        ours = getattr(mod(rusty_pptx, "chart.xmlwriter"), name)
        assert [c.__name__ for c in ours.__mro__] == [
            c.__name__ for c in theirs.__mro__
        ]
        compiled = {"__firstlineno__", "__static_attributes__"}
        assert sorted(set(vars(ours)) - compiled) == sorted(
            set(vars(theirs)) - compiled
        )


@pytest.mark.parametrize("kind", ["text", "numeric", "dates", "multi"])
def test_category_writer_text_members(kind):
    outs = []
    for lib in LIBS:
        series = category_series(lib, kind)
        writer = mod(lib, "chart.xmlwriter")._CategorySeriesXmlWriter(series, True)
        outs.append(text_members(lib, writer))
        for name in ("tx", "cat", "val"):
            outs[-1][name + "_el"] = serialize(getattr(writer, name))
        outs[-1]["numRef"] = writer.numRef_xml("Sheet1!$A$1", "General", (1, None, 2))
        outs[-1]["pt"] = writer.pt_xml((1, None, "x"))
    assert outs[0] == outs[1]


@pytest.mark.parametrize("bubble", [False, True])
def test_xy_and_bubble_writer_text_members(bubble):
    outs = []
    for lib in LIBS:
        series = xy_series(lib, bubble)
        xml = mod(lib, "chart.xmlwriter")
        writer = (xml._BubbleSeriesXmlWriter if bubble else xml._XySeriesXmlWriter)(
            series
        )
        outs.append(text_members(lib, writer))
        names = ("tx", "xVal", "yVal") + (("bubbleSize",) if bubble else ())
        for name in names:
            outs[-1][name + "_el"] = serialize(getattr(writer, name))
    assert outs[0] == outs[1]


def test_construction_and_state():
    seen = []
    for lib in LIBS:
        xml = mod(lib, "chart.xmlwriter")
        series = category_series(lib, "text")
        writer = xml._CategorySeriesXmlWriter(series)
        seen.append((sorted(vars(writer)), writer._date_1904))
        for args in ((), (1, 2, 3)):
            try:
                xml._CategorySeriesXmlWriter(*args)
            except TypeError as exc:
                seen.append(
                    str(exc)
                    .replace("_CategorySeriesXmlWriter.", "")
                    .replace("__init__", "I")
                )
    half = len(seen) // 2
    assert seen[:half] == seen[half:]


def test_a_mixin_after_the_writer_in_the_mro_runs_its_initializer():
    class Tail:
        def __init__(self):
            self.called = True

    outs = []
    for lib in LIBS:
        base = mod(lib, "chart.xmlwriter")._BaseSeriesXmlWriter

        class Child(base, Tail):
            pass

        outs.append(Child(None).called)
    assert outs == [True, True]


@pytest.mark.parametrize("lib", LIBS)
def test_a_subclass_replacing_a_fragment_property_is_what_the_rewriter_inserts(
    lib, monkeypatch
):
    xml = mod(lib, "chart.xmlwriter")
    parse = mod(lib, "oxml").parse_xml

    class Marked(xml._CategorySeriesXmlWriter):
        @property
        def tx(self):
            return parse(
                '<c:tx xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">'
                "<c:v>marked</c:v></c:tx>"
            )

    monkeypatch.setattr(xml, "_CategorySeriesXmlWriter", Marked)
    chart = _chart(lib)
    data = mod(lib, "chart.data").CategoryChartData()
    data.categories = ["a"]
    data.add_series("S", (1,))
    chart.replace_data(data)
    text = chart._chartSpace.xml
    assert "<c:v>marked</c:v>" in text


def _chart(lib):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    data = mod(lib, "chart.data").CategoryChartData()
    data.categories = ["a"]
    data.add_series("B", (1,))
    kind = mod(lib, "enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED
    return slide.shapes.add_chart(kind, 0, 0, 9, 9, data).chart


def _chart_of(lib, kind):
    data_mod = mod(lib, "chart.data")
    chart_type = getattr(mod(lib, "enum.chart").XL_CHART_TYPE, kind)

    def fresh():
        if kind == "COLUMN_CLUSTERED":
            data = data_mod.CategoryChartData()
            data.categories = ["a"]
            data.add_series("S", (1,))
        elif kind == "XY_SCATTER":
            data = data_mod.XyChartData()
            data.add_series("S").add_data_point(1, 2)
        else:
            data = data_mod.BubbleChartData()
            data.add_series("S").add_data_point(1, 2, 3)
        return data

    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    return slide.shapes.add_chart(chart_type, 0, 0, 9, 9, fresh()).chart, fresh


@pytest.mark.parametrize(
    ("kind", "writer", "arguments"),
    [
        ("COLUMN_CLUSTERED", "_CategorySeriesXmlWriter", 2),
        ("XY_SCATTER", "_XySeriesXmlWriter", 1),
        ("BUBBLE", "_BubbleSeriesXmlWriter", 1),
    ],
)
def test_the_writer_is_given_the_arguments_each_rewriter_gives_it(
    kind, writer, arguments, monkeypatch
):
    calls = {}
    for lib in LIBS:
        chart, fresh = _chart_of(lib, kind)
        xml = mod(lib, "chart.xmlwriter")
        real = getattr(xml, writer)
        seen = calls.setdefault(lib.__name__, [])

        def spy(*args, _real=real, _seen=seen):
            _seen.append(len(args))
            return _real(*args)

        monkeypatch.setattr(xml, writer, spy)
        chart.replace_data(fresh())
        monkeypatch.undo()
    assert calls["pptx"] == calls["rusty_pptx"] == [arguments]


POINT = '<c:pt idx="0"><c:v>735</c:v></c:pt>'
NUM_REF = (
    "<c:numRef><c:f>Sheet1!$A$2</c:f><c:numCache><c:formatCode>General</c:formatCode>"
    f'<c:ptCount val="1"/>{POINT}</c:numCache></c:numRef>'
)


@pytest.mark.parametrize(
    ("kind", "fragment", "helper", "replacement", "marker"),
    [
        ("text", "tx", "_tx_tmpl", "marked", "marked"),
        ("text", "tx", "name", "marked", "marked"),
        ("text", "cat", "_cat_tmpl", "Sheet1!$C$2", "$C$2"),
        ("text", "cat", "_cat_pt_xml", POINT, "735"),
        ("numeric", "cat", "_numRef_cat_tmpl", "Sheet1!$C$2", "$C$2"),
        ("dates", "cat", "_cat_num_pt_xml", POINT, "735"),
        ("multi", "cat", "_multiLvl_cat_tmpl", "Sheet1!$C$2", "$C$2"),
        ("multi", "cat", "_lvl_xml", f"<c:lvl>{POINT}</c:lvl>", "735"),
        ("text", "val", "_val_tmpl", "Sheet1!$C$2", "$C$2"),
        ("text", "val", "_val_pt_xml", POINT, "735"),
        ("xy", "xVal", "_xVal_tmpl", NUM_REF, "735"),
        ("xy", "yVal", "_yVal_tmpl", NUM_REF, "735"),
        ("xy", "xVal", "numRef_xml", NUM_REF, "735"),
        ("xy", "yVal", "pt_xml", f'<c:ptCount val="1"/>{POINT}', "735"),
        ("bubble", "bubbleSize", "_bubbleSize_tmpl", NUM_REF, "735"),
        ("bubble", "bubbleSize", "numRef_xml", NUM_REF, "735"),
    ],
)
def test_fragment_properties_read_overridden_members(
    kind, fragment, helper, replacement, marker
):
    results = []
    for lib in LIBS:
        xml = mod(lib, "chart.xmlwriter")
        if kind in {"xy", "bubble"}:
            bubble = kind == "bubble"
            base = xml._BubbleSeriesXmlWriter if bubble else xml._XySeriesXmlWriter
            series = xy_series(lib, bubble)
        else:
            base = xml._CategorySeriesXmlWriter
            series = category_series(lib, kind)

        writer = base(series)
        if helper in {"_lvl_xml", "numRef_xml", "pt_xml"}:
            # A method on the instance shadows the bound class method.
            setattr(writer, helper, lambda *args: replacement)
        else:
            custom = replacement
            if helper.endswith("_tmpl"):
                slot = {
                    "tx": "{series_name}",
                    "cat": "{wksht_ref}",
                    "val": "{values_ref}",
                }.get(fragment, "{numRef_xml}")
                custom = getattr(writer, helper).replace(slot, replacement)
            subclass = type(
                "Customized", (base,), {helper: property(lambda self, xml=custom: xml)}
            )
            writer = subclass(series)

        text = getattr(writer, fragment + "_xml")
        element = serialize(getattr(writer, fragment))
        assert marker in text and marker in element, f"{lib.__name__}: {helper}"
        results.append((text, element))
    assert results[0] == results[1]


CHART_WRITERS = [
    ("AREA", "_CategorySeriesXmlWriter", "val_xml"),
    ("COLUMN_CLUSTERED", "_CategorySeriesXmlWriter", "val_xml"),
    ("DOUGHNUT", "_CategorySeriesXmlWriter", "val_xml"),
    ("LINE", "_CategorySeriesXmlWriter", "val_xml"),
    ("PIE", "_CategorySeriesXmlWriter", "val_xml"),
    ("RADAR", "_CategorySeriesXmlWriter", "val_xml"),
    ("XY_SCATTER", "_XySeriesXmlWriter", "yVal_xml"),
    ("BUBBLE", "_BubbleSeriesXmlWriter", "bubbleSize_xml"),
]


def chart_inputs(lib, kind):
    data_module = mod(lib, "chart.data")
    chart_type = getattr(mod(lib, "enum.chart").XL_CHART_TYPE, kind)
    if kind == "XY_SCATTER":
        data = data_module.XyChartData()
        data.add_series("Series").add_data_point(1, 2)
    elif kind == "BUBBLE":
        data = data_module.BubbleChartData()
        data.add_series("Series").add_data_point(1, 2, 3)
    else:
        data = data_module.CategoryChartData()
        data.categories = ["Category"]
        data.add_series("Series", (2,))
    return chart_type, data


def package_parts(prs):
    stream = io.BytesIO()
    prs.save(stream)
    with zipfile.ZipFile(stream) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def render_chart(lib, kind, route):
    chart_type, data = chart_inputs(lib, kind)
    if route == "xml":
        return mod(lib, "chart.xmlwriter").ChartXmlWriter(chart_type, data).xml
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_chart(chart_type, 0, 0, 914400, 914400, data)
    return package_parts(prs)["ppt/charts/chart1.xml"]


@pytest.mark.parametrize(("kind", "writer_name", "fragment"), CHART_WRITERS)
@pytest.mark.parametrize("route", ["xml", "add_chart"])
def test_chart_creation_reads_custom_series_xml(
    kind, writer_name, fragment, route, monkeypatch
):
    defaults, customized = [], []
    for lib in LIBS:
        writers = mod(lib, "chart.xmlwriter")
        original = getattr(writers, writer_name)
        defaults.append(render_chart(lib, kind, route))
        calls = []

        class Custom(original):
            def __init__(self, *args, log=calls):
                log.append(len(args))
                super().__init__(*args)

        def custom_xml(self):
            # Use the normal fragment with a distinct cached value.
            xml = getattr(super(Custom, self), fragment)
            value = 3 if kind == "BUBBLE" else 2
            return xml.replace(f"<c:v>{value}</c:v>", "<c:v>735</c:v>")

        setattr(Custom, fragment, property(custom_xml))
        with monkeypatch.context() as patch:
            patch.setattr(writers, writer_name, Custom)
            result = render_chart(lib, kind, route)
        assert calls == [1], lib.__name__
        tree = etree.fromstring(result.encode() if isinstance(result, str) else result)
        ns = {"c": tree.nsmap["c"]}
        assert (
            tree.xpath(f"string(.//c:ser/c:{fragment[:-4]}//c:pt/c:v)", namespaces=ns)
            == "735"
        )
        customized.append(result)
    assert defaults[0] == defaults[1]
    assert customized[0] == customized[1]


@pytest.mark.parametrize(
    ("kind", "writer_name", "_fragment"), [CHART_WRITERS[i] for i in (1, 6, 7)]
)
@pytest.mark.parametrize("route", ["xml", "add_chart"])
@pytest.mark.parametrize("lib", LIBS)
def test_chart_creation_propagates_series_constructor_error(
    lib, kind, writer_name, _fragment, route, monkeypatch
):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    before = package_parts(prs)
    error = RuntimeError("deliberate series writer error")

    def reject(series):
        raise error

    monkeypatch.setattr(mod(lib, "chart.xmlwriter"), writer_name, reject)
    chart_type, data = chart_inputs(lib, kind)
    with pytest.raises(RuntimeError, match="deliberate series writer error") as raised:
        if route == "xml":
            mod(lib, "chart.xmlwriter").ChartXmlWriter(chart_type, data).xml  # noqa: B018
        else:
            slide.shapes.add_chart(chart_type, 0, 0, 914400, 914400, data)
    assert raised.value is error
    assert len(slide.shapes) == 0
    assert package_parts(prs) == before


@pytest.mark.parametrize("lib", LIBS)
def test_chart_writer_resolves_the_class_per_series_and_formats_after_property_reads(
    lib, monkeypatch
):
    kind, data = chart_inputs(lib, "COLUMN_CLUSTERED")
    data.add_series("Second", (5,))
    writers = mod(lib, "chart.xmlwriter")
    name = "_CategorySeriesXmlWriter"
    original = getattr(writers, name)
    calls = []

    class Fragment:
        def __init__(self, text):
            self.text = text

        def __format__(self, spec):
            calls.append("format tx")
            return self.text

    class Custom(original):
        @property
        def tx_xml(self):
            calls.append("read tx")
            return Fragment(super().tx_xml)

        @property
        def cat_xml(self):
            calls.append("read cat")
            return super().cat_xml

        @property
        def val_xml(self):
            calls.append("read val")
            return super().val_xml

    def second(series):
        calls.append("construct second")
        return Custom(series)

    def first(series):
        calls.append("construct first")
        monkeypatch.setattr(writers, name, second)
        return Custom(series)

    default_xml = writers.ChartXmlWriter(kind, data).xml
    monkeypatch.setattr(writers, name, first)
    assert writers.ChartXmlWriter(kind, data).xml == default_xml
    assert calls == [
        "construct first",
        "read tx",
        "read cat",
        "read val",
        "format tx",
        "construct second",
        "read tx",
        "read cat",
        "read val",
        "format tx",
    ]
