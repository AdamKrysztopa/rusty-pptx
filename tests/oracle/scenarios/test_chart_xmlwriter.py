"""`pptx.chart.xmlwriter`: the chart writers `ChartXmlWriter` builds, what they write for each chart
type and data shape, which of the chart data's attributes they read and in what order, and how a
value of any type reaches the XML text."""

# ruff: noqa: B023, BLE001, PLC3002
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

import datetime as dt
import decimal
import hashlib
import sys
import weakref

from tests.oracle.harness import scenario

CATEGORY, XY, BUBBLE = "category", "xy", "bubble"
NOTES = "A&B <x> \"q\" ]]> 'z'"
SEEDS = ((), (1,), (1, 2), 51, [], "x", None, 51.0, True)


def types(m):
    return list(m.imp("enum.chart").XL_CHART_TYPE)


def kind_of(chart_type):
    name = chart_type.name
    if name.startswith("BUBBLE"):
        return BUBBLE
    return XY if name.startswith("XY_") else CATEGORY


def category_data(m, name="Series 1", values=(1, 2.5, 3), cats=("a", "b", "c"), **kw):
    cd = m.imp("chart.data").CategoryChartData(**kw)
    cd.categories = cats
    cd.add_series(name, values)
    return cd


def xy_data(m, bubble=False, name="Series 1", points=((1, 2, 3), (2, 4, 5))):
    data = m.imp("chart.data")
    cd = data.BubbleChartData() if bubble else data.XyChartData()
    s = cd.add_series(name)
    for x, y, size in points:
        if bubble:
            s.add_data_point(x, y, size)
        else:
            s.add_data_point(x, y)
    return cd


def data_for(m, kind, **kw):
    if kind == CATEGORY:
        return category_data(m, **kw)
    return xy_data(m, bubble=kind == BUBBLE, **kw)


def digest(blob):
    return [len(blob), hashlib.sha1(blob).hexdigest()]


def writer_class(m, name):
    return getattr(m.imp("chart.xmlwriter"), name)


@scenario
def scn_every_chart_type_disposition(m, out):
    xmlwriter = m.imp("chart.xmlwriter")
    members = types(m)
    m.record("count", len(members))
    for member in members:
        label = member.name
        cd = data_for(m, kind_of(member))
        m.attempt(
            label + " writer",
            lambda: type(xmlwriter.ChartXmlWriter(member, cd)).__name__,
        )
        m.attempt(label + " xml_bytes", lambda: digest(cd.xml_bytes(member)))
        wrong = data_for(m, CATEGORY if kind_of(member) != CATEGORY else XY)
        m.attempt(label + " wrong data", lambda: digest(wrong.xml_bytes(member)))
    cd = category_data(m)
    for seed in SEEDS:
        m.attempt(
            f"seed {seed!r}",
            lambda seed=seed: type(xmlwriter.ChartXmlWriter(seed, cd)).__name__,
        )
    m.attempt("no data", lambda: xmlwriter.ChartXmlWriter(members[0], None))
    m.attempt("one argument", lambda: xmlwriter.ChartXmlWriter(members[0]))
    m.attempt("three arguments", lambda: xmlwriter.ChartXmlWriter(1, 2, 3))
    m.attempt(
        "keywords",
        lambda: type(xmlwriter.ChartXmlWriter(chart_type=1, chart_data=cd)).__name__,
    )
    pie = next(t for t in members if t.name == "PIE")
    for label, exploded in (
        ("unsupported", "THREE_D_AREA"),
        ("also unsupported", "STOCK_HLC"),
    ):
        member = getattr(m.imp("enum.chart").XL_CHART_TYPE, exploded)
        m.attempt(label, lambda member=member: xmlwriter.ChartXmlWriter(member, cd))
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    before = [
        len(slide.shapes),
        sorted(str(p.partname) for p in prs.part.package.iter_parts()),
    ]
    m.attempt(
        "add_chart unsupported",
        lambda: slide.shapes.add_chart(member, 0, 0, 100, 100, cd),
    )
    after = [
        len(slide.shapes),
        sorted(str(p.partname) for p in prs.part.package.iter_parts()),
    ]
    m.record("unchanged", before == after)
    m.record("pie", type(xmlwriter.ChartXmlWriter(pie, cd)).__name__)


