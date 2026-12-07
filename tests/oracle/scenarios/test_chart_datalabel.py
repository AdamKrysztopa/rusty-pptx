"""`pptx.chart.datalabel`: `DataLabels` of a series or plot, and one point's `DataLabel`.

Probes of python-pptx 1.0.2 (CPython 3.13, 2026-11-22 and 2026-11-26) behind the scenarios:
  the five `DataLabels.show_*` getters create their child with `val="0"`; `DataLabel` getters
  create nothing. A point index is used as `'..[@val="%d"]]' % idx`, formed only once there is a
  `c:dLbls`, and is validated only where it is written into a new `c:idx`: `True` writes
  `val="True"`, `-1` fails after `c:dLbls` exists, `Decimal(2)` finds label 2.
"""

# Closures are called inside their own iteration.
# ruff: noqa: B018, B023

from decimal import Decimal
from fractions import Fraction

from tests.oracle.chart_kit import (
    chart,
    embedded_workbooks,
    parse_c,
    reopen,
    xml,
)
from tests.oracle.harness import scenario

SHOWS = (
    "show_value",
    "show_percentage",
    "show_category_name",
    "show_legend_key",
    "show_series_name",
)


def d_lbls(m, inner=""):
    return parse_c(m, f"<c:dLbls {{ns}}>{inner}</c:dLbls>")


def ser(m, inner=""):
    return parse_c(
        m,
        f'<c:barChart {{ns}}><c:ser><c:idx val="0"/><c:order val="0"/>{inner}'
        "<c:val/></c:ser></c:barChart>",
    )[0]


def label(idx, inner=""):
    return f'<c:dLbl><c:idx val="{idx}"/>{inner}</c:dLbl>'


def placed(idx, position):
    return label(idx, f'<c:dLblPos val="{position}"/>')


def tag(el):
    return str(el.tag).split("}")[-1]


def tag_or_none(el):
    return None if el is None else tag(el)


def indices(ser):
    return [str(v) for v in ser.xpath("c:dLbls/c:dLbl/c:idx/@val")]


class Spy:
    """A stand-in element: every attribute read, call and write is logged."""

    def __init__(self, log, name="spy", answers=None):
        self.__dict__.update(_log=log, _name=name, _answers=answers or {})

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        self._log.append(f"get {self._name}.{name}")
        if name in self._answers:
            return self._answers[name]
        return Spy(self._log, f"{self._name}.{name}", self._answers)

    def __setattr__(self, name, value):
        self._log.append(f"set {self._name}.{name} = {value!r}")

    def __call__(self, *args):
        self._log.append(f"call {self._name}({len(args)} args)")
        key = f"{self._name.rsplit('.', 1)[-1]}()"
        if key in self._answers:
            return self._answers[key]
        return Spy(self._log, f"{self._name}()", self._answers)


class Truth:
    """`bool()` of it is logged and answers `answer`, or raises."""

    def __init__(self, log, answer, el=None):
        self.log, self.answer, self.el = log, answer, el

    def __bool__(self):
        self.log.append(None if self.el is None else xml(self.el))
        if self.answer is None:
            raise RuntimeError("no truth")
        return self.answer


