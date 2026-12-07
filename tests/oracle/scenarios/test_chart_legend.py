"""`pptx.chart.legend.Legend`.

Probes of python-pptx 1.0.2 (CPython 3.13, 2026-11-22 and 2026-11-26) behind the scenarios:
  `include_in_layout` is not inverted; `position = RIGHT` writes a bare `<c:legendPos/>`, and
  `value == RIGHT` is asked before the enum is; `horz_offset = v` adds `c:layout` first and then
  asks `v == 0.0`, so `Fraction(0)`, `Decimal("0.0")` and `0j` remove the manual layout while
  `Fraction(1, 2)` raises `TypeError` with the layout already rewritten.
"""

# Closures are called inside their own iteration.
# ruff: noqa: B023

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

EDGE = (
    '<c:layout><c:manualLayout><c:xMode val="edge"/><c:x val="0.1"/><c:y val="3"/>'
    "</c:manualLayout></c:layout>"
)


def legend(m, inner=""):
    return parse_c(m, f"<c:legend {{ns}}>{inner}</c:legend>")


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
        return Spy(self._log, f"{self._name}()", self._answers)


class Zeroish:
    """`== 0.0` is logged with the element as it is then, and answers `answer` or raises."""

    def __init__(self, log, answer, el):
        self.log, self.answer, self.el = log, answer, el

    def __eq__(self, other):
        self.log.append([repr(other), xml(self.el)])
        if self.answer is None:
            raise RuntimeError("no comparison")
        return self.answer

    __hash__ = object.__hash__

    def __repr__(self):
        return "Zeroish()"