@scenario
def scn_writer_objects(m, out):
    xmlwriter = m.imp("chart.xmlwriter")
    names = sorted(n for n in dir(xmlwriter) if n.endswith("ChartXmlWriter"))
    m.record("names", names)
    for name in names:
        cls = getattr(xmlwriter, name, None)
        if isinstance(cls, type):
            m.record(
                name + " class",
                [k.__name__ for k in cls.__mro__],
            )
    base = xmlwriter._BaseChartXmlWriter
    import inspect

    m.attempt("base signature", lambda: str(inspect.signature(base.__init__)))
    m.attempt(
        "function signature", lambda: str(inspect.signature(xmlwriter.ChartXmlWriter))
    )
    cd = category_data(m)
    chart_type = m.imp("enum.chart").XL_CHART_TYPE.PIE
    w = xmlwriter.ChartXmlWriter(chart_type, cd)
    m.record(
        "attrs",
        [
            sorted(vars(w)),
            w._series_seq is not cd,
            type(w._series_seq).__name__,
            w._chart_data is cd,
            w._chart_type is chart_type,
            len(w._series_seq),
        ],
    )
    m.attempt("xml head", lambda: w.xml[:60])
    m.attempt("xml again", lambda: w.xml == w.xml)
    m.attempt("xml set", lambda: setattr(w, "xml", "x"))
    b = base(chart_type, cd)
    m.attempt("base xml", lambda: b.xml)
    m.attempt("base init no args", lambda: base())
    m.attempt("base init list", lambda: sorted(vars(base(7, [1, 2]))))
    m.attempt("base init generator", lambda: base(7, (i for i in range(3)))._series_seq)
    m.attempt("base init none", lambda: base(7, None))
    m.attempt("hash", lambda: hash(w) == hash(w))
    m.attempt("equal", lambda: w == xmlwriter.ChartXmlWriter(chart_type, cd))
    m.attempt("attribute set", lambda: setattr(w, "extra", 1))
    m.record("attr after", vars(w).get("extra"))

    class Mine(xmlwriter._PieChartXmlWriter):
        pass

    m.attempt("subclass", lambda: Mine(chart_type, cd).xml[:40])
    m.attempt("subclass guard", lambda: Mine(chart_type, cd)._series_seq is not None)


SHAPES = (
    "one",
    "three",
    "empty_cats",
    "dates",
    "numeric_cats",
    "levels2",
    "levels3",
    "numfmt",
    "escape",
    "unicode",
    "gaps",
    "zero_series",
    "fmt_amp",
    "floats",
)