@scenario
def scn_legend_labels(m, out):
    mod = m.imp("chart.datalabel")
    pos = m.imp("enum.chart").XL_DATA_LABEL_POSITION
    DataLabels = mod.DataLabels

    el = d_lbls(m)
    labels = DataLabels(el)
    m.record(
        "type", [type(labels).__name__, labels._element is el, sorted(vars(labels))]
    )
    m.relate("two proxies", labels, DataLabels(el))
    m.relate("same proxy", labels, labels)
    m.record("keyword", DataLabels(dLbls=el)._element is el)
    m.record("any element", DataLabels(1)._element)
    m.attempt("no args", lambda: DataLabels())
    m.attempt("two args", lambda: DataLabels(el, el))
    m.attempt("wrong keyword", lambda: DataLabels(element=el))

    m.record("defaults", [labels.number_format, labels.number_format_is_linked])
    m.record("no position", [labels.position, xml(el)])

    # the five getters create, in the schema's order whatever the read order is
    for order_label, order in (("forward", SHOWS), ("backward", SHOWS[::-1])):
        el = d_lbls(
            m, '<c:numFmt formatCode="0" sourceLinked="1"/><c:dLblPos val="t"/>'
        )
        labels = DataLabels(el)
        for name in order:
            m.record(f"{order_label} {name}", [getattr(labels, name), xml(el)])

    for name in SHOWS:
        for i, value in enumerate((True, False, 1, 0, "x", "", None, [], [0], 0.0)):
            el = d_lbls(m, '<c:showPercent val="1"/><c:extLst/>')
            labels = DataLabels(el)
            m.attempt(f"{name}[{i}] =", setattr, labels, name, value)
            m.record(f"{name}[{i}]", [xml(el), getattr(labels, name)])
        el = d_lbls(m)
        labels = DataLabels(el)
        log = []
        setattr(labels, name, Truth(log, True, el))
        m.record(f"{name} truth first", [log, xml(el)])
        el = d_lbls(m)
        m.attempt(
            f"{name} truth raises", setattr, DataLabels(el), name, Truth(log, None)
        )
        m.record(f"{name} after raise", xml(el))
        m.attempt(f"{name} delete", delattr, DataLabels(el), name)
        for text in (
            "",
            ' val="0"',
            ' val="1"',
            ' val="true"',
            ' val="false"',
            ' val="q"',
        ):
            tag = {
                "show_value": "showVal",
                "show_percentage": "showPercent",
                "show_category_name": "showCatName",
                "show_legend_key": "showLegendKey",
                "show_series_name": "showSerName",
            }[name]
            el = d_lbls(m, f"<c:{tag}{text}/>")
            m.attempt(f"{name} read{text}", getattr, DataLabels(el), name)

    # font
    el = d_lbls(m, '<c:dLblPos val="ctr"/><c:showVal val="1"/>')
    labels = DataLabels(el)
    font = labels.font
    m.record("font", [type(font).__name__, font is labels.font, xml(el)])
    m.record("font cached on", sorted(vars(labels)))
    m.record("fresh font", DataLabels(el).font is font)
    font.bold = True
    m.record("bold", xml(el))
    m.attempt("font assign", setattr, labels, "font", font)
    m.attempt("font delete", delattr, labels, "font")

    # position
    for i, value in enumerate(
        (
            pos.CENTER,
            pos.OUTSIDE_END,
            pos.ABOVE,
            pos.BEST_FIT,
            -4108,
            0,
            True,
            -4108.0,
            Fraction(-4108),
            Decimal(0),
            None,
            "ctr",
            99,
            pos.MIXED,
            m.imp("enum.chart").XL_LEGEND_POSITION.BOTTOM,
            "",
            [],
        )
    ):
        el = d_lbls(m, '<c:dLblPos val="t"/><c:showVal val="1"/>')
        labels = DataLabels(el)
        m.attempt(f"position[{i}] =", setattr, labels, "position", value)
        m.record(f"position[{i}] xml", xml(el))
        m.attempt(f"position[{i}] read", lambda: labels.position)
    for member in pos:
        el = d_lbls(m)
        m.attempt(
            f"position {member.name}", setattr, DataLabels(el), "position", member
        )
        m.record(f"position {member.name} xml", xml(el))
    el = d_lbls(m)
    DataLabels(el).position = None
    m.record("position None on empty", xml(el))
    for text in ("<c:dLblPos/>", '<c:dLblPos val="zz"/>', '<c:dLblPos val=""/>'):
        el = d_lbls(m, text)
        m.attempt(f"position read {text}", lambda el=el: DataLabels(el).position)

    # number format
    class Code(str):
        pass

    for i, value in enumerate(
        ("0%", "", "General", Code("#,##0"), 'a<b&"c', "żółć", 5, None, b"0", "\x00")
    ):
        el = d_lbls(m, '<c:showVal val="1"/>')
        labels = DataLabels(el)
        labels.number_format = "0.0"
        m.record(f"number_format[{i}] first", [labels.number_format, xml(el)])
        labels.number_format_is_linked = True
        m.attempt(f"number_format[{i}] =", setattr, labels, "number_format", value)
        m.record(f"number_format[{i}] xml", xml(el))
        m.attempt(f"number_format[{i}] read", lambda: labels.number_format)
        m.record(f"number_format[{i}] linked", labels.number_format_is_linked)
    el = d_lbls(m)
    m.attempt("number_format int on empty", setattr, DataLabels(el), "number_format", 5)
    m.record("number_format int leaves", xml(el))
    m.attempt(
        "number_format absent code",
        lambda: DataLabels(d_lbls(m, "<c:numFmt/>")).number_format,
    )

    # number_format sets number_format_is_linked through self
    seen = []

    class Watching(DataLabels):
        @property
        def number_format_is_linked(self):
            return "mine"

        @number_format_is_linked.setter
        def number_format_is_linked(self, value):
            seen.append([value, xml(self._element)])
            if self._element is stop:
                raise RuntimeError("linked refused")

    stop = d_lbls(m)
    el = d_lbls(m)
    Watching(el).number_format = "0"
    m.record("subclass linked", [seen, xml(el)])
    m.attempt("subclass linked raises", setattr, Watching(stop), "number_format", "0")
    m.record("code written before", [seen, xml(stop)])
    el = d_lbls(m)
    m.attempt("refused code", setattr, Watching(el), "number_format", 5)
    m.record("linked not reached", [len(seen), xml(el)])

    # number_format_is_linked
    for i, value in enumerate((True, False, None, 1, 0, "x", 2, 1.5, "", "True")):
        el = d_lbls(m, '<c:showVal val="1"/>')
        labels = DataLabels(el)
        m.attempt(f"linked[{i}] =", setattr, labels, "number_format_is_linked", value)
        m.record(f"linked[{i}] xml", xml(el))
        m.attempt(f"linked[{i}] read", lambda: labels.number_format_is_linked)
    for text in (
        '<c:numFmt formatCode="0"/>',
        '<c:numFmt formatCode="0" sourceLinked="false"/>',
        '<c:numFmt formatCode="0" sourceLinked="q"/>',
    ):
        el = d_lbls(m, text)
        m.attempt(
            f"linked read {text}", lambda el=el: DataLabels(el).number_format_is_linked
        )

    # a stand-in element sees upstream's own statements
    for name in (
        *SHOWS,
        "number_format",
        "number_format_is_linked",
        "position",
        "font",
    ):
        log = []
        spy = Spy(log, answers={"val": "v", "formatCode": "c", "sourceLinked": None})
        m.attempt(
            f"spy read {name}",
            lambda spy=spy, name=name: type(getattr(DataLabels(spy), name)).__name__,
        )
        m.record(f"spy read {name} log", log)
        m.attempt(f"None read {name}", getattr, DataLabels(None), name)
        m.attempt(f"object read {name}", getattr, DataLabels(5), name)
        if name == "font":
            continue
        for value in ("0", None):
            log = []
            m.attempt(
                f"spy write {name} {value}", setattr, DataLabels(Spy(log)), name, value
            )
            m.record(f"spy write {name} {value} log", log)
        m.attempt(f"None write {name}", setattr, DataLabels(None), name, "0")
    for answers in ({"numFmt": None}, {"dLblPos": None}):
        log = []
        key = next(iter(answers))
        name = "position" if key == "dLblPos" else "number_format"
        m.attempt(
            f"spy absent {key}", getattr, DataLabels(Spy(log, answers=answers)), name
        )
        m.record(f"spy absent {key} log", log)

    # in a chart: the labels of a plot and of a series, saved and reopened
    embedded_workbooks(m)
    prs, c = chart(m, "LINE_MARKERS", cats=3, series=2)
    plot = c._chartSpace.xpath(".//c:lineChart")[0]
    series = plot.xpath("c:ser")[1]
    for where, el in (
        ("plot", plot.get_or_add_dLbls()),
        ("series", series.get_or_add_dLbls()),
    ):
        labels = DataLabels(el)
        labels.show_value = True
        labels.show_category_name = False
        labels.show_percentage = True
        labels.position = pos.ABOVE
        labels.number_format = "0.00"
        labels.font.italic = True
        m.record(f"{where} chart xml", xml(el))
    m.attempt("chart failure", setattr, labels, "position", "nowhere")
    m.record("chart after failure", xml(series.xpath("c:dLbls")[0]))
    labels.position = pos.BELOW
    prs = reopen(m, prs, out, "labels")
    space = prs.slides[0].shapes[0].chart._chartSpace
    for where, path in (
        ("plot", ".//c:lineChart/c:dLbls"),
        ("series", ".//c:ser/c:dLbls"),
    ):
        labels = DataLabels(space.xpath(path)[0])
        m.record(
            f"{where} reopened",
            [
                labels.show_value,
                labels.show_category_name,
                labels.show_percentage,
                labels.show_series_name,
                labels.position,
                labels.number_format,
                labels.number_format_is_linked,
                labels.font.italic,
            ],
        )

    # the behave deck's own labels
    deck = m.root.Presentation(m.fixture("cht-datalabels.pptx"))
    for n, slide in enumerate(deck.slides):
        space = slide.shapes[0].chart._chartSpace
        for i, el in enumerate(space.xpath(".//c:dLbls")):
            labels = DataLabels(el)
            m.record(
                f"deck {n}.{i}",
                [labels.position, labels.number_format, labels.number_format_is_linked]
                + [getattr(labels, name) for name in SHOWS],
            )
    deck.save(f"{out}/labels-deck.pptx")