@scenario
def scn_legend_props(m, out):
    mod = m.imp("chart.legend")
    where = m.imp("enum.chart").XL_LEGEND_POSITION
    Legend = mod.Legend

    el = legend(m)
    leg = Legend(el)
    m.record("type", [type(leg).__name__, leg._element is el, sorted(vars(leg))])
    m.relate("two proxies", leg, Legend(el))
    m.relate("same proxy", leg, leg)
    m.record("keyword", Legend(legend_elm=el)._element is el)
    m.record("any element", Legend(1)._element)
    m.attempt("no args", lambda: Legend())
    m.attempt("two args", lambda: Legend(el, el))
    m.attempt("wrong keyword", lambda: Legend(legend=el))
    m.record(
        "defaults",
        [leg.horz_offset, leg.include_in_layout, leg.position, xml(el)],
    )

    el = legend(m, '<c:legendPos val="b"/><c:overlay val="1"/>')
    leg = Legend(el)
    font = leg.font
    m.record(
        "font", [type(font).__name__, font is leg.font, sorted(vars(leg)), xml(el)]
    )
    m.record("fresh font", Legend(el).font is font)
    font.size = 127000
    m.record("size", xml(el))
    m.attempt("font assign", setattr, leg, "font", font)
    m.attempt("font delete", delattr, leg, "font")

    # horz_offset
    class F(float):
        pass

    values = (
        0.25,
        0,
        0.0,
        -0.0,
        -0.5,
        1,
        2,
        -1.5,
        True,
        False,
        "x",
        "0",
        None,
        float("nan"),
        float("inf"),
        10**30,
        10**400,
        F(0.5),
        F(0),
        Fraction(1, 2),
        Decimal("0.5"),
        1j,
        [],
        where.BOTTOM,
    )
    for state, inner in (("edge", EDGE), ("bare", '<c:overlay val="0"/>')):
        for i, value in enumerate(values):
            el = legend(m, inner)
            leg = Legend(el)
            m.attempt(f"horz {state}[{i}] =", setattr, leg, "horz_offset", value)
            m.record(f"horz {state}[{i}] xml", xml(el))
            m.attempt(f"horz {state}[{i}] read", lambda: leg.horz_offset)
    m.attempt("horz delete", delattr, Legend(legend(m)), "horz_offset")
    for text in (
        "<c:layout/>",
        "<c:layout><c:manualLayout/></c:layout>",
        '<c:layout><c:manualLayout><c:x val="0.1"/></c:manualLayout></c:layout>',
        "<c:layout><c:manualLayout><c:xMode/></c:manualLayout></c:layout>",
        '<c:layout><c:manualLayout><c:xMode/><c:x val="0.1"/></c:manualLayout></c:layout>',
        (
            '<c:layout><c:manualLayout><c:xMode val="factor"/><c:x val="-2"/></c:manualLayout>'
            "</c:layout>"
        ),
        (
            '<c:layout><c:manualLayout><c:xMode val="edge"/><c:x val="0.1"/></c:manualLayout>'
            "</c:layout>"
        ),
        (
            '<c:layout><c:manualLayout><c:xMode val="odd"/><c:x val="0.1"/></c:manualLayout>'
            "</c:layout>"
        ),
        '<c:layout><c:manualLayout><c:xMode/><c:x val="q"/></c:manualLayout></c:layout>',
        "<c:layout><c:manualLayout><c:xMode/><c:x/></c:manualLayout></c:layout>",
    ):
        el = legend(m, text)
        m.attempt(f"horz read {text}", lambda el=el: Legend(el).horz_offset)
        m.record(f"horz read leaves {text}", xml(el))

    # include_in_layout
    for i, value in enumerate((True, False, None, 1, 0, "x", "", [], [0], 0.0)):
        el = legend(m, '<c:legendPos val="b"/><c:txPr/>')
        leg = Legend(el)
        leg.include_in_layout = False
        m.attempt(f"include[{i}] =", setattr, leg, "include_in_layout", value)
        m.record(f"include[{i}]", [xml(el), leg.include_in_layout])
        el = legend(m)
        m.attempt(
            f"include[{i}] on empty", setattr, Legend(el), "include_in_layout", value
        )
        m.record(f"include[{i}] empty xml", xml(el))

    log = []

    class Truth:
        def __init__(self, answer, el):
            self.answer, self.el = answer, el

        def __bool__(self):
            log.append(xml(self.el))
            if self.answer is None:
                raise RuntimeError("no truth")
            return self.answer

    el = legend(m)
    Legend(el).include_in_layout = Truth(False, el)
    m.record("truth first", [log, xml(el)])
    el = legend(m)
    m.attempt("truth raises", setattr, Legend(el), "include_in_layout", Truth(None, el))
    m.record("truth raised", xml(el))
    for text in ("", ' val="0"', ' val="1"', ' val="true"', ' val="false"', ' val="q"'):
        el = legend(m, f"<c:overlay{text}/>")
        m.attempt(f"include read{text}", lambda el=el: Legend(el).include_in_layout)
    m.attempt("include delete", delattr, Legend(legend(m)), "include_in_layout")

    # position
    class AlwaysEqual:
        def __eq__(self, other):
            return True

        __hash__ = object.__hash__

    for i, value in enumerate(
        (
            *where,
            -4107,
            -4152,
            2,
            True,
            -4152.0,
            Fraction(-4152),
            Decimal(-4107),
            None,
            "b",
            7,
            "",
            [],
            AlwaysEqual(),
            m.imp("enum.chart").XL_DATA_LABEL_POSITION.CENTER,
        )
    ):
        for state, inner in (
            ("old", '<c:legendPos val="t"/><c:overlay val="1"/>'),
            ("new", '<c:overlay val="1"/>'),
        ):
            el = legend(m, inner)
            leg = Legend(el)
            m.attempt(f"position {state}[{i}] =", setattr, leg, "position", value)
            m.record(f"position {state}[{i}] xml", xml(el))
            m.attempt(f"position {state}[{i}] read", lambda: leg.position)
    el = legend(m)
    leg = Legend(el)
    leg.position = position = where.LEFT
    leg.position = where.TOP
    m.record("again", [position, leg.position, xml(el)])
    for text in ("<c:legendPos/>", '<c:legendPos val="zz"/>', '<c:legendPos val=""/>'):
        el = legend(m, text)
        m.attempt(f"position read {text}", lambda el=el: Legend(el).position)
    m.attempt("position delete", delattr, Legend(legend(m)), "position")

    # a stand-in element sees upstream's own statements
    for name in ("font", "horz_offset", "include_in_layout", "position"):
        for key, answers in (("present", {"val": "v"}), ("absent", {name: None})):
            if key == "absent":
                answers = {"overlay": None, "legendPos": None}
            log = []
            m.attempt(
                f"spy read {name} {key}",
                lambda answers=answers, name=name, log=log: (
                    type(getattr(Legend(Spy(log, answers=answers)), name)).__name__
                ),
            )
            m.record(f"spy read {name} {key} log", log)
        m.attempt(f"None read {name}", getattr, Legend(None), name)
        if name == "font":
            continue
        for value in (0.5, None):
            log = []
            m.attempt(
                f"spy write {name} {value}", setattr, Legend(Spy(log)), name, value
            )
            m.record(f"spy write {name} {value} log", log)
        m.attempt(f"None write {name}", setattr, Legend(None), name, 1)

    # in a chart, saved and reopened
    embedded_workbooks(m)
    prs, c = chart(m, "LINE", cats=3, series=2)
    chart_el = c._chartSpace.xpath("c:chart")[0]
    chart_el.has_legend = True
    leg = Legend(chart_el.legend)
    leg.horz_offset = -0.25
    leg.include_in_layout = False
    leg.position = where.BOTTOM
    leg.font.bold = True
    m.attempt("chart failure", setattr, leg, "position", "bottom")
    m.record("chart xml", xml(chart_el.legend))
    leg.position = where.TOP
    prs = reopen(m, prs, out, "legend")
    leg = Legend(prs.slides[0].shapes[0].chart._chartSpace.xpath(".//c:legend")[0])
    m.record(
        "reopened",
        [leg.horz_offset, leg.include_in_layout, leg.position, leg.font.bold],
    )

    # the behave deck's own legends
    deck = m.root.Presentation(m.fixture("cht-legend-props.pptx"))
    for n, slide in enumerate(deck.slides):
        for i, el in enumerate(slide.shapes[0].chart._chartSpace.xpath(".//c:legend")):
            leg = Legend(el)
            m.record(
                f"deck {n}.{i}", [leg.horz_offset, leg.include_in_layout, leg.position]
            )