def shaped(m, kind, shape):
    data = m.imp("chart.data")
    if kind != CATEGORY:
        pts = {
            "one": ((1, 2, 3), (2, 4, 5)),
            "three": ((1, 2, 3), (2, 4, 5), (3, 9, 1)),
            "escape": ((1, 2, 3),),
            "unicode": ((1, 2, 3),),
            "gaps": ((1, None, 3), (None, 2, None)),
            "floats": ((1e16, -0.0, float("inf")),),
        }.get(shape, ((1, 2, 3),))
        name = {"escape": NOTES, "unicode": "日本語"}.get(shape, "S")
        cd = xy_data(m, bubble=kind == BUBBLE, name=name, points=pts)
        if shape == "zero_series":
            cd = data.BubbleChartData() if kind == BUBBLE else data.XyChartData()
        if shape == "numfmt":
            cd = (data.BubbleChartData if kind == BUBBLE else data.XyChartData)(
                number_format="0.000"
            )
            s = cd.add_series("A", "0.0%")
            s.add_data_point(1, 2, 3) if kind == BUBBLE else s.add_data_point(1, 2)
        return cd
    cd = data.CategoryChartData(
        number_format="#,##0.0" if shape == "numfmt" else "General"
    )
    if shape in ("levels2", "levels3"):
        top = cd.add_category("North")
        if shape == "levels2":
            for q, months in (("Q1", ("Jan", "Feb")), ("Q2", ("Mar", "Apr"))):
                sub = top.add_sub_category(q)
                for month in months:
                    sub.add_sub_category(month)
        else:
            for region in ("N", "S"):
                r = top.add_sub_category(region)
                for q in ("Q1", "Q2"):
                    r.add_sub_category(q).add_sub_category("Jan")
        cd.add_series("S1", (1, 2, 3, 4))
        return cd
    cats = {
        "empty_cats": (),
        "dates": (dt.date(2016, 12, 27), dt.date(2016, 12, 28)),
        "numeric_cats": (1, 2.5, 3),
        "numfmt": (dt.date(2020, 1, 1), dt.date(2020, 2, 1)),
        "escape": (NOTES, "x&y", "<z>"),
        "unicode": ("Zażółć", "日本語", "😀"),
    }.get(shape, ("a", "b", "c"))
    cd.categories = cats
    if shape == "numfmt":
        cd.categories.number_format = r"mm\/dd\/yy"
    if shape == "zero_series":
        return cd
    values = {
        "gaps": (1, None, 3),
        "floats": (1e16, -0.0, float("nan")),
        "dates": (1, 2),
        "numfmt": (1, 2),
        "empty_cats": (),
    }.get(shape, (1, 2.5, 3)[: len(cats)] if cats else ())
    name = {"escape": NOTES, "unicode": "gęślą"}.get(shape, "S1")
    s = cd.add_series(name, values, "0.00%" if shape == "numfmt" else None)
    if shape == "numfmt":
        s.add_data_point(9.5, "0.0")
    if shape == "fmt_amp":
        cd = data.CategoryChartData(number_format="0&0")
        cd.categories = cats
        cd.add_series("S", values)
    return cd