@scenario
def scn_data_label_per_point(m, out):
    mod = m.imp("chart.datalabel")
    pos = m.imp("enum.chart").XL_DATA_LABEL_POSITION
    DataLabel = mod.DataLabel

    s = ser(m)
    dl = DataLabel(s, 2)
    m.record(
        "type",
        [type(dl).__name__, dl._ser is s, dl._element is s, dl._idx, sorted(vars(dl))],
    )
    m.relate("two proxies", dl, DataLabel(s, 2))
    m.relate("same proxy", dl, dl)
    kw = DataLabel(ser=s, idx=3)
    m.record("keyword", [kw._ser is s, kw._idx])
    m.record("unchecked", [DataLabel(1, "a")._ser, DataLabel(1, "a")._idx])
    m.attempt("no args", lambda: DataLabel())
    m.attempt("one arg", lambda: DataLabel(s))
    m.attempt("three args", lambda: DataLabel(s, 1, 2))
    m.attempt("wrong keyword", lambda: DataLabel(s, index=1))

    # getters and the two removing setters create nothing
    m.record("no label", [dl.has_text_frame, dl.position, dl._dLbl, xml(s)])
    dl.position = None
    dl.has_text_frame = False
    dl._remove_tx_rich()
    m.record("nothing created", xml(s))
    empty = ser(m, "<c:dLbls/>")
    d = DataLabel(empty, 0)
    d.position = None
    d.has_text_frame = 0
    m.record("empty dLbls", [d.has_text_frame, d.position, xml(empty)])

    dl.position = pos.CENTER
    m.record("position set", [xml(s), dl.position])
    dl.has_text_frame = True
    m.record("text frame on", [xml(s), dl.has_text_frame, dl.position])
    dl.position = None
    m.record("position off", [xml(s), dl.position])
    dl.has_text_frame = False
    m.record("text frame off", [xml(s), dl.has_text_frame])
    dl.position = None
    dl.has_text_frame = False
    m.record("off again", xml(s))

    for i, value in enumerate((1, "x", [1], 0.5, 0, "", None, [])):
        s = ser(m)
        d = DataLabel(s, 1)
        d.has_text_frame = True
        d.has_text_frame = value
        m.record(f"has_text_frame[{i}]", [d.has_text_frame, xml(s)])
    s = ser(m)
    log = []
    DataLabel(s, 1).has_text_frame = Truth(log, True, s)
    m.record("truth first", [log, xml(s)])
    s = ser(m)
    m.attempt(
        "truth raises", setattr, DataLabel(s, 1), "has_text_frame", Truth(log, None)
    )
    m.record("truth raised", xml(s))
    m.attempt("has_text_frame delete", delattr, DataLabel(s, 1), "has_text_frame")

    # text_frame
    s = ser(m, f"<c:dLbls>{label(4, '<c:spPr/><c:txPr/>')}</c:dLbls>")
    d = DataLabel(s, 4)
    tf = d.text_frame
    m.record(
        "text_frame", [type(tf).__name__, tf is d.text_frame, tf._parent is d, xml(s)]
    )
    tf.text = "hello"
    m.record("text", [d.text_frame.text, d.has_text_frame, xml(s)])
    m.attempt("text_frame assign", setattr, d, "text_frame", tf)
    s = ser(m)
    d = DataLabel(s, 1)
    m.record("text_frame creates", [d.text_frame.text, xml(s)])

    # font
    s = ser(m)
    d = DataLabel(s, 1)
    font = d.font
    m.record("font", [type(font).__name__, font is d.font, sorted(vars(d)), xml(s)])
    font.bold = True
    m.record("bold", xml(s))
    m.record("font then text_frame", [d.text_frame.text, xml(s)])
    cached = d.font
    cached.italic = True
    m.record("cached font on the removed txPr", [cached is font, cached.italic, xml(s)])
    m.record("fresh font", [DataLabel(s, 1).font.bold, xml(s)])
    m.attempt("font assign", setattr, d, "font", font)
    m.attempt("font delete", delattr, d, "font")
    s = ser(m)
    d = DataLabel(s, 1)
    d.text_frame
    m.record("font after text_frame", [d.font.size, xml(s)])

    # a string reference is not a text frame
    s = ser(
        m,
        f"<c:dLbls>{label(1, '<c:tx><c:strRef><c:f>q</c:f></c:strRef></c:tx>')}"
        f'{label(5)}<c:showVal val="1"/></c:dLbls>',
    )
    d = DataLabel(s, 1)
    m.record("strRef", [d.has_text_frame, d.position])
    d.has_text_frame = False
    m.record("strRef kept", xml(s))
    m.record("strRef replaced", [d.text_frame.text, xml(s)])
    d.has_text_frame = False
    m.record("rich removed", xml(s))
    s = ser(m, f"<c:dLbls>{label(1, '<c:tx><c:strRef/></c:tx>')}</c:dLbls>")
    DataLabel(s, 1).has_text_frame = True
    m.record("strRef to rich", xml(s))

    # where a new label goes
    s = ser(m, f'<c:dLbls>{label(1)}{label(5)}<c:showVal val="1"/></c:dLbls>')
    for idx in (3, 0, 9, 5, 4):
        DataLabel(s, idx).position = pos.CENTER
        m.record(f"insert {idx}", indices(s))
    s = ser(m, f"<c:dLbls>{label(4)}{label(1)}</c:dLbls>")
    DataLabel(s, 3).position = pos.CENTER
    m.record("unsorted", indices(s))
    s = ser(
        m,
        f"<c:dLbls>{placed(2, 'ctr')}{placed(2, 't')}</c:dLbls>",
    )
    m.record("duplicate index", DataLabel(s, 2).position)
    s = ser(m, "<c:dLbls><c:dLbl/></c:dLbls>")
    m.attempt("label without idx read", lambda: DataLabel(s, 0).position)
    m.attempt("label without idx", setattr, DataLabel(s, 0), "position", pos.CENTER)
    m.record("label without idx xml", xml(s))
    full = parse_c(
        m,
        '<c:ser {ns}><c:idx val="0"/><c:order val="0"/><c:tx/><c:spPr/><c:marker/><c:dPt/>'
        "<c:cat/><c:val/></c:ser>",
    )
    DataLabel(full, 0).position = pos.CENTER
    m.record("place in series", xml(full))

    # the index is whatever was given
    log = []

    class Logged(int):
        def __str__(self):
            log.append("str")
            return "7"

    class OnlyInt:
        def __int__(self):
            log.append("int")
            return 2

    class OnlyIndex:
        def __index__(self):
            log.append("index")
            return 2

    class Plain(int):
        pass

    cases = (
        ("-1", -1),
        ("huge", 10**30),
        ("2**32", 2**32),
        ("2**32-1", 2**32 - 1),
        ("digits", 10**5000),
        ("True", True),
        ("False", False),
        ("float 2.0", 2.0),
        ("float 1.5", 1.5),
        ("float 2.5", 2.5),
        ("nan", float("nan")),
        ("inf", float("inf")),
        ("str", "2"),
        ("bytes", b"2"),
        ("None", None),
        ("tuple 2", (2,)),
        ("tuple 3", (3,)),
        ("empty tuple", ()),
        ("long tuple", (1, 2)),
        ("dict", {}),
        ("Decimal 2", Decimal(2)),
        ("Decimal 3", Decimal(3)),
        ("Fraction 5/2", Fraction(5, 2)),
        ("Logged 2", Logged(2)),
        ("Logged 3", Logged(3)),
        ("Plain 3", Plain(3)),
        ("OnlyInt", OnlyInt()),
        ("OnlyIndex", OnlyIndex()),
        ("enum", pos.CENTER),
    )
    for name, idx in cases:
        for state, inner in (
            ("none", ""),
            ("other", f"<c:dLbls>{placed(2, 't')}</c:dLbls>"),
        ):
            s = ser(m, inner)
            d = DataLabel(s, idx)
            key = f"idx {name} {state}"
            del log[:]
            m.attempt(f"{key} position", lambda: d.position)
            m.attempt(f"{key} has_text_frame", lambda: d.has_text_frame)
            m.attempt(f"{key} position None", setattr, d, "position", None)
            m.attempt(
                f"{key} has_text_frame False", setattr, d, "has_text_frame", False
            )
            m.record(f"{key} reads", [list(log), xml(s) if len(xml(s)) < 500 else None])
            del log[:]
            m.attempt(f"{key} position =", setattr, d, "position", pos.CENTER)
            m.record(f"{key} after position", [list(log), xml(s), indices(s)])
            s = ser(m, inner)
            m.attempt(
                f"{key} has_text_frame =",
                setattr,
                DataLabel(s, idx),
                "has_text_frame",
                True,
            )
            m.record(f"{key} after tx", xml(s))
            s = ser(m, inner)
            m.attempt(f"{key} text_frame", lambda: DataLabel(s, idx).text_frame.text)
            m.record(f"{key} after text_frame", indices(s))
            s = ser(m, inner)
            m.attempt(f"{key} font", lambda: DataLabel(s, idx).font.bold)
            m.record(f"{key} after font", indices(s))
            m.attempt(f"{key} same idx", lambda: d._idx is idx)

    # position values
    for i, value in enumerate(
        (-4108, True, -4108.0, Fraction(-4108), "ctr", 99, pos.MIXED, [])
    ):
        s = ser(m)
        d = DataLabel(s, 1)
        d.position = pos.ABOVE
        m.attempt(f"position[{i}] =", setattr, d, "position", value)
        m.record(f"position[{i}] xml", xml(s))
        m.attempt(f"position[{i}] read", lambda: d.position)
    s = ser(m)
    m.attempt("refused on no label", setattr, DataLabel(s, 1), "position", "ctr")
    m.record("refused leaves", xml(s))
    for text in ("<c:dLblPos/>", '<c:dLblPos val="zz"/>'):
        s = ser(m, f"<c:dLbls>{label(1, text)}</c:dLbls>")
        m.attempt(f"position read {text}", lambda s=s: DataLabel(s, 1).position)
    m.attempt("position delete", delattr, DataLabel(s, 1), "position")

    # the private members
    s = ser(m)
    d = DataLabel(s, 1)
    m.record("_dLbl absent", d._dLbl)
    got = d._get_or_add_dLbl()
    m.record(
        "_get_or_add_dLbl",
        [tag(got), got is d._dLbl, got is d._get_or_add_dLbl(), xml(s)],
    )
    tx_pr = d._get_or_add_txPr()
    m.record("_get_or_add_txPr", [tag(tx_pr), xml(s)])
    rich = d._get_or_add_rich()
    m.record("_get_or_add_rich", [tag(rich), rich is d._get_or_add_rich(), xml(s)])
    tx = d._get_or_add_tx_rich()
    m.record("_get_or_add_tx_rich", [tag(tx), tx[0] is rich, xml(s)])
    m.record("_remove_tx_rich", [d._remove_tx_rich(), xml(s)])
    m.attempt("_dLbl assign", setattr, d, "_dLbl", None)

    # public members call the private ones through self
    calls = []

    class Spying(DataLabel):
        @property
        def _dLbl(self):
            calls.append("_dLbl")
            return self.answers.get("_dLbl")

        def _get_or_add_dLbl(self):
            calls.append("_get_or_add_dLbl")
            return self.answers.get("_get_or_add_dLbl")

        def _get_or_add_rich(self):
            calls.append("_get_or_add_rich")
            return self.answers.get("_get_or_add_rich")

        def _get_or_add_tx_rich(self):
            calls.append("_get_or_add_tx_rich")

        def _get_or_add_txPr(self):
            calls.append("_get_or_add_txPr")
            return self.answers.get("_get_or_add_txPr")

        def _remove_tx_rich(self):
            calls.append("_remove_tx_rich")

    def spying(**answers):
        d = Spying(ser(m), 0)
        d.answers = answers
        del calls[:]
        return d

    d = spying()
    m.record("spying absent", [d.has_text_frame, d.position])
    d.position = None
    d.has_text_frame = True
    d.has_text_frame = False
    m.record("spying calls", list(calls))
    d = spying()
    m.attempt("spying position set", setattr, d, "position", pos.CENTER)
    m.record("spying position calls", list(calls))
    d = spying()
    m.attempt("spying text_frame", lambda: d.text_frame._element)
    m.attempt("spying font", lambda: d.font)
    m.record("spying text calls", list(calls))
    log = []
    stand_in = Spy(log, answers={"xpath()": [], "dLblPos": None})
    d = spying(_dLbl=stand_in, _get_or_add_dLbl=stand_in)
    m.record("stand-in reads", [d.has_text_frame, d.position])
    d.position = None
    d.position = "anything"
    m.record("stand-in log", [list(calls), log])
    log = []
    stand_in = Spy(
        log, answers={"xpath()": [1], "dLblPos": Spy(log, "pos", {"val": 9})}
    )
    d = spying(_dLbl=stand_in)
    m.record("stand-in answers", [d.has_text_frame, d.position])
    real = parse_c(m, "<c:txPr {ns}><a:bodyPr/><a:p/></c:txPr>")
    d = spying(_get_or_add_txPr=real, _get_or_add_rich=real)
    m.record(
        "overridden element", [d.text_frame._element is real, d.font.bold, xml(real)]
    )
    m.record("overridden calls", list(calls))

    # the private members run through self too
    class Handed(DataLabel):
        answer = None

        def _get_or_add_dLbl(self):
            calls.append("_get_or_add_dLbl")
            return self.answer

        @property
        def _dLbl(self):
            calls.append("_dLbl")
            return self.answer

    for name in (
        "_get_or_add_rich",
        "_get_or_add_tx_rich",
        "_get_or_add_txPr",
        "_remove_tx_rich",
    ):
        log = []
        h = Handed(ser(m), 0)
        h.answer = Spy(log)
        del calls[:]
        m.attempt(
            f"handed {name}", lambda h=h, name=name: type(getattr(h, name)()).__name__
        )
        m.record(f"handed {name} log", [list(calls), log])
        h.answer = None
        m.attempt(f"handed {name} None", lambda h=h, name=name: getattr(h, name)())

    # a stand-in series
    for name in (
        "_dLbl",
        "_get_or_add_dLbl",
        "_get_or_add_rich",
        "_get_or_add_tx_rich",
        "_get_or_add_txPr",
        "_remove_tx_rich",
    ):
        log = []
        d = DataLabel(Spy(log, "ser"), 4)

        def run(d=d, name=name):
            got = getattr(d, name)
            return type(got if name == "_dLbl" else got()).__name__

        m.attempt(f"stand-in series {name}", run)
        m.record(f"stand-in series {name} log", log)
        m.attempt(f"None series {name}", run, DataLabel(None, 0), name)
        m.attempt(f"int series {name}", run, DataLabel(5, 0), name)
    m.attempt("None series has_text_frame", lambda: DataLabel(None, 0).has_text_frame)
    m.attempt("element without get_dLbl", lambda: DataLabel(d_lbls(m), 0).position)
    m.attempt(
        "element without get_or_add_dLbl",
        setattr,
        DataLabel(d_lbls(m), 0),
        "position",
        0,
    )

    # attributes are read through self
    reads = []

    class Reading(DataLabel):
        @property
        def _ser(self):
            reads.append("_ser")
            return self.__dict__["_ser"]

        @_ser.setter
        def _ser(self, value):
            self.__dict__["_ser"] = value

        @property
        def _idx(self):
            reads.append("_idx")
            return self.__dict__["_idx"]

        @_idx.setter
        def _idx(self, value):
            self.__dict__["_idx"] = value

    s = ser(m)
    d = Reading(s, 6)
    del reads[:]
    d.position
    d.position = pos.CENTER
    d.has_text_frame = True
    d.has_text_frame = False
    d.font
    m.record("reads", reads)
    d.__dict__["_idx"] = 7
    d.position = pos.CENTER
    m.record("index followed", indices(s))

    # a detached series keeps working
    root = parse_c(
        m,
        '<c:barChart {ns}><c:ser><c:idx val="0"/><c:order val="0"/></c:ser></c:barChart>',
    )
    d = DataLabel(root[0], 1)
    root.remove(root[0])
    d.position = pos.CENTER
    m.record("detached", [d.position, xml(d._ser), xml(root)])

    # in a chart, saved and reopened
    embedded_workbooks(m)
    prs, c = chart(m, "COLUMN_CLUSTERED", cats=4, series=2)
    series = c._chartSpace.xpath(".//c:ser")[1]
    DataLabel(series, 2).position = pos.OUTSIDE_END
    DataLabel(series, 0).text_frame.text = "first"
    DataLabel(series, 3).font.bold = True
    m.attempt("chart failure", setattr, DataLabel(series, 1), "position", "up")
    m.record("chart xml", [indices(series), xml(series.xpath("c:dLbls")[0])])
    DataLabel(series, 1).position = pos.INSIDE_BASE
    prs = reopen(m, prs, out, "point-labels")
    series = prs.slides[0].shapes[0].chart._chartSpace.xpath(".//c:ser")[1]
    for idx in range(5):
        d = DataLabel(series, idx)
        m.record(f"reopened {idx}", [d.has_text_frame, d.position])
    m.record(
        "reopened values",
        [DataLabel(series, 0).text_frame.text, DataLabel(series, 3).font.bold],
    )

    # the behave deck's own points
    deck = m.root.Presentation(m.fixture("cht-point-props.pptx"))
    for n, slide in enumerate(deck.slides):
        space = slide.shapes[0].chart._chartSpace
        for i, series in enumerate(space.xpath(".//c:ser")[:2]):
            for idx in range(3):
                d = DataLabel(series, idx)
                m.record(f"deck {n}.{i}.{idx}", [d.has_text_frame, d.position])