@scenario
def scn_legend_horz_offset_comparison(m, out):
    Legend = m.imp("chart.legend").Legend

    for name, value in (
        ("int 0", 0),
        ("Fraction(0)", Fraction(0)),
        ("Decimal(0)", Decimal(0)),
        ('Decimal("0.0")', Decimal("0.0")),
        ('Decimal("-0")', Decimal("-0")),
        ("0j", 0j),
    ):
        for state, inner in (("edge", EDGE), ("bare", "")):
            el = legend(m, inner)
            leg = Legend(el)
            leg.horz_offset = 0.5
            m.record(f"{name} {state} first", xml(el))
            m.attempt(f"{name} {state} =", setattr, leg, "horz_offset", value)
            m.record(f"{name} {state} xml", [xml(el), leg.horz_offset])

    for name, answer in (
        ("yes", True),
        ("no", False),
        ("truthy", "y"),
        ("raises", None),
    ):
        for state, inner in (("edge", EDGE), ("bare", "")):
            el = legend(m, inner)
            log = []
            m.attempt(
                f"{name} {state} =",
                setattr,
                Legend(el),
                "horz_offset",
                Zeroish(log, answer, el),
            )
            m.record(f"{name} {state} xml", [log, xml(el)])


@scenario
def scn_legend_other_elements_and_reads(m, out):
    Legend = m.imp("chart.legend").Legend
    where = m.imp("enum.chart").XL_LEGEND_POSITION
    members = ("font", "horz_offset", "include_in_layout", "position")
    writes = (
        ("horz_offset", 0.5),
        ("horz_offset", 0),
        ("include_in_layout", True),
        ("include_in_layout", None),
        ("position", where.TOP),
    )
    for kind, text in (
        ("dLbls", '<c:dLbls {ns}><c:showVal val="1"/></c:dLbls>'),
        ("dLbl", '<c:dLbl {ns}><c:idx val="1"/></c:dLbl>'),
        ("valAx", "<c:valAx {ns}/>"),
        ("title", "<c:title {ns}><c:layout/></c:title>"),
        ("layout", "<c:layout {ns}><c:manualLayout/></c:layout>"),
        ("chart", "<c:chart {ns}/>"),
        ("plotArea", "<c:plotArea {ns}/>"),
        ("rich", "<c:rich {ns}><a:bodyPr/><a:p/></c:rich>"),
    ):
        for name in members:
            el = parse_c(m, text)
            m.attempt(
                f"over {kind} read {name}",
                lambda el=el, name=name: shown(getattr(Legend(el), name)),
            )
            m.record(f"over {kind} read {name} xml", xml(el))
        for name, value in writes:
            el = parse_c(m, text)
            m.attempt(f"over {kind} {name}={value!s}", setattr, Legend(el), name, value)
            m.record(f"over {kind} {name}={value!s} xml", xml(el))
            if name == "horz_offset":
                m.attempt(f"over {kind} {name}={value!s} after", lambda: el.horz_offset)

    # `self` is read as often as upstream reads it
    log = []
    for name, value in (*((n, ()) for n in members), *((n, (v,)) for n, v in writes)):
        els = [legend(m, EDGE) for _ in range(3)]
        queue = list(els)

        class Watched(Legend):
            def __getattribute__(self, attr, queue=queue):
                if not attr.startswith("__"):
                    log.append(attr)
                    if attr == "_element":
                        return queue.pop(0) if len(queue) > 1 else queue[0]
                return super().__getattribute__(attr)

        subject = Watched(els[0])
        label = f"self {name} {'write ' + str(value[0]) if value else 'read'}"
        del log[:]
        if value:
            m.attempt(label, setattr, subject, name, value[0])
        else:
            m.attempt(label, lambda s=subject, n=name: shown(getattr(s, n)))
        m.record(f"{label} reads", [list(log), [xml(e) for e in els]])