@scenario
def scn_xml_bytes_golden(m, out):
    for member in types(m):
        try:
            m.imp("chart.xmlwriter").ChartXmlWriter(member, category_data(m))
        except NotImplementedError:
            continue
        kind = kind_of(member)
        for shape in SHAPES:
            if shape == "levels3" and kind != CATEGORY:
                continue
            cd = shaped(m, kind, shape)
            m.attempt(f"{member.name} {shape}", lambda: digest(cd.xml_bytes(member)))
    cd = shaped(m, CATEGORY, "one")
    chart_type = m.imp("enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED
    m.record("column text", cd.xml_bytes(chart_type).decode("utf-8"))


class Counting(int):
    def __format__(self, spec):
        return "FMT" + spec

    def __str__(self):
        return "STR"


class Surprise:
    def __init__(self, text):
        self.text = text

    def __format__(self, spec):
        return self.text

    def __str__(self):
        return "S" + self.text

    def __repr__(self):
        return "R" + self.text

    def __len__(self):
        return 1


class Name(str):
    def replace(self, *a):
        return "REPLACED"


@scenario
def scn_value_text_through_cpython(m, out):
    xlsx_free = m.imp("chart.data")
    kinds = [
        ("int subclass", Counting(5)),
        ("bool", True),
        ("float 1e16", 1e16),
        ("float -0.0", -0.0),
        ("float nan", float("nan")),
        ("float inf", float("inf")),
        ("float small", 1.5e-7),
        ("huge int", 10**200),
        ("negative", -7),
        ("decimal", decimal.Decimal("1.50")),
        ("decimal nan", decimal.Decimal("NaN")),
        ("str", "12<"),
        ("surprise", Surprise("<x/>")),
        ("tuple", (1, 2)),
        ("bytes", b"ab"),
        ("complex", 1 + 2j),
        ("date", dt.date(2020, 1, 2)),
        ("object", object),
    ]
    chart_type = m.imp("enum.chart").XL_CHART_TYPE.PIE
    for label, value in kinds:
        cd = xlsx_free.CategoryChartData()
        cd.categories = ["a"]
        cd.add_series("n", (value, None))
        m.attempt(label, lambda cd=cd: cd.xml_bytes(chart_type).decode("utf-8"))
    big = 10**5000
    for limit in (0, 4300, 100):
        if limit and not hasattr(sys, "set_int_max_str_digits"):
            continue
        old = (
            sys.get_int_max_str_digits()
            if hasattr(sys, "get_int_max_str_digits")
            else None
        )
        try:
            if old is not None:
                sys.set_int_max_str_digits(max(limit, 640) if limit else 0)
            cd = xlsx_free.CategoryChartData()
            cd.categories = ["a"]
            cd.add_series("n", (big,))
            m.attempt(f"huge at {limit}", lambda cd=cd: len(cd.xml_bytes(chart_type)))
        finally:
            if old is not None:
                sys.set_int_max_str_digits(old)
    for label, name in (
        ("str subclass name", Name("n&")),
        ("none name", None),
        ("int name", 5),
        ("tuple name", ("a", "b")),
        ("surrogate name", "x\ud800y"),
    ):
        cd = xlsx_free.CategoryChartData()
        cd.categories = ["a"]
        cd.add_series(name, (1,))
        m.attempt(label + " xml", lambda cd=cd: cd.xml_bytes(chart_type)[:0])
    for label, labels in (
        ("surrogate label", ["x\ud800y"]),
        ("str subclass label", [Name("c&")]),
        ("object label", [object]),
        ("none label", [None]),
    ):
        cd = xlsx_free.CategoryChartData()
        cd.categories = labels
        cd.add_series("n", (1,))
        m.attempt(label, lambda cd=cd: cd.xml_bytes(chart_type).decode("utf-8")[:0])
    cd = xlsx_free.CategoryChartData()
    cd.categories = ["a"]
    cd.add_series("x\ud800y", (1,))
    writer = m.imp("chart.xmlwriter").ChartXmlWriter(chart_type, cd)
    m.attempt("surrogate xml str", lambda: "\ud800" in writer.xml)
    m.attempt("surrogate xml_bytes", lambda: cd.xml_bytes(chart_type))
    m.attempt(
        "surrogate xml_bytes error",
        lambda: (lambda e: [type(e).__name__, e.start, e.end, e.reason])(
            _error(lambda: cd.xml_bytes(chart_type))
        ),
    )


def _error(fn):
    try:
        fn()
    except BaseException as error:
        return error
    raise AssertionError("no error")


class Tracer:
    """An object that logs every attribute read on it and the operators applied to its values."""

    def __init__(self, obj, kind, log):
        object.__setattr__(self, "_obj", obj)
        object.__setattr__(self, "_kind", kind)
        object.__setattr__(self, "_log", log)

    def __getattr__(self, name):
        kind, log = self._kind, self._log
        token = f"{kind}.{name}"
        log.append(token)
        value = getattr(self._obj, name)
        if token in ("chart_data.categories", "series.categories"):
            return Tracer(value, "categories", log)
        if token == "category.numeric_str_val":
            return lambda *a: TStr(value(*a), token, log)
        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, (int, float, str)):
            return typed(value, token, log)
        if isinstance(value, list) and token.startswith("series."):
            return TList(value, token, log)
        if token == "categories.levels":
            return TList(list(value), token, log)
        return value

    def __iter__(self):
        origin = {
            "chart_data": "chart_data",
            "categories": "series.categories",
        }.get(self._kind, self._kind)
        self._log.append("iter:" + origin)
        kind = {"chart_data": "series", "categories": "category"}[self._kind]
        return iter([Tracer(item, kind, self._log) for item in self._obj])

    def __getitem__(self, i):
        self._log.append(f"getitem:{self._kind}[{i}]")
        return Tracer(self._obj[i], "series", self._log)

    def __len__(self):
        self._log.append("len:" + self._kind)
        return len(self._obj)