OTHER_ELEMENTS = (
    (
        "dLbl",
        '<c:dLbl {ns}><c:idx val="1"/><c:dLblPos val="t"/><c:showVal val="1"/></c:dLbl>',
    ),
    ("legend", '<c:legend {ns}><c:legendPos val="b"/></c:legend>'),
    ("valAx", '<c:valAx {ns}><c:numFmt formatCode="0" sourceLinked="1"/></c:valAx>'),
    ("title", "<c:title {ns}/>"),
    ("ser", '<c:ser {ns}><c:idx val="0"/><c:order val="0"/></c:ser>'),
    ("barChart", "<c:barChart {ns}/>"),
    ("plotArea", "<c:plotArea {ns}/>"),
    ("rich", "<c:rich {ns}><a:bodyPr/><a:p/></c:rich>"),
)


@scenario
def scn_labels_over_other_elements(m, out):
    mod = m.imp("chart.datalabel")
    pos = m.imp("enum.chart").XL_DATA_LABEL_POSITION
    writes = (
        *((name, True) for name in SHOWS),
        ("number_format", "0.0"),
        ("number_format_is_linked", True),
        ("position", pos.CENTER),
        ("position", None),
    )
    for kind, text in OTHER_ELEMENTS:
        for name in (
            *SHOWS,
            "number_format",
            "number_format_is_linked",
            "position",
            "font",
        ):
            el = parse_c(m, text)
            m.attempt(
                f"labels over {kind} read {name}",
                lambda el=el, name=name: plain_value(getattr(mod.DataLabels(el), name)),
            )
            m.record(f"labels over {kind} read {name} xml", xml(el))
        for name, value in writes:
            el = parse_c(m, text)
            m.attempt(
                f"labels over {kind} {name}={value!s}",
                setattr,
                mod.DataLabels(el),
                name,
                value,
            )
            m.record(f"labels over {kind} {name}={value!s} xml", xml(el))

        # a label whose series is another element, and helpers that answer one
        el = parse_c(m, text)
        d = mod.DataLabel(el, 1)
        m.attempt(f"point of {kind} position", lambda d=d: d.position)
        m.attempt(f"point of {kind} position =", setattr, d, "position", pos.CENTER)
        m.attempt(f"point of {kind} has_text_frame", lambda d=d: d.has_text_frame)
        m.attempt(f"point of {kind} text_frame", lambda d=d: d.text_frame.text)
        m.record(f"point of {kind} xml", xml(el))

        class Answering(mod.DataLabel):
            answer = None

            @property
            def _dLbl(self):
                return self.answer

            def _get_or_add_dLbl(self):
                return self.answer

        for name, act in (
            ("has_text_frame", lambda d: d.has_text_frame),
            ("position", lambda d: d.position),
            ("position =", lambda d: setattr(d, "position", pos.CENTER)),
            ("position None", lambda d: setattr(d, "position", None)),
            ("remove", lambda d: d._remove_tx_rich()),
            ("rich", lambda d: tag(d._get_or_add_rich())),
            ("tx_rich", lambda d: tag(d._get_or_add_tx_rich())),
            ("txPr", lambda d: tag(d._get_or_add_txPr())),
        ):
            el = parse_c(m, text)
            d = Answering(ser(m), 1)
            d.answer = el
            m.attempt(f"helper answers {kind} {name}", act, d)
            m.record(f"helper answers {kind} {name} xml", xml(el))