def shown(value):
    return (
        value
        if value is None or isinstance(value, (str, int, float))
        else type(value).__name__
    )


@scenario
def scn_legend_calls_user_methods_as_upstream(m, out):
    Legend = m.imp("chart.legend").Legend
    log = []

    def loud(kind):
        names = ["__str__", "__repr__", "__eq__", "__bool__", "__len__", "__format__"]
        names += ["__float__", "__int__", "__index__", "__hash__"]
        body = {}
        for name in names:
            if not hasattr(kind, name):
                continue

            def call(self, *args, name=name):
                log.append(name)
                return getattr(kind, name)(self, *args)

            body[name] = call
        return type(f"Loud_{kind.__name__}", (kind,), body)

    class Halved(float):
        def __float__(self):
            log.append("__float__")
            return float.__mul__(self, 0.5)

    class Obj:
        def __init__(self, equal=()):
            self.equal = equal

        def __eq__(self, other):
            log.append(f"__eq__({other!r})")
            return any(other == e for e in self.equal)

        def __hash__(self):
            log.append("__hash__")
            return 1

        def __repr__(self):
            log.append("__repr__")
            return "Obj()"

        def __str__(self):
            log.append("__str__")
            return "obj"

        def __bool__(self):
            log.append("__bool__")
            return False

        def __float__(self):
            log.append("__float__")
            return 0.5

    values = (
        ("str", lambda: loud(str)("b")),
        ("int 0", lambda: loud(int)(0)),
        ("int 1", lambda: loud(int)(1)),
        ("int -4107", lambda: loud(int)(-4107)),
        ("int -4152", lambda: loud(int)(-4152)),
        ("float 0.25", lambda: loud(float)(0.25)),
        ("halved", lambda: Halved(0.5)),
        ("object", Obj),
        ("object == 0.0", lambda: Obj((0.0,))),
        ("object == BOTTOM", lambda: Obj((-4107,))),
        ("Decimal", lambda: Decimal("0.25")),
        ("tuple", lambda: (1, 2)),
        ("bytes", lambda: b"b"),
    )
    for prop in ("horz_offset", "include_in_layout", "position"):
        for name, make in values:
            el = legend(m, '<c:legendPos val="t"/>')
            value = make()
            del log[:]
            m.attempt(f"{prop} {name}", setattr, Legend(el), prop, value)
            m.record(f"{prop} {name} calls", [list(log), xml(el)])

    class Failing(int):
        def __str__(self):
            raise RuntimeError("str")

        __repr__ = __str__

    for prop, value in (
        ("horz_offset", Failing(1)),
        ("include_in_layout", Failing(1)),
        ("position", Failing(-4107)),
    ):
        el = legend(m)
        m.attempt(f"{prop} failing text", setattr, Legend(el), prop, value)
        m.record(f"{prop} failing text xml", xml(el))

    for prop in ("horz_offset", "position"):
        el = legend(m, '<c:legendPos val="t"/>')

        class Removes:
            def __init__(self, el):
                self.el, self.held = el, None

            def __eq__(self, other):
                if self.held is None:
                    tag = "layout" if isinstance(other, float) else "legendPos"
                    self.held = self.el.xpath(f"c:{tag}")[0]
                    self.el.remove(self.held)
                return False if isinstance(other, float) else other == -4107

            def __hash__(self):
                return hash(-4107)

            def __float__(self):
                return 0.5

        value = Removes(el)
        m.attempt(f"{prop} value removes", setattr, Legend(el), prop, value)
        m.record(
            f"{prop} value removes xml",
            [xml(el), None if value.held is None else xml(value.held)],
        )
        el = legend(m)

        class RemovesOk(float):
            held = None

            def __eq__(self, other, el=el):
                self.held = el.xpath("c:layout")[0]
                el.remove(self.held)
                return False

            __hash__ = float.__hash__

        if prop == "horz_offset":
            value = RemovesOk(0.5)
            m.attempt("horz_offset float removes", setattr, Legend(el), prop, value)
            m.record("horz_offset float removes xml", [xml(el), xml(value.held)])