def typed(value, origin, log):
    if isinstance(value, str):
        return TStr(value, origin, log)
    if isinstance(value, int):
        return TInt(value, origin, log)
    return TFloat(value, origin, log)


class TStr(str):
    def __new__(cls, s, origin, log):
        o = super().__new__(cls, s)
        o._o, o._l = origin, log
        return o

    def __format__(self, spec):
        self._l.append(f"fmt:{self._o}:{spec}")
        return str.__str__(self).__format__(spec)

    def __str__(self):
        self._l.append(f"str:{self._o}")
        return str.__str__(self)


class TInt(int):
    def __new__(cls, v, origin, log):
        o = super().__new__(cls, v)
        o._o, o._l = origin, log
        return o

    def __format__(self, spec):
        self._l.append(f"fmt:{self._o}:{spec}")
        return int(self).__format__(spec)


class TFloat(float):
    def __new__(cls, v, origin, log):
        o = super().__new__(cls, v)
        o._o, o._l = origin, log
        return o

    def __format__(self, spec):
        self._l.append(f"fmt:{self._o}:{spec}")
        return float(self).__format__(spec)


class TList(list):
    def __init__(self, items, origin, log):
        super().__init__(items)
        self._o, self._l = origin, log

    def __len__(self):
        self._l.append("len:" + self._o)
        return list.__len__(self)

    def __iter__(self):
        self._l.append("iter:" + self._o)
        items = []
        for v in list.__iter__(self):
            if isinstance(v, (int, float, str)) and not isinstance(v, bool):
                v = typed(v, "value", self._l)
            elif isinstance(v, list):
                v = TList(
                    [(i, TStr(n, "level.name", self._l)) for i, n in v],
                    "level",
                    self._l,
                )
            items.append(v)
        return iter(items)


class Source(list):
    """Chart data whose reads are logged."""

    def __init__(self, cd, log):
        super().__init__(cd)
        self._cd, self._log = cd, log

    def __iter__(self):
        return iter(Tracer(self._cd, "chart_data", self._log))

    def __getitem__(self, i):
        self._log.append(f"getitem:chart_data[{i}]")
        return Tracer(self._cd[i], "series", self._log)

    @property
    def categories(self):
        self._log.append("chart_data.categories")
        return Tracer(self._cd.categories, "categories", self._log)


TRACED = (
    ("COLUMN_CLUSTERED", CATEGORY),
    ("BAR_STACKED", CATEGORY),
    ("AREA", CATEGORY),
    ("LINE_MARKERS", CATEGORY),
    ("PIE_EXPLODED", CATEGORY),
    ("DOUGHNUT", CATEGORY),
    ("RADAR_FILLED", CATEGORY),
    ("XY_SCATTER_SMOOTH", XY),
    ("BUBBLE_THREE_D_EFFECT", BUBBLE),
)


@scenario
def scn_chart_source_read_trace(m, out):
    xmlwriter = m.imp("chart.xmlwriter")
    enum = m.imp("enum.chart").XL_CHART_TYPE
    for name, kind in TRACED:
        for shape in (
            "one",
            "dates",
            "levels2",
            "gaps",
            "zero_series",
            "numeric_cats",
            "escape",
        ):
            if kind != CATEGORY and shape in ("dates", "levels2", "numeric_cats"):
                continue
            cd = shaped(m, kind, shape)
            log = []
            src = Source(cd, log)
            writer = xmlwriter.ChartXmlWriter(getattr(enum, name), src)
            log.clear()
            m.attempt(f"{name} {shape}", lambda w=writer: len(w.xml))
            m.record(f"{name} {shape} trace", list(log))