def plain_value(value):
    if hasattr(value, "tag"):
        return tag(value)
    return (
        value
        if value is None or isinstance(value, (str, int))
        else type(value).__name__
    )


@scenario
def scn_labels_read_self_as_upstream(m, out):
    mod = m.imp("chart.datalabel")
    pos = m.imp("enum.chart").XL_DATA_LABEL_POSITION
    log = []

    def watched(base, answers):
        class Watched(base):
            def __getattribute__(self, name):
                if not name.startswith("__"):
                    log.append(name)
                    if name in answers:
                        queue = answers[name]
                        return queue.pop(0) if len(queue) > 1 else queue[0]
                return super().__getattribute__(name)

        return Watched

    def act(label, subject, name, *value):
        del log[:]
        if value:
            m.attempt(label, setattr, subject, name, value[0])
        else:
            m.attempt(label, lambda: plain_value(getattr(subject, name)))
        m.record(f"{label} reads", list(log))

    for name in (
        *SHOWS,
        "number_format",
        "number_format_is_linked",
        "position",
        "font",
    ):
        values = [()]
        if name != "font":
            values.append(
                (
                    pos.CENTER
                    if name == "position"
                    else "0"
                    if "format" in name
                    else True,
                )
            )
        if name == "position":
            values.append((None,))
        for value in values:
            els = [
                d_lbls(m, '<c:numFmt formatCode="1" sourceLinked="0"/>')
                for _ in range(3)
            ]
            subject = watched(mod.DataLabels, {"_element": list(els)})(els[0])
            label = f"labels {name} {'write ' + str(value[0]) if value else 'read'}"
            act(label, subject, name, *value)
            m.record(f"{label} xml", [xml(e) for e in els])

    for name, value in (
        ("has_text_frame", ()),
        ("has_text_frame", (True,)),
        ("has_text_frame", (False,)),
        ("position", ()),
        ("position", (pos.CENTER,)),
        ("position", (None,)),
        ("text_frame", ()),
        ("font", ()),
        ("_dLbl", ()),
    ):
        # the series and the index answer differently each time they are read
        sers = [
            ser(
                m,
                f"<c:dLbls>{placed(0, 't')}{placed(1, 'b')}{placed(2, 'r')}</c:dLbls>",
            )
            for _ in range(3)
        ]
        subject = watched(mod.DataLabel, {"_ser": list(sers), "_idx": [1, 2, 0]})(
            sers[0], 1
        )
        label = f"point {name} {'write ' + str(value[0]) if value else 'read'}"
        act(label, subject, name, *value)
        m.record(f"{label} xml", [xml(s) for s in sers])
    for name in (
        "_get_or_add_dLbl",
        "_get_or_add_rich",
        "_get_or_add_tx_rich",
        "_get_or_add_txPr",
        "_remove_tx_rich",
    ):
        sers = [ser(m) for _ in range(3)]
        subject = watched(mod.DataLabel, {"_ser": list(sers), "_idx": [1, 2, 0]})(
            sers[0], 1
        )
        del log[:]
        m.attempt(f"point {name}()", lambda: tag_or_none(getattr(subject, name)()))
        m.record(f"point {name}() reads", [list(log), [indices(s) for s in sers]])