@scenario
def scn_legend_upstream_inputs(m, out):
    """Every input of the `DescribeLegend` fixtures of python-pptx's unit tests."""
    mod = m.imp("chart.legend")
    where = m.imp("enum.chart").XL_LEGEND_POSITION

    def manual(inner=""):
        return f"<c:layout><c:manualLayout>{inner}</c:manualLayout></c:layout>"

    for inner in (
        "",
        "<c:layout/>",
        manual(),
        manual("<c:xMode/>"),
        manual('<c:xMode val="edge"/>'),
        manual('<c:xMode val="factor"/>'),
        manual('<c:xMode/><c:x val="0.42"/>'),
        manual('<c:xMode val="factor"/><c:x val="0.42"/>'),
        "<c:overlay/>",
        '<c:overlay val="0"/>',
        '<c:overlay val="1"/>',
        "<c:legendPos/>",
        '<c:legendPos val="r"/>',
        '<c:legendPos val="b"/>',
    ):
        leg = mod.Legend(legend(m, inner))
        m.record(
            f"read {inner}", [leg.horz_offset, leg.include_in_layout, leg.position]
        )
        for name, value in (
            ("horz_offset", 0.42),
            ("horz_offset", -0.42),
            ("horz_offset", -0.1),
            ("horz_offset", 0.2),
            ("horz_offset", 0),
            ("include_in_layout", True),
            ("include_in_layout", False),
            ("include_in_layout", None),
            ("position", where.BOTTOM),
            ("position", where.RIGHT),
            ("position", where.TOP),
            ("position", where.CORNER),
        ):
            el = legend(m, inner)
            setattr(mod.Legend(el), name, value)
            m.record(f"{name}={value!s} over {inner}", xml(el))
        el = legend(m, inner)
        m.record(f"font over {inner}", [type(mod.Legend(el).font).__name__, xml(el)])


@scenario
def scn_legend_follows_replaced_methods_and_asks_what_upstream_asks(m, out):
    Legend = m.imp("chart.legend").Legend
    where = m.imp("enum.chart").XL_LEGEND_POSITION
    log = []

    def replaced(el, name, answer):
        original = getattr(el, name)

        def stand_in(*args):
            log.append(f"{name}({len(args)})")
            if answer == "raise":
                raise RuntimeError(f"replacement {name}")
            return original(*args)

        setattr(el, name, stand_in)

    actions = (
        ("offset", lambda p: p.horz_offset),
        ("offset 0.5", lambda p: setattr(p, "horz_offset", 0.5)),
        ("offset 0", lambda p: setattr(p, "horz_offset", 0)),
        ("include", lambda p: p.include_in_layout),
        ("include =", lambda p: setattr(p, "include_in_layout", True)),
        ("include None", lambda p: setattr(p, "include_in_layout", None)),
        ("position", lambda p: p.position),
        ("position =", lambda p: setattr(p, "position", where.TOP)),
        ("font", lambda p: p.font.bold),
    )
    for target, names in (
        (
            "legend",
            (
                "get_or_add_layout",
                "get_or_add_overlay",
                "_remove_overlay",
                "get_or_add_legendPos",
            ),
        ),
        ("layout", ("get_or_add_manualLayout", "_remove_manualLayout")),
    ):
        for name in names:
            for answer in ("same", "raise"):
                for action_name, action in actions:
                    el = legend(m, '<c:layout/><c:overlay val="0"/>')
                    held = el if target == "legend" else el.xpath("c:layout")[0]
                    replaced(held, name, answer)
                    del log[:]
                    label = f"{target} {name} {answer} {action_name}"
                    m.attempt(label, action, Legend(el))
                    m.record(f"{label} calls", [list(log), xml(el)])

    class Meta(type):
        def __str__(cls):
            log.append("type str")
            return "<a type>"

    class Value(metaclass=Meta):
        def __buffer__(self, flags):
            log.append("buffer")
            return memoryview(b"1")

        def __eq__(self, other):
            return False

        __hash__ = object.__hash__

        def __repr__(self):
            log.append("repr")
            return "Value()"

    surrogate = chr(0xD800)
    for prop in ("horz_offset", "position"):
        for name, make in (("value", Value), ("surrogate", lambda: surrogate)):
            el = legend(m)
            del log[:]
            m.attempt(f"{prop} {name}", setattr, Legend(el), prop, make())
            m.record(f"{prop} {name} calls", [list(log), xml(el)])