@scenario
def scn_series_date_epoch_reads(m, out):
    """The inherited helper reads the writer after looking up each category's method."""
    data = category_data(
        m, values=(1, 2), cats=(dt.date(2020, 1, 1), dt.date(2020, 1, 2))
    )
    trace = []

    class Category:
        def __init__(self, value):
            self.value = value

        @property
        def numeric_str_val(self):
            trace.append(("lookup", self.value.label.day))
            return self.convert

        def convert(self, epoch):
            trace.append(("convert", epoch))
            return self.value.numeric_str_val(epoch)

    class Categories:
        def __getattr__(self, name):
            return getattr(data.categories, name)

        def __iter__(self):
            return (Category(category) for category in data.categories)

    class Series:
        categories = Categories()

        def __getattr__(self, name):
            return getattr(data[0], name)

    class Writer(writer_class(m, "_CategorySeriesXmlWriter")):
        def __getattribute__(self, name):
            if name == "_date_1904":
                epoch = next(epochs)
                trace.append(("epoch", epoch))
                return epoch
            return super().__getattribute__(name)

    for member in ("cat_xml", "cat"):
        trace.clear()
        epochs = iter((False, True))
        value = getattr(Writer(Series()), member)
        if member == "cat_xml":
            m.record(member, value)
        else:
            m.record(member, [node.text for node in value.xpath(".//c:pt/c:v")])
        m.record(member + " callback order", list(trace))