def loud_classes(log):
    """`str`, `int`, `float` and plain objects that log the calls a conversion can make."""

    def logged(kind, name):
        base = getattr(kind, name, None)

        def call(self, *args):
            log.append(f"{kind.__name__}.{name}")
            return base(self, *args)

        return call

    made = {}
    for kind in (str, int, float):
        names = ["__str__", "__repr__", "__eq__", "__bool__", "__len__", "__format__"]
        names += ["__float__", "__int__", "__index__"]
        body = {n: logged(kind, n) for n in names if hasattr(kind, n)}
        body["__hash__"] = logged(kind, "__hash__")
        made[kind.__name__] = type(f"Loud_{kind.__name__}", (kind,), body)

    class Loud:
        def __init__(self, equal=()):
            self.equal = equal

        def __eq__(self, other):
            log.append(f"obj.__eq__({other!r})")
            return any(other is e for e in self.equal)

        def __hash__(self):
            log.append("obj.__hash__")
            return 1

        def __repr__(self):
            log.append("obj.__repr__")
            return "Loud()"

        def __str__(self):
            log.append("obj.__str__")
            return "loud"

        def __bool__(self):
            log.append("obj.__bool__")
            return True

        def __float__(self):
            log.append("obj.__float__")
            return 0.5

    made["object"] = Loud
    return made


@scenario
def scn_labels_call_user_methods_as_upstream(m, out):
    mod = m.imp("chart.datalabel")
    log = []
    loud = loud_classes(log)
    values = (
        ("str", lambda: loud["str"]("0")),
        ("int 1", lambda: loud["int"](1)),
        ("int 0", lambda: loud["int"](0)),
        ("int 7", lambda: loud["int"](7)),
        ("int -4108", lambda: loud["int"](-4108)),
        ("float 1", lambda: loud["float"](1.0)),
        ("object", lambda: loud["object"]()),
        ("object == None", lambda: loud["object"]((None,))),
        ("object == True", lambda: loud["object"]((True,))),
        ("Decimal 1", lambda: Decimal(1)),
        ("Fraction 0", lambda: Fraction(0)),
        ("tuple", lambda: (1, 2)),
        ("one tuple", lambda: (True,)),
        ("empty tuple", tuple),
        ("bytes", lambda: b"1"),
    )
    for prop in ("number_format", "number_format_is_linked", "position", "show_value"):
        for name, make in values:
            el = d_lbls(m, '<c:showPercent val="1"/>')
            value = make()
            del log[:]
            m.attempt(f"labels {prop} {name}", setattr, mod.DataLabels(el), prop, value)
            m.record(f"labels {prop} {name} calls", [list(log), xml(el)])
    for prop in ("position", "has_text_frame"):
        for name, make in values:
            s = ser(m)
            value = make()
            del log[:]
            m.attempt(f"point {prop} {name}", setattr, mod.DataLabel(s, 1), prop, value)
            m.record(f"point {prop} {name} calls", [list(log), xml(s)])

    # an index: only its text and number conversions (core does not run upstream's comparisons)
    def index(base, log_names):
        body = {}
        for n in log_names:

            def call(self, n=n):
                log.append(n)
                return getattr(int, n)(self)

            body[n] = call
        return type("Index", (base,), body)

    index_class = index(int, ("__str__", "__repr__", "__int__", "__index__"))
    for idx in (1, 3):
        s = ser(m, f"<c:dLbls>{placed(1, 't')}</c:dLbls>")
        d = mod.DataLabel(s, index_class(idx))
        del log[:]
        m.attempt(f"index {idx} read", lambda d=d: d.position)
        m.record(f"index {idx} read calls", list(log))
        del log[:]
        m.attempt(f"index {idx} write", setattr, d, "has_text_frame", True)
        m.record(f"index {idx} write calls", [list(log), indices(s)])

    # code run by the index or the value moves the elements the setter already holds
    def removing(el, answer):
        class Removing:
            def __int__(self):
                for child in list(el):
                    if child.tag.endswith("}dLbls"):
                        el.remove(child)
                return answer

        return Removing()

    for answer in (1, 3):
        s = ser(m, f"<c:dLbls>{placed(1, 't')}</c:dLbls>")
        held = s[2]
        d = mod.DataLabel(s, removing(s, answer))
        m.attempt(f"index removes dLbls {answer} read", lambda d=d: d.position)
        m.record(f"index removes dLbls {answer} read xml", [xml(s), xml(held)])
        s = ser(m, f"<c:dLbls>{placed(1, 't')}</c:dLbls>")
        held = s[2]
        d = mod.DataLabel(s, removing(s, answer))
        m.attempt(f"index removes dLbls {answer} write", setattr, d, "position", 0)
        m.record(f"index removes dLbls {answer} write xml", [xml(s), xml(held)])

    for subject in ("labels", "point"):
        root = d_lbls(m) if subject == "labels" else ser(m)

        class Removes:
            def __init__(self, root):
                self.root, self.held = root, None

            def __eq__(self, other):
                self.held = self.root.xpath(".//c:dLblPos")[0]
                self.held.getparent().remove(self.held)
                return other == -4108

            def __hash__(self):
                return hash(-4108)

        value = Removes(root)
        proxy = mod.DataLabels(root) if subject == "labels" else mod.DataLabel(root, 1)
        m.attempt(
            f"{subject} position value removes", setattr, proxy, "position", value
        )
        m.record(
            f"{subject} position value removes xml",
            [xml(root), None if value.held is None else xml(value.held)],
        )


