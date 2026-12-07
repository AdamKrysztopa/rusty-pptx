"""DIV-145: a lone surrogate in a rewritten series fragment is a `UnicodeEncodeError`.
The rewriters construct the series writer class the module holds, and look `parse_xml` up for
`c:cat` before the reads of its template."""

import importlib

import pytest

LIBS = ("pptx", "rusty_pptx")
WRITERS = (
    "_BaseSeriesXmlWriter",
    "_CategorySeriesXmlWriter",
    "_XySeriesXmlWriter",
    "_BubbleSeriesXmlWriter",
)


def module(lib, name):
    return importlib.import_module(f"{lib}.{name}")


def data(lib, prefix="s", categories=("a",), count=2):
    out = module(lib, "chart.data").CategoryChartData()
    out.categories = list(categories)
    for i in range(count):
        out.add_series(f"{prefix}{i}", (1,))
    return out


def chart(lib):
    prs = importlib.import_module(lib).Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    kind = module(lib, "enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED
    return slide.shapes.add_chart(kind, 0, 0, 9, 9, data(lib, "B")).chart


class Series:
    """A series data object with some attributes answered here, and a hook before one read."""

    def __init__(self, target, hook=None, **values):
        self._target, self._hook = target, hook
        self.__dict__.update(values)

    def __getattr__(self, name):
        if self._hook and name == self._hook[0]:
            self._hook[1]()
        return getattr(self._target, name)

    def __len__(self):
        return len(self._target)


class Data:
    xlsx_blob = b""

    def __init__(self, series):
        self.series = series

    def __len__(self):
        return len(self.series)

    def __iter__(self):
        return iter(self.series)


BUILDS = {
    "name": lambda lib: data(lib, "\ud800"),
    "values_ref": lambda lib: Data([Series(s, values_ref="\ud800") for s in data(lib)]),
    "category label": lambda lib: data(lib, categories=("\ud800",), count=1),
    "control character first": lambda lib: data(lib, "\x01\ud800"),
}


@pytest.mark.parametrize("name", BUILDS)
def test_div_145_a_lone_surrogate_in_series_text_is_a_unicode_error(name):
    facts = {}
    for lib in LIBS:
        subject = chart(lib)
        workbook = subject.part.chart_workbook.xlsx_part
        before = workbook.blob
        with pytest.raises(Exception) as raised:
            subject.replace_data(BUILDS[name](lib))
        series = subject._chartSpace.xpath("c:chart/c:plotArea/*/c:ser")
        facts[lib] = (
            type(raised.value).__name__,
            str(raised.value),
            [[child.tag.split("}")[1] for child in ser] for ser in series],
            workbook.blob == before,
        )
    upstream, ours = facts["pptx"], facts["rusty_pptx"]
    assert upstream[:2] == (
        "XMLSyntaxError",
        "Invalid bytes in character encoding, line 1, column 1 (<string>, line 1)",
    )
    assert ours[0] == "UnicodeEncodeError"
    assert ours[1].startswith(
        "'utf-8' codec can't encode character '\\ud800' in position "
    )
    assert ours[1].endswith(": surrogates not allowed")
    assert upstream[2:] == ours[2:]
    assert ours[3]


def test_the_series_writer_classes_are_there_to_replace(monkeypatch):
    def boom(*args):
        raise RuntimeError("replacement ran")

    for lib in LIBS:
        writers = module(lib, "chart.xmlwriter")
        assert [hasattr(writers, name) for name in WRITERS] == [True] * 4
    for lib in LIBS:
        writers = module(lib, "chart.xmlwriter")
        subject = chart(lib)
        monkeypatch.setattr(writers, "_CategorySeriesXmlWriter", boom)
        with pytest.raises(RuntimeError, match="replacement ran"):
            subject.replace_data(data(lib))
        monkeypatch.undo()


@pytest.mark.parametrize("lib", LIBS)
def test_parse_xml_for_the_categories_is_looked_up_before_their_reads(lib, monkeypatch):
    writers = module(lib, "chart.xmlwriter")
    original = writers.parse_xml
    parsed = []

    def late(text):
        parsed.append(text.split()[0])
        return original(text)

    def swap():
        monkeypatch.setattr(writers, "parse_xml", late)

    series = [Series(s, ("categories_ref", swap)) for s in data(lib, count=1)]
    chart(lib).replace_data(Data(series))
    assert parsed == ["<c:val"]