@scenario
def scn_chart_series_writer_lifetime(m, out):
    """Track only the constructed writer local across iteration, replacement and exit."""
    xmlwriter = m.imp("chart.xmlwriter")
    data_class = m.imp("chart.data").CategoryChartData
    chart_type = m.imp("enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED
    original = xmlwriter._CategorySeriesXmlWriter

    for route in ("xml", "add_chart"):
        for fail in (False, True):
            refs = []
            trace = []

            def alive():
                return tuple(ref() is not None for ref in refs)

            class Data(data_class):
                def __iter__(self):
                    for series in super().__iter__():
                        if refs and len(refs) == 1:
                            trace.append(("next series", alive()))
                        yield series
                    if refs and trace[-1][0] == "read tx":
                        trace.append(("exhaustion", alive()))

                @property
                def categories(self):
                    if trace and trace[-1][0] == "exhaustion":
                        trace.append(("axis", alive()))
                    return super().categories

                @categories.setter
                def categories(self, value):
                    data_class.categories.fset(self, value)

            class Writer(original):
                def __init__(self, series):
                    trace.append(("construct", alive()))
                    if refs and fail:
                        raise RuntimeError("deliberate second writer error")
                    super().__init__(series)
                    refs.append(weakref.ref(self))

                @property
                def tx_xml(self):
                    trace.append(("read tx", alive()))
                    return super().tx_xml

            data = Data()
            data.categories = ["Category"]
            data.add_series("First", (2,))
            data.add_series("Second", (5,))
            prs = m.root.Presentation()
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            label = f"{route}, second constructor raises={fail}"
            xmlwriter._CategorySeriesXmlWriter = Writer
            try:
                if route == "xml":
                    m.attempt(
                        label, lambda: xmlwriter.ChartXmlWriter(chart_type, data).xml
                    )
                else:
                    m.attempt(
                        label,
                        lambda: (
                            slide.shapes.add_chart(
                                chart_type, 0, 0, 914400, 914400, data
                            )
                            .chart._chartSpace.xpath(".//c:ser/c:tx//c:v")[1]
                            .text
                        ),
                    )
            finally:
                xmlwriter._CategorySeriesXmlWriter = original
            m.record(label + " transcript", [*trace, ("returned to caller", alive())])
            m.record(label + " shape count", len(slide.shapes))


def chart_callback_reentry(m, route, headroom):
    """Use Python frames as padding so even the normal limit needs few native entries."""
    xmlwriter = m.imp("chart.xmlwriter")
    chart_type = m.imp("enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED
    original = xmlwriter._CategorySeriesXmlWriter
    visits = []

    if route == "chart":
        data = category_data(m)
        writer = xmlwriter.ChartXmlWriter(chart_type, data)

        class Writer(original):
            @property
            def tx_xml(self):
                visits.append("tx_xml")
                if headroom is None and len(visits) == 3:
                    return super().tx_xml
                writer.xml  # noqa: B018
                return super().tx_xml

        xmlwriter._CategorySeriesXmlWriter = Writer

        def render():
            return writer.xml

    else:
        data = category_data(m, values=(1,), cats=(dt.date(2020, 1, 1),))

        class Writer(original):
            def __getattribute__(self, name):
                if name == "_date_1904":
                    visits.append(name)
                    if headroom is not None or len(visits) < 3:
                        self.cat_xml  # noqa: B018
                return super().__getattribute__(name)

        writer = Writer(data[0])

        def render():
            return writer.cat_xml

    def pad(n):
        if n:
            return pad(n - 1)
        return render()

    depth = 0
    frame = sys._getframe()
    while frame is not None:
        depth += 1
        frame = frame.f_back
    padding = 0 if headroom is None else sys.getrecursionlimit() - depth - headroom
    assert padding >= 0
    try:
        value = pad(padding)
    except RecursionError:
        return "RecursionError", visits
    else:
        return digest(value.encode()), visits
    finally:
        xmlwriter._CategorySeriesXmlWriter = original


@scenario
def scn_chart_callback_recursion_budget(m, out):
    incoming = sys.getrecursionlimit()
    checks = []
    try:
        for limit in (incoming, 64):
            sys.setrecursionlimit(limit)
            for route in ("chart", "category helper"):
                for headroom in (None, 17, 26):
                    outcome, visits = chart_callback_reentry(m, route, headroom)
                    m.record(
                        f"{limit}, {route}, headroom={headroom}",
                        (outcome, visits),
                    )
                    checks.append((headroom, outcome, visits))
    finally:
        sys.setrecursionlimit(incoming)
    for headroom, outcome, visits in checks:
        if headroom is None:
            assert outcome != "RecursionError" and len(visits) == 3
        else:
            assert outcome == "RecursionError" and visits


@scenario
def scn_chart_data_subclass_overrides(m, out):
    data = m.imp("chart.data")
    enum = m.imp("enum.chart").XL_CHART_TYPE
    log = []

    class Mine(data.CategoryChartData):
        @property
        def categories(self):
            log.append("categories")
            return super().categories

        @categories.setter
        def categories(self, value):
            data.CategoryChartData.categories.fset(self, value)

        def __iter__(self):
            log.append("iter")
            return super().__iter__()

        def __getitem__(self, i):
            log.append(f"getitem {i}")
            return super().__getitem__(i)

        def __len__(self):
            log.append("len")
            return super().__len__()

    cd = Mine()
    cd.categories = ["a", "b"]
    cd.add_series("S", (1, 2))
    log.clear()
    for name in ("COLUMN_CLUSTERED", "PIE", "LINE", "XY_SCATTER"):
        m.attempt(name, lambda name=name: len(cd.xml_bytes(getattr(enum, name))))
        m.record(name + " log", list(log))
        log.clear()


class EncodeRaises(str):
    def encode(self, *args, **kwargs):
        raise RuntimeError("unexpected encode")


class EncodeLies(str):
    def encode(self, *args, **kwargs):
        return b"OTHER"


def pie_writer(m, name="n", value=1, label="a", data_class=None):
    data = m.imp("chart.data")
    cd = (data_class or data.CategoryChartData)()
    cd.categories = [label]
    cd.add_series(name, (value,))
    chart_type = m.imp("enum.chart").XL_CHART_TYPE.PIE
    return m.imp("chart.xmlwriter").ChartXmlWriter(chart_type, cd), cd, chart_type


@scenario
def scn_formatted_text_is_not_encoded_by_its_class(m, out):
    for label, kind, text in (
        ("encode raises", EncodeRaises, "123"),
        ("encode lies", EncodeLies, "123"),
        ("encode raises surrogate", EncodeRaises, "1\ud800"),
    ):

        class Value:
            def __format__(self, spec, kind=kind, text=text):
                return kind(text)

        writer, cd, chart_type = pie_writer(m, value=Value())
        m.attempt(
            label + " xml", lambda: digest(writer.xml.encode("utf-8", "surrogatepass"))
        )
        m.attempt(label + " xml_bytes", lambda: digest(cd.xml_bytes(chart_type)))
    writer, cd, chart_type = pie_writer(
        m, name=EncodeRaises("S"), label=EncodeLies("c")
    )
    m.attempt("name and label", lambda: writer.xml)


@scenario
def scn_escaped_str_subclass_is_formatted(m, out):
    data = m.imp("chart.data")
    log = []

    class Name(str):
        def replace(self, *args):
            return self

        def __format__(self, spec):
            log.append("format " + str.__str__(self))
            return "FORMATTED"

    class Ref(str):
        def __format__(self, spec):
            log.append("format ref")
            return str.__str__(self)

    class RefData(data.CategoryChartData):
        def series_name_ref(self, series):
            return Ref(super().series_name_ref(series))

    class Label:
        def __str__(self):
            return Name("LABEL")

    class Odd:
        def replace(self, *args):
            return self

        def __format__(self, spec):
            log.append("format odd")
            return "ODD"

    class OddName(str):
        def replace(self, *args):
            return Odd()

    for case, kwargs in (
        ("name", {"name": Name("ORIGINAL")}),
        ("name after ref", {"name": Name("ORIGINAL"), "data_class": RefData}),
        ("label", {"label": Label()}),
        ("non-str escape result", {"name": OddName("x")}),
    ):
        writer = pie_writer(m, **kwargs)[0]
        log.clear()
        m.attempt(case, lambda: writer.xml)
        m.record(case + " log", list(log))


def raised_with_context(fn):
    try:
        fn()
    except BaseException as error:
        context = error.__context__
        return [
            type(error).__name__,
            str(error),
            None if context is None else [type(context).__name__, str(context)],
        ]
    return "no error"


@scenario
def scn_writer_lookup_errors(m, out):
    xmlwriter = m.imp("chart.xmlwriter")
    cd = category_data(m)

    class Key(KeyError):
        pass

    for error in (KeyError, Key, RuntimeError, ValueError, TypeError):

        class BadHash:
            def __hash__(self, error=error):
                raise error("hash")

            def __str__(self):
                return "H"

        class BadEq:
            def __hash__(self):
                return 51

            def __eq__(self, other, error=error):
                raise error("eq")

            def __str__(self):
                return "E"

        for label, operand in (("hash", BadHash()), ("eq", BadEq())):
            m.record(
                f"{label} {error.__name__}",
                raised_with_context(lambda: xmlwriter.ChartXmlWriter(operand, cd)),
            )

    class BadStr:
        def __hash__(self):
            raise KeyError("hash")

        def __str__(self):
            raise ValueError("no str")

    m.record(
        "str raises in the handler",
        raised_with_context(lambda: xmlwriter.ChartXmlWriter(BadStr(), cd)),
    )
    m.record(
        "unknown",
        raised_with_context(lambda: xmlwriter.ChartXmlWriter("x", cd)),
    )

    class DataKeyError:
        def __iter__(self):
            raise KeyError("from the writer class")

    m.record(
        "KeyError from the writer construction",
        raised_with_context(lambda: xmlwriter.ChartXmlWriter(51, DataKeyError())),
    )