@scenario
def scn_label_upstream_inputs(m, out):
    """Every input of the `DescribeDataLabel` fixtures of python-pptx's unit tests."""
    mod = m.imp("chart.datalabel")
    pos = m.imp("enum.chart").XL_DATA_LABEL_POSITION

    def lbl(idx, inner=""):
        return f"<c:dLbls>{label(idx, inner)}</c:dLbls>"

    body = "<c:txPr><a:bodyPr/><a:p/></c:txPr>"
    str_ref, rich = "<c:tx><c:strRef/></c:tx>", "<c:tx><c:rich/></c:tx>"
    starts = (
        "",
        "<c:dLbls/>",
        lbl(42),
        lbl(42, str_ref),
        lbl(24, rich),
        lbl(42, rich),
        lbl(42, '<c:dLblPos val="ctr"/>'),
        lbl(42, '<c:dLblPos val="b"/>'),
        lbl(9, body),
    )
    for i, inner in enumerate(starts):
        for idx in (42, 9):
            d = mod.DataLabel(ser(m, inner), idx)
            m.record(f"{i}.{idx} reads", [d.has_text_frame, d.position])
            for name, value in (
                ("has_text_frame", False),
                ("has_text_frame", True),
                ("position", pos.CENTER),
                ("position", pos.BELOW),
                ("position", None),
            ):
                s = ser(m, inner)
                setattr(mod.DataLabel(s, idx), name, value)
                m.record(f"{i}.{idx} {name}={value!s}", xml(s))
            s = ser(m, inner)
            d = mod.DataLabel(s, idx)
            rich_el = d._get_or_add_rich()
            m.record(
                f"{i}.{idx} rich",
                [rich_el is s.xpath("c:dLbls/c:dLbl/c:tx/c:rich")[-1], xml(s)],
            )
            s = ser(m, inner)
            d = mod.DataLabel(s, idx)
            frame = d.text_frame
            m.record(f"{i}.{idx} text_frame", [frame._parent is d, xml(s)])
            s = ser(m, inner)
            font = mod.DataLabel(s, idx).font
            m.record(f"{i}.{idx} font", [type(font).__name__, xml(s)])


@scenario
def scn_labels_upstream_inputs(m, out):
    """Every input of the `DescribeDataLabels` fixtures of python-pptx's unit tests."""
    mod = m.imp("chart.datalabel")
    for name, tag_name in (
        ("show_value", "showVal"),
        ("show_percentage", "showPercent"),
        ("show_category_name", "showCatName"),
        ("show_legend_key", "showLegendKey"),
        ("show_series_name", "showSerName"),
    ):
        child = f"<c:{tag_name}"
        for inner in (
            "",
            f"{child}/>",
            f'{child} val="0"/>',
            f'{child} val="1"/>',
            f'{child} val="true"/>',
        ):
            m.record(
                f"{name} read {inner}",
                getattr(mod.DataLabels(d_lbls(m, inner)), name),
            )
            for value in (False, True):
                el = d_lbls(m, inner)
                setattr(mod.DataLabels(el), name, value)
                m.record(f"{name}={value} over {inner}", xml(el))
    for inner in (
        "",
        "<c:numFmt/>",
        '<c:numFmt formatCode="foobar"/>',
        '<c:numFmt formatCode="General"/>',
        '<c:numFmt sourceLinked="0"/>',
        '<c:numFmt sourceLinked="1"/>',
        "<c:txPr><a:bodyPr/><a:p/></c:txPr>",
        "<c:txPr><a:bodyPr/><a:p><a:pPr/></a:p></c:txPr>",
    ):
        labels = mod.DataLabels(d_lbls(m, inner))
        m.attempt(f"linked read {inner}", lambda: labels.number_format_is_linked)
        m.attempt(f"format read {inner}", lambda: labels.number_format)
        for value in ("General", "00.00"):
            el = d_lbls(m, inner)
            m.attempt(
                f"format={value} {inner}",
                setattr,
                mod.DataLabels(el),
                "number_format",
                value,
            )
            m.record(f"format={value} {inner} xml", xml(el))
        for value in (True, False, None):
            el = d_lbls(m, inner)
            mod.DataLabels(el).number_format_is_linked = value
            m.record(f"linked={value} {inner}", xml(el))
        el = d_lbls(m, inner)
        m.record(f"font {inner}", [type(mod.DataLabels(el).font).__name__, xml(el)])


@scenario
def scn_labels_convert_after_creating(m, out):
    """A value is converted where upstream converts it: after the element it goes into exists."""
    mod = m.imp("chart.datalabel")
    log = []

    class Meta(type):
        def __str__(cls):
            log.append(xml(held))
            if cls.__name__ == "Raising":
                raise RuntimeError("type text")
            return "<a type>"

    class Raising(metaclass=Meta):
        pass

    class Named(metaclass=Meta):
        pass

    class Text(str):
        pass

    surrogate = chr(0xD800)
    for name, make in (
        ("surrogate", lambda: surrogate),
        ("surrogate inside", lambda: "0" + surrogate),
        ("surrogate subclass", lambda: Text(surrogate)),
        ("raising type", Raising),
        ("named type", Named),
        ("control", lambda: "\x01"),
    ):
        for prop in ("number_format", "number_format_is_linked", "position"):
            held = d_lbls(m, '<c:showVal val="1"/>')
            del log[:]
            m.attempt(
                f"labels {prop} {name}", setattr, mod.DataLabels(held), prop, make()
            )
            m.record(f"labels {prop} {name} xml", [list(log), xml(held)])
        held = ser(m)
        del log[:]
        m.attempt(
            f"point position {name}",
            setattr,
            mod.DataLabel(held, 1),
            "position",
            make(),
        )
        m.record(f"point position {name} xml", [list(log), xml(held)])

    # an index that is not a number, before and after there is a c:dLbls
    class Index(metaclass=Meta):
        pass

    for name, make in (
        ("surrogate", lambda: surrogate),
        ("text", lambda: "1"),
        ("object", Index),
    ):
        for state, inner in (("none", ""), ("some", f"<c:dLbls>{label(1)}</c:dLbls>")):
            held = ser(m, inner)
            d = mod.DataLabel(held, make())
            del log[:]
            m.attempt(f"index {name} {state} read", lambda d=d: d.position)
            m.attempt(f"index {name} {state} tf", lambda d=d: d.has_text_frame)
            m.attempt(f"index {name} {state} write", setattr, d, "position", 0)
            m.record(f"index {name} {state} xml", [len(log), xml(held)])


@scenario
def scn_labels_ask_a_refused_value_what_upstream_asks(m, out):
    mod = m.imp("chart.datalabel")
    log = []

    class Meta(type):
        def __str__(cls):
            log.append("type str")
            raise RuntimeError("type text")

        def __repr__(cls):
            log.append("type repr")
            return "<meta>"

    class Value(metaclass=Meta):
        def __eq__(self, other):
            log.append(f"eq {other!r}")
            return False

        __hash__ = None

        def __str__(self):
            log.append("str")
            return "not-bool"

        def __buffer__(self, flags):
            log.append("buffer")
            return memoryview(b"1")

    class Plain:
        def __buffer__(self, flags):
            log.append("buffer")
            return memoryview(b"1")

    class Integral:
        """Not an index: no number can be made of it."""

        def __buffer__(self, flags):
            log.append("buffer")
            return memoryview(b"1")

        def __int__(self):
            log.append("int")
            return 7

    for prop in ("number_format_is_linked", "number_format", "position"):
        for name, make in (("meta", Value), ("buffer", Plain)):
            el = d_lbls(m)
            del log[:]
            m.attempt(f"{prop} {name}", setattr, mod.DataLabels(el), prop, make())
            m.record(f"{prop} {name} calls", [dedupe(log), xml(el)])
    surrogate = chr(0xDC80)
    for name, value in (("surrogate", surrogate), ("pair", (surrogate, 1))):
        el = d_lbls(m)
        m.attempt(
            f"linked {name}",
            setattr,
            mod.DataLabels(el),
            "number_format_is_linked",
            value,
        )
        m.record(f"linked {name} xml", xml(el))
    s = ser(m)
    del log[:]
    m.attempt("index buffer", setattr, mod.DataLabel(s, Integral()), "position", 0)
    m.record("index buffer calls", [dedupe(log), xml(s)])


def dedupe(log):
    """The calls in order, a run of one call counted once."""
    return [c for i, c in enumerate(log) if i == 0 or log[i - 1] != c]


def replaced(el, name, log, answer="same"):
    """Replace `el.name` with a logging stand-in; `answer` is what it does after logging."""
    original = getattr(el, name)

    def stand_in(*args):
        log.append(f"{name}({len(args)})")
        if answer == "raise":
            raise RuntimeError(f"replacement {name}")
        if answer == "none":
            return None
        return original(*args)

    setattr(el, name, stand_in)


@scenario
def scn_labels_follow_a_replaced_element_method(m, out):
    mod = m.imp("chart.datalabel")
    pos = m.imp("enum.chart").XL_DATA_LABEL_POSITION
    log = []

    def run(label_, action, el, proxy):
        del log[:]
        m.attempt(label_, action, proxy)
        m.record(f"{label_} calls", [list(log), xml(el)])

    inner = '<c:dLbls><c:dLbl><c:idx val="1"/><c:dLblPos val="t"/></c:dLbl></c:dLbls>'
    point_actions = (
        ("read", lambda d: d.position),
        ("tf", lambda d: d.has_text_frame),
        ("write", lambda d: setattr(d, "position", pos.CENTER)),
        ("drop", lambda d: setattr(d, "position", None)),
        ("tf on", lambda d: setattr(d, "has_text_frame", True)),
        ("tf off", lambda d: setattr(d, "has_text_frame", False)),
        ("text_frame", lambda d: d.text_frame.text),
        ("font", lambda d: d.font.bold),
    )
    for name in ("get_dLbl", "get_or_add_dLbl", "get_or_add_dLbls", "xpath"):
        for answer in ("same", "none", "raise"):
            for action_name, action in point_actions:
                for idx in (1, 2):
                    s = ser(m, inner)
                    replaced(s, name, log, answer)
                    run(
                        f"ser {name} {answer} {action_name} {idx}",
                        action,
                        s,
                        mod.DataLabel(s, idx),
                    )
    for name in (
        "get_or_add_dLblPos",
        "_remove_dLblPos",
        "_remove_spPr",
        "_remove_txPr",
        "get_or_add_rich",
        "get_or_add_tx_rich",
        "get_or_add_txPr",
        "remove_tx_rich",
        "xpath",
    ):
        for answer in ("same", "none", "raise"):
            for action_name, action in point_actions:
                # `remove_tx_rich` reaches `self.xpath` inside the package's element method
                if name == "xpath" and action_name == "tf off":
                    continue
                s = ser(m, inner)
                held = s.xpath("c:dLbls/c:dLbl")[0]
                replaced(held, name, log, answer)
                run(
                    f"dLbl {name} {answer} {action_name}",
                    action,
                    s,
                    mod.DataLabel(s, 1),
                )

    label_actions = (
        *((n, lambda p, n=n: getattr(p, n)) for n in SHOWS),
        *((f"{n} =", lambda p, n=n: setattr(p, n, True)) for n in SHOWS),
        ("format", lambda p: p.number_format),
        ("format =", lambda p: setattr(p, "number_format", "0")),
        ("linked =", lambda p: setattr(p, "number_format_is_linked", True)),
        ("position =", lambda p: setattr(p, "position", pos.CENTER)),
        ("position None", lambda p: setattr(p, "position", None)),
        ("font", lambda p: p.font.bold),
    )
    for name in (
        *(
            f"get_or_add_{c}"
            for c in (
                "showVal",
                "showPercent",
                "showCatName",
                "showLegendKey",
                "showSerName",
            )
        ),
        "get_or_add_numFmt",
        "get_or_add_dLblPos",
        "_remove_dLblPos",
    ):
        for answer in ("same", "raise"):
            for action_name, action in label_actions:
                el = d_lbls(m, '<c:dLblPos val="t"/>')
                replaced(el, name, log, answer)
                run(
                    f"dLbls {name} {answer} {action_name}",
                    action,
                    el,
                    mod.DataLabels(el),
                )

    # an attribute nothing calls changes nothing
    el = d_lbls(m)
    el.note = "mine"
    mod.DataLabels(el).show_value = True
    s = ser(m)
    s.note = "mine"
    mod.DataLabel(s, 1).position = pos.CENTER
    m.record("unrelated attribute", [xml(el), xml(s)])
