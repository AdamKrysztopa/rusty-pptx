"""`pptx.chart.axis`: the axes, their titles, tick labels and gridlines.

Probes of python-pptx 1.0.2 (CPython 3.13, T28a plan section 2) behind the scenarios: a setter
removes or creates its element before it converts the value, so a refused value leaves the
removed or bare element; `visible` creates `c:delete` and only then asks `not value`; `crosses`
and `crosses_at` work on the crossing axis; `offset` is refused on every axis but `c:catAx`, and
its getter raises `AttributeError` on a `c:valAx`.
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

AXES = ("catAx", "dateAx", "valAx")
BASE_MEMBERS = (
    "has_major_gridlines",
    "has_minor_gridlines",
    "has_title",
    "major_tick_mark",
    "maximum_scale",
    "minimum_scale",
    "minor_tick_mark",
    "reverse_order",
    "tick_label_position",
    "visible",
)
VALUE_MEMBERS = ("crosses", "crosses_at", "major_unit", "minor_unit")
LABEL_MEMBERS = ("number_format", "number_format_is_linked", "offset")


def el(m, tag, inner="<c:scaling/>"):
    return parse_c(m, f"<c:{tag} {{ns}}>{inner}</c:{tag}>")


def plot(m, cat="", val="", cat_tag="catAx"):
    """A plot area with a category axis crossing a value axis: `(plotArea, cat, val)`."""
    area = parse_c(
        m,
        f"<c:plotArea {{ns}}><c:{cat_tag}><c:axId val='1'/><c:scaling/>"
        f"<c:crossAx val='2'/>{cat}</c:{cat_tag}><c:valAx><c:axId val='2'/><c:scaling/>"
        f"<c:crossAx val='1'/>{val}</c:valAx></c:plotArea>",
    )
    return area, area[0], area[1]


def cls(m, tag):
    mod = m.imp("chart.axis")
    return {"catAx": mod.CategoryAxis, "dateAx": mod.DateAxis}.get(tag, mod.ValueAxis)


def shown(value):
    return (
        value
        if value is None or isinstance(value, (str, int, float))
        else type(value).__name__
    )


def read(m, label, obj, name):
    m.attempt(label, lambda: shown(getattr(obj, name)))


def number_values():
    class F(float):
        pass

    class I(int):
        pass

    return (
        10,
        2.5,
        None,
        True,
        False,
        "abc",
        "1.5",
        10**400,
        -(10**400),
        10**30,
        10**5000,
        -(10**5000),
        float("nan"),
        float("inf"),
        float("-inf"),
        -1,
        0,
        0.0,
        -0.0,
        1e16,
        1e-7,
        F(0.5),
        F(-1),
        I(3),
        Fraction(1, 2),
        Decimal("0.5"),
        1j,
        [],
        (1,),
        (1, 2),
        b"1",
    )


def mark_values(m):
    enum = m.imp("enum.chart")
    return (
        *enum.XL_TICK_MARK,
        None,
        4,
        2,
        -4142,
        "in",
        enum.XL_AXIS_CROSSES.MAXIMUM,
        enum.XL_AXIS_CROSSES.CUSTOM,
        enum.XL_TICK_LABEL_POSITION.HIGH,
        True,
        4.0,
        Fraction(4),
        Decimal(2),
        99,
        10**30,
        [],
        (4,),
        (1, 2),
    )


def position_values(m):
    enum = m.imp("enum.chart")
    return (
        *enum.XL_TICK_LABEL_POSITION,
        None,
        "high",
        4,
        -4127,
        -4127.0,
        Fraction(-4127),
        True,
        [],
        (4,),
        99,
        enum.XL_TICK_MARK.CROSS,
    )


def crosses_values(m):
    enum = m.imp("enum.chart")

    class Always:
        def __eq__(self, other):
            return True

        __hash__ = None

        def __repr__(self):
            return "Always()"

    return (
        *enum.XL_AXIS_CROSSES,
        -4105,
        -4114,
        2,
        4,
        None,
        "max",
        42,
        True,
        -4114.0,
        Fraction(-4114),
        Decimal(2),
        10**30,
        10**5000,
        [],
        (2,),
        (1, 2),
        Always(),
        enum.XL_TICK_MARK.CROSS,
    )


def truth_values():
    class Empty:
        def __len__(self):
            return 0

    class Bad:
        def __bool__(self):
            return 1  # noqa: PLE0304

    class Boom:
        def __bool__(self):
            raise RuntimeError("boom")

    return (
        True,
        False,
        1,
        0,
        1.0,
        0.0,
        "",
        "x",
        None,
        [],
        [0],
        Empty(),
        Bad(),
        Boom(),
    )


ORDERED = (
    "<c:axId val='1'/><c:scaling><c:extLst/></c:scaling><c:delete val='0'/>"
    "<c:axPos val='b'/><c:majorGridlines/><c:minorGridlines/><c:title/>"
    "<c:numFmt formatCode='0' sourceLinked='1'/><c:majorTickMark val='out'/>"
    "<c:minorTickMark val='in'/><c:tickLblPos val='low'/><c:spPr/><c:crossAx val='2'/>"
    "<c:extLst/>"
)

# (member, states of the axis's children, values)
STATES = {
    "has_major_gridlines": (
        "",
        "<c:majorGridlines/>",
        "<c:majorGridlines><c:spPr/></c:majorGridlines><c:majorGridlines/>",
    ),
    "has_minor_gridlines": ("", "<c:minorGridlines/>"),
    "has_title": ("", "<c:title/>", "<c:title><c:tx/></c:title>"),
    "major_tick_mark": (
        "",
        "<c:majorTickMark/>",
        "<c:majorTickMark val='out'/><c:minorTickMark val='out'/>",
        "<c:majorTickMark val='q'/>",
    ),
    "minor_tick_mark": (
        "",
        "<c:minorTickMark/>",
        "<c:majorTickMark val='out'/><c:minorTickMark val='in'/>",
        "<c:minorTickMark val=''/>",
    ),
    "tick_label_position": (
        "",
        "<c:tickLblPos/>",
        "<c:tickLblPos val='high'/>",
        "<c:tickLblPos val='q'/>",
    ),
    "visible": (
        "",
        "<c:delete/>",
        "<c:delete val='false'/>",
        "<c:delete val='1'/>",
        "<c:delete val='x'/>",
    ),
}
SCALINGS = (
    None,
    "<c:scaling/>",
    "<c:scaling><c:orientation/></c:scaling>",
    "<c:scaling><c:orientation val='maxMin'/><c:max val='2'/><c:min val='1'/></c:scaling>",
    "<c:scaling><c:orientation val='q'/><c:max val=' 1_0.5e1 '/><c:min val='nan'/></c:scaling>",
    "<c:scaling><c:max val='zz'/><c:min/></c:scaling>",
    "<c:scaling><c:max/><c:min val='1e999'/><c:extLst/></c:scaling>",
)


def values_of(m, name):
    if name in ("maximum_scale", "minimum_scale"):
        return number_values()
    if name.endswith("tick_mark"):
        return mark_values(m)
    if name == "tick_label_position":
        return position_values(m)
    return truth_values()


@scenario
def scn_axis_props_secondary_absent(m, out):
    mod = m.imp("chart.axis")
    base = mod._BaseAxis

    for tag in AXES:
        subject = cls(m, tag)(el(m, tag))
        m.record(
            f"{tag} defaults",
            [shown(getattr(subject, name)) for name in BASE_MEMBERS],
        )
        m.record(f"{tag} defaults leave", xml(subject._element))
        for name in BASE_MEMBERS:
            scaled = name in ("maximum_scale", "minimum_scale", "reverse_order")
            states = SCALINGS if scaled else [f"<c:scaling/>{s}" for s in STATES[name]]
            for i, state in enumerate(states):
                e = el(m, tag, state or "")
                subject = base(e)
                read(m, f"{tag} {name} state[{i}] read", subject, name)
                m.record(f"{tag} {name} state[{i}] read leaves", xml(e))
                for j, value in enumerate(values_of(m, name)):
                    e = el(m, tag, state or "")
                    subject = base(e)
                    label = f"{tag} {name} state[{i}] value[{j}]"
                    m.attempt(f"{label} =", setattr, subject, name, value)
                    m.record(f"{label} xml", xml(e))
                    read(m, f"{label} after", subject, name)
            m.attempt(f"{tag} {name} delete", delattr, base(el(m, tag)), name)
        # every member over a full axis: the order of children, one write after another
        e = el(m, tag, ORDERED)
        subject = cls(m, tag)(e)
        steps = (
            ("has_major_gridlines", False),
            ("has_major_gridlines", True),
            ("has_minor_gridlines", False),
            ("has_minor_gridlines", True),
            ("has_title", False),
            ("has_title", True),
            ("major_tick_mark", m.imp("enum.chart").XL_TICK_MARK.CROSS),
            ("major_tick_mark", m.imp("enum.chart").XL_TICK_MARK.INSIDE),
            ("minor_tick_mark", m.imp("enum.chart").XL_TICK_MARK.CROSS),
            ("minor_tick_mark", m.imp("enum.chart").XL_TICK_MARK.OUTSIDE),
            ("tick_label_position", None),
            ("visible", False),
            ("visible", True),
            ("maximum_scale", 5),
            ("minimum_scale", 1),
            ("reverse_order", True),
            ("maximum_scale", 6),
            ("reverse_order", False),
            ("maximum_scale", None),
            ("minimum_scale", "x"),
        )
        for k, (name, value) in enumerate(steps):
            m.attempt(f"{tag} full step {k}", setattr, subject, name, value)
            m.record(f"{tag} full step {k} xml", xml(e))

    # two value axes in one plot area: each proxy writes its own
    area = parse_c(
        m,
        "<c:plotArea {ns}><c:valAx><c:axId val='1'/><c:scaling/></c:valAx>"
        "<c:valAx><c:axId val='3'/><c:scaling/></c:valAx></c:plotArea>",
    )
    first, second = mod.ValueAxis(area[0]), mod.ValueAxis(area[1])
    second.maximum_scale = 7
    second.visible = False
    first.has_title = True
    m.record("secondary", xml(area))
    m.record("secondary reads", [first.maximum_scale, second.maximum_scale])

    # classes, construction, identity
    e = el(m, "valAx")
    subject = mod.ValueAxis(e)
    m.record(
        "state",
        [sorted(vars(subject)), subject._element is e, subject._xAx is e],
    )
    m.record("keyword", mod.ValueAxis(xAx=e)._xAx is e)
    m.record("base keyword", base(xAx=e)._element is e)
    for name in ("_BaseAxis", "CategoryAxis", "DateAxis", "ValueAxis"):
        klass = getattr(mod, name)
        m.record(f"{name} mro", [c.__name__ for c in klass.__mro__])
        m.record(f"{name} none", klass(None)._element)
        m.attempt(f"{name} no args", klass)
        m.attempt(f"{name} two args", klass, 1, 2)
        m.attempt(f"{name} wrong keyword", lambda: klass(axis=1))
    m.relate("two axes", mod.ValueAxis(e), mod.ValueAxis(e))
    m.relate("same axis", subject, subject)
    for name in ("format", "major_gridlines", "tick_labels"):
        value = getattr(subject, name)
        m.record(
            f"lazy {name}",
            [
                type(value).__name__,
                value is getattr(subject, name),
                sorted(vars(subject)),
            ],
        )
        m.attempt(f"lazy {name} assign", setattr, subject, name, value)
        m.attempt(f"lazy {name} delete", delattr, subject, name)
    m.record("lazy reads leave", xml(e))
    m.attempt("axis_title assign", setattr, subject, "axis_title", 1)
    subject.extra = 1
    m.record("instance attribute", subject.extra)

    # in a chart, saved and reopened
    embedded_workbooks(m)
    prs, c = chart(m, "XY_SCATTER", cats=3, series=1)
    axes = c._chartSpace.xpath(".//c:valAx")
    one, two = mod.ValueAxis(axes[0]), mod.ValueAxis(axes[1])
    one.has_title = True
    one.has_minor_gridlines = True
    one.maximum_scale = 12.5
    one.minor_tick_mark = m.imp("enum.chart").XL_TICK_MARK.INSIDE
    two.visible = False
    two.reverse_order = True
    two.tick_label_position = m.imp("enum.chart").XL_TICK_LABEL_POSITION.LOW
    m.attempt("chart failure", setattr, one, "minimum_scale", "low")
    m.record("chart xml", [xml(a) for a in axes])
    prs = reopen(m, prs, out, "axis_props")
    axes = prs.slides[0].shapes[0].chart._chartSpace.xpath(".//c:valAx")
    m.record(
        "reopened",
        [
            [shown(getattr(mod.ValueAxis(a), name)) for name in BASE_MEMBERS]
            for a in axes
        ],
    )
    deck = m.root.Presentation(m.fixture("cht-axis-props.pptx"))
    for n, slide in enumerate(deck.slides):
        for i, shape in enumerate(slide.shapes):
            if not shape.has_chart:
                continue
            space = shape.chart._chartSpace
            for tag in AXES:
                for k, a in enumerate(space.xpath(f".//c:{tag}")):
                    subject = cls(m, tag)(a)
                    m.record(
                        f"deck {n}.{i} {tag}{k}",
                        [shown(getattr(subject, name)) for name in BASE_MEMBERS],
                    )


@scenario
def scn_axis_crossing(m, out):
    mod = m.imp("chart.axis")
    ValueAxis = mod.ValueAxis
    enum = m.imp("enum.chart")

    states = (
        "",
        "<c:crosses val='max'/>",
        "<c:crossesAt val='3'/>",
        "<c:crosses val='min'/><c:crossesAt val='2.5'/>",
        "<c:crosses/>",
        "<c:crossesAt/>",
        "<c:crosses val='zz'/>",
        "<c:crossesAt val='q'/>",
        "<c:crossBetween val='between'/><c:majorUnit val='5'/><c:minorUnit val='1'/>",
    )
    for i, state in enumerate(states):
        for member in ("crosses", "crosses_at"):
            area, cat, val = plot(m, cat=state)
            subject = ValueAxis(val)
            read(m, f"{member} state[{i}] read", subject, member)
            m.record(f"{member} state[{i}] read leaves", xml(area))
            values = crosses_values(m) if member == "crosses" else number_values()
            for j, value in enumerate(values):
                area, cat, val = plot(m, cat=state)
                subject = ValueAxis(val)
                label = f"{member} state[{i}] value[{j}]"
                m.attempt(f"{label} =", setattr, subject, member, value)
                m.record(f"{label} xml", xml(area))
                read(m, f"{label} after", subject, member)
            m.attempt(f"{member} delete", delattr, subject, member)
    for cat_tag in ("catAx", "dateAx", "valAx"):
        area, cat, val = plot(m, cat_tag=cat_tag)
        ValueAxis(val).crosses = enum.XL_AXIS_CROSSES.MINIMUM
        m.attempt(
            f"{cat_tag} from the category side",
            setattr,
            ValueAxis(cat),
            "crosses",
            enum.XL_AXIS_CROSSES.MAXIMUM,
        )
        m.attempt(f"{cat_tag} cross unit", setattr, ValueAxis(cat), "major_unit", 2)
        m.record(f"{cat_tag} both ways", xml(area))

    # the crossing axis is found by the text of `c:axId/@val`
    shapes = {
        "no crossAx": "<c:valAx><c:axId val='2'/></c:valAx>",
        "crossAx no val": "<c:valAx><c:axId val='2'/><c:crossAx/></c:valAx>",
        "crossAx bad": "<c:valAx><c:axId val='2'/><c:crossAx val='x'/></c:valAx>",
        "dangling": "<c:valAx><c:axId val='2'/><c:crossAx val='9'/></c:valAx>",
        "negative": "<c:valAx><c:axId val='2'/><c:crossAx val='-1'/></c:valAx>",
        "huge": f"<c:valAx><c:axId val='2'/><c:crossAx val='{10**30}'/></c:valAx>",
        "huge found": (
            f"<c:valAx><c:axId val='{10**30}'/><c:crossAx val='{10**30}'/></c:valAx>"
        ),
        "digits": f"<c:valAx><c:crossAx val='{'9' * 5000}'/></c:valAx>",
        "07 against 7": (
            "<c:valAx><c:axId val='2'/><c:crossAx val='07'/></c:valAx>"
            "<c:catAx><c:axId val='7'/><c:crosses val='max'/></c:catAx>"
        ),
        "7 against 07": (
            "<c:valAx><c:axId val='2'/><c:crossAx val='7'/></c:valAx>"
            "<c:catAx><c:axId val='07'/><c:crosses val='max'/></c:catAx>"
        ),
        "itself first": (
            "<c:valAx><c:axId val='2'/><c:crossAx val='2'/></c:valAx>"
            "<c:catAx><c:axId val='2'/><c:crosses val='max'/></c:catAx>"
        ),
        "document order": (
            "<c:valAx><c:axId val='9'/><c:crossAx val='2'/></c:valAx>"
            "<c:dateAx><c:axId val='2'/><c:crosses val='min'/></c:dateAx>"
            "<c:catAx><c:axId val='2'/><c:crosses val='max'/></c:catAx>"
        ),
        "other element": (
            "<c:valAx><c:axId val='9'/><c:crossAx val='2'/></c:valAx>"
            "<c:serAx><c:axId val='2'/></c:serAx>"
        ),
    }
    for name, body in shapes.items():
        area = parse_c(m, f"<c:plotArea {{ns}}>{body}</c:plotArea>")
        subject = ValueAxis(area[0])
        read(m, f"{name} crosses", subject, "crosses")
        read(m, f"{name} crosses_at", subject, "crosses_at")
        m.attempt(f"{name} cross axis", lambda: xml(subject._cross_xAx))
        m.attempt(f"{name} set", setattr, subject, "crosses_at", 4)
        m.record(f"{name} xml", xml(area))
    detached = el(m, "valAx", "<c:crossAx val='1'/>")
    for member in ("crosses", "crosses_at"):
        read(m, f"detached {member}", ValueAxis(detached), member)
        m.attempt(f"detached {member} =", setattr, ValueAxis(detached), member, None)

    # `value == CUSTOM` is asked twice, between the XML steps
    log = []

    class Asked:
        def __init__(self, area, answers):
            self.area, self.answers = area, list(answers)

        def __eq__(self, other):
            log.append([str(other), xml(self.area)])
            answer = self.answers.pop(0)
            if answer == "raise":
                raise RuntimeError("no comparison")
            return answer

        __hash__ = None

        def __repr__(self):
            return "Asked()"

    for i, answers in enumerate(
        (
            (False, False),
            (True,),
            (False, True),
            (True, False),
            (True, True),
            ("raise",),
            (False, "raise"),
            ("", "y"),
        )
    ):
        for state in ("", "<c:crossesAt val='3'/>", "<c:crosses val='max'/>"):
            area, cat, val = plot(m, cat=state)
            del log[:]
            m.attempt(
                f"asked[{i}] {state}",
                setattr,
                ValueAxis(val),
                "crosses",
                Asked(area, answers),
            )
            m.record(f"asked[{i}] {state} log", [list(log), xml(area)])

    # units live on the axis itself
    unit_states = ("", "<c:majorUnit val='5'/><c:minorUnit val='1'/>", "<c:majorUnit/>")
    unit_states += ("<c:majorUnit val='-2'/><c:minorUnit val='q'/>",)
    for member in ("major_unit", "minor_unit"):
        for i, state in enumerate(unit_states):
            for tag in AXES:
                e = el(m, tag, f"<c:scaling/>{state}<c:dispUnits/>")
                read(m, f"{tag} {member} state[{i}]", ValueAxis(e), member)
            for j, value in enumerate(number_values()):
                e = el(m, "valAx", f"<c:scaling/>{state}<c:dispUnits/>")
                label = f"{member} state[{i}] value[{j}]"
                m.attempt(f"{label} =", setattr, ValueAxis(e), member, value)
                m.record(f"{label} xml", xml(e))
                read(m, f"{label} after", ValueAxis(e), member)
        for tag in ("catAx", "dateAx"):
            e = el(m, tag)
            m.attempt(f"{tag} {member} =", setattr, ValueAxis(e), member, 2)
            m.attempt(f"{tag} {member} = None", setattr, ValueAxis(e), member, None)
            m.record(f"{tag} {member} xml", xml(e))
        m.attempt(f"{member} delete", delattr, ValueAxis(el(m, "valAx")), member)
    for member in VALUE_MEMBERS:
        m.attempt(
            f"CategoryAxis {member}", getattr, mod.CategoryAxis(el(m, "catAx")), member
        )
        m.attempt(f"DateAxis {member}", getattr, mod.DateAxis(el(m, "dateAx")), member)

    embedded_workbooks(m)
    prs, c = chart(m, "LINE", cats=3, series=1)
    val = ValueAxis(c._chartSpace.xpath(".//c:valAx")[0])
    val.crosses = enum.XL_AXIS_CROSSES.MAXIMUM
    val.major_unit = 3
    val.minor_unit = 0.5
    m.attempt("chart failure", setattr, val, "major_unit", -3)
    m.record("chart max", [val.crosses, val.crosses_at, val.major_unit, val.minor_unit])
    prs = reopen(m, prs, out, "axis_crosses")
    space = prs.slides[0].shapes[0].chart._chartSpace
    val = ValueAxis(space.xpath(".//c:valAx")[0])
    m.record("reopened", [val.crosses, val.crosses_at, val.major_unit, val.minor_unit])
    val.crosses_at = 2.5
    m.record("at", [val.crosses, val.crosses_at, xml(space.xpath(".//c:catAx")[0])])
    prs = reopen(m, prs, out, "axis_crosses_at")


RICH = "<c:tx><c:rich><a:p><a:r><a:t>Title</a:t></a:r></a:p></c:rich></c:tx>"


@scenario
def scn_axis_title_ticklabels_gridlines(m, out):
    mod = m.imp("chart.axis")
    AxisTitle, TickLabels, MajorGridlines = (
        mod.AxisTitle,
        mod.TickLabels,
        mod.MajorGridlines,
    )

    titles = (
        "",
        "<c:tx/>",
        "<c:tx><c:strRef><c:f>S!A1</c:f></c:strRef></c:tx><c:layout/>",
        RICH,
        "<c:tx><c:rich/></c:tx><c:overlay val='1'/>",
        "<c:tx><c:strRef/><c:rich><a:p/></c:rich></c:tx><c:spPr/>",
    )
    for i, inner in enumerate(titles):
        e = parse_c(m, f"<c:title {{ns}}>{inner}</c:title>")
        subject = AxisTitle(e)
        read(m, f"title[{i}] has", subject, "has_text_frame")
        m.record(f"title[{i}] has leaves", xml(e))
        m.attempt(f"title[{i}] text", lambda: subject.text_frame.text)
        m.record(f"title[{i}] text xml", xml(e))
        for j, value in enumerate(truth_values()):
            e = parse_c(m, f"<c:title {{ns}}>{inner}</c:title>")
            label = f"title[{i}] value[{j}]"
            m.attempt(f"{label} =", setattr, AxisTitle(e), "has_text_frame", value)
            m.record(f"{label} xml", xml(e))
        e = parse_c(m, f"<c:title {{ns}}>{inner}</c:title>")
        form = AxisTitle(e).format
        m.record(f"title[{i}] format", [type(form).__name__, xml(e)])
        form.fill.solid()
        m.record(f"title[{i}] fill", xml(e))

    e = el(m, "valAx", "<c:scaling/><c:crossAx val='1'/>")
    axis = mod.ValueAxis(e)
    title = axis.axis_title
    m.record("created", [type(title).__name__, xml(e)])
    m.record(
        "fresh",
        [
            title is axis.axis_title,
            title == axis.axis_title,
            title != axis.axis_title,
            title._element is axis.axis_title._element,
            title._title is title._element,
            title.element is title._element,
        ],
    )
    m.relate("two titles", title, axis.axis_title)
    m.attempt("title hash", hash, title)
    m.record("keyword", AxisTitle(title=title._element)._title is title._element)
    m.attempt("title no args", AxisTitle)
    m.attempt("title two args", AxisTitle, 1, 2)
    m.record("title none", [AxisTitle(None)._title, AxisTitle(None).element])
    m.record("title mro", [c.__name__ for c in AxisTitle.__mro__])
    frame = title.text_frame
    m.record(
        "text frame",
        [type(frame).__name__, frame is title.text_frame, frame._parent is title],
    )
    frame.text = "Money"
    m.record("text set", xml(e))
    for name in ("format",):
        value = getattr(title, name)
        m.record(
            f"title lazy {name}",
            [value is getattr(title, name), name in vars(title)],
        )
        m.attempt(f"title lazy {name} assign", setattr, title, name, value)
        m.attempt(f"title lazy {name} delete", delattr, title, name)
    m.attempt("text_frame assign", setattr, title, "text_frame", 1)
    axis.has_title = False
    m.record(
        "detached",
        [frame.text, title.has_text_frame, axis.has_title, xml(e), xml(title._element)],
    )
    title.has_text_frame = False
    title.text_frame.text = "again"
    m.record("detached writes", [xml(e), xml(title._element)])

    # major gridlines
    e = el(m, "valAx", "<c:scaling/><c:crossAx val='1'/>")
    axis = mod.ValueAxis(e)
    lines = axis.major_gridlines
    m.record(
        "gridlines",
        [type(lines).__name__, lines._xAx is e, lines._element is e, xml(e)],
    )
    m.relate("two gridlines", lines, MajorGridlines(e))
    m.attempt("gridlines hash", hash, lines)
    m.record("gridlines keyword", MajorGridlines(xAx=e)._xAx is e)
    m.attempt("gridlines no args", MajorGridlines)
    m.attempt("gridlines two args", MajorGridlines, 1, 2)
    m.record("gridlines mro", [c.__name__ for c in MajorGridlines.__mro__])
    form = lines.format
    m.record("gridlines format", [form is lines.format, form._element.tag, xml(e)])
    m.attempt("gridlines format assign", setattr, lines, "format", form)
    m.attempt("gridlines format delete", delattr, lines, "format")
    axis.has_major_gridlines = False
    form.line.width = 12700
    m.record("removed", [lines.format is form, xml(e), xml(form._element)])
    for tag in AXES:
        e = el(m, tag, ORDERED.replace("<c:majorGridlines/>", ""))
        MajorGridlines(e).format.line.fill.solid()
        m.record(f"{tag} gridlines in order", xml(e))
        e = el(m, tag, ORDERED)
        cls(m, tag)(e).format.fill.background()
        m.record(f"{tag} axis format", xml(e))

    # tick labels
    e = el(m, "catAx")
    axis = mod.CategoryAxis(e)
    labels = axis.tick_labels
    m.record(
        "labels",
        [type(labels).__name__, labels._element is e, sorted(vars(labels)), xml(e)],
    )
    m.relate("two labels", labels, TickLabels(e))
    m.relate("same labels", labels, labels)
    m.record("labels keyword", TickLabels(xAx_elm=e)._element is e)
    m.attempt("labels no args", TickLabels)
    m.attempt("labels two args", TickLabels, 1, 2)
    m.record(
        "labels defaults",
        [labels.number_format, labels.number_format_is_linked, labels.offset, xml(e)],
    )
    for i, inner in enumerate(
        (
            "",
            "<c:txPr><a:bodyPr/><a:p/></c:txPr>",
            "<c:txPr><a:bodyPr/><a:p><a:pPr/></a:p></c:txPr>",
            "<c:txPr><a:bodyPr/><a:p><a:pPr><a:defRPr b='1'/></a:pPr></a:p></c:txPr>",
            "<c:txPr><a:bodyPr/></c:txPr>",
        )
    ):
        for tag in AXES:
            e = el(m, tag, f"<c:scaling/>{inner}<c:crossAx val='1'/>")
            labels = TickLabels(e)
            m.attempt(f"{tag} font[{i}]", lambda: type(labels.font).__name__)
            m.record(f"{tag} font[{i}] xml", xml(e))
            m.record(f"{tag} font[{i}] cached", sorted(vars(labels)))
    e = el(m, "valAx")
    labels = TickLabels(e)
    font = labels.font
    font.bold = True
    m.record("font", [font is labels.font, xml(e)])
    m.attempt("font assign", setattr, labels, "font", font)
    m.attempt("font delete", delattr, labels, "font")

    formats = (
        "",
        "<c:numFmt/>",
        "<c:numFmt formatCode='0'/>",
        "<c:numFmt sourceLinked='0'/>",
        "<c:numFmt formatCode='0' sourceLinked='1'/>",
        "<c:numFmt formatCode='0' sourceLinked='q'/>",
        "<c:numFmt formatCode='' sourceLinked='false'/>",
    )

    class Word(str):
        pass

    format_values = (
        "0.0%",
        "",
        "General",
        'a&<"',
        Word("0"),
        None,
        5,
        b"x",
        [],
        ("a",),
        "a\x00b",
        chr(0xD800),
        object,
    )
    linked_values = (
        True,
        False,
        None,
        1,
        0,
        1.0,
        0.0,
        2,
        -1,
        "x",
        "",
        "1",
        Fraction(1),
        Decimal(0),
        1j,
        [],
        (True,),
        (1, 2),
        10**5000,
        float("nan"),
        chr(0xD800),
    )
    for i, state in enumerate(formats):
        for tag in AXES:
            e = el(m, tag, f"<c:scaling/>{state}<c:majorTickMark/>")
            labels = TickLabels(e)
            read(m, f"{tag} format[{i}]", labels, "number_format")
            read(m, f"{tag} linked[{i}]", labels, "number_format_is_linked")
            m.record(f"{tag} format[{i}] leaves", xml(e))
        for name, values in (
            ("number_format", format_values),
            ("number_format_is_linked", linked_values),
        ):
            for j, value in enumerate(values):
                e = el(m, "valAx", f"<c:scaling/>{state}<c:majorTickMark/>")
                labels = TickLabels(e)
                label = f"{name} state[{i}] value[{j}]"
                m.attempt(f"{label} =", setattr, labels, name, value)
                m.record(f"{label} xml", xml(e))
                read(m, f"{label} after", labels, name)

    # the format setter assigns `number_format_is_linked` through the object
    log = []

    class Own(TickLabels):
        @property
        def number_format_is_linked(self):
            return "own"

        @number_format_is_linked.setter
        def number_format_is_linked(self, value):
            log.append([value, xml(self._element)])

    e = el(m, "valAx")
    Own(e).number_format = "0"
    m.record("own linked", [log, xml(e)])

    offsets = (
        "",
        "<c:lblOffset/>",
        "<c:lblOffset val='420'/>",
        "<c:lblOffset val='004'/>",
        "<c:lblOffset val='42%'/>",
        "<c:lblOffset val='2000'/>",
        "<c:lblOffset val=' 5 '/>",
        "<c:lblOffset val='-3'/>",
        "<c:lblOffset val='x'/>",
        "<c:lblOffset val=''/>",
        f"<c:lblOffset val='{10**30}'/>",
    )

    class Index:
        def __index__(self):
            return 7

    class Registered:
        def __init__(self, v):
            self.v = v

        def __lt__(self, other):
            return self.v < other

        def __gt__(self, other):
            return self.v > other

        def __eq__(self, other):
            return self.v == other

        def __int__(self):
            return self.v

        __index__ = __trunc__ = __int__

        def __str__(self):
            return f"r{self.v}"

        def __repr__(self):
            return f"Registered({self.v})"

    import numbers

    numbers.Integral.register(Registered)

    class Text(int):
        text = "abc"

        def __str__(self):
            if self.text is None:
                raise RuntimeError("no text")
            return self.text

    class Silent(Text):
        text = None

    class Nul(Text):
        text = "a\x00"

    class Half(Text):
        text = chr(0xD800)

    offset_values = (
        100,
        0,
        1000,
        1001,
        -1,
        42,
        50.0,
        100.0,
        True,
        False,
        "x",
        "100",
        None,
        10**30,
        10**5000,
        -(10**5000),
        Fraction(100),
        Fraction(50),
        Decimal(100),
        Decimal(50),
        Index(),
        Registered(5),
        Registered(100),
        Registered(2000),
        Text(5),
        Text(100),
        Text(2000),
        Silent(5),
        Nul(5),
        Half(5),
        [],
        (100,),
        (1, 2),
    )
    for i, state in enumerate(offsets):
        for tag in AXES:
            e = el(m, tag, f"<c:scaling/>{state}<c:tickLblSkip val='1'/>")
            read(m, f"{tag} offset[{i}]", TickLabels(e), "offset")
        for tag in AXES:
            for j, value in enumerate(offset_values):
                if tag != "catAx" and j > 2:
                    continue
                e = el(m, tag, f"<c:scaling/>{state}<c:tickLblSkip val='1'/>")
                label = f"{tag} offset state[{i}] value[{j}]"
                m.attempt(f"{label} =", setattr, TickLabels(e), "offset", value)
                m.record(f"{label} xml", xml(e))
                read(m, f"{label} after", TickLabels(e), "offset")
    for name in LABEL_MEMBERS:
        m.attempt(f"labels {name} delete", delattr, TickLabels(el(m, "catAx")), name)

    embedded_workbooks(m)
    prs, c = chart(m, "COLUMN_CLUSTERED", cats=3, series=1)
    space = c._chartSpace
    cat = mod.CategoryAxis(space.xpath(".//c:catAx")[0])
    val = mod.ValueAxis(space.xpath(".//c:valAx")[0])
    val.axis_title.text_frame.text = "Values"
    val.axis_title.format.line.fill.solid()
    cat.axis_title.has_text_frame = True
    cat.tick_labels.offset = 250
    val.tick_labels.number_format = "$#,##0"
    val.tick_labels.font.italic = True
    val.major_gridlines.format.line.width = 25400
    val.format.fill.solid()
    m.attempt("chart failure", setattr, cat.tick_labels, "offset", 5000)
    m.record("chart xml", [xml(a) for a in space.xpath(".//c:catAx | .//c:valAx")])
    prs = reopen(m, prs, out, "axis_titles")
    space = prs.slides[0].shapes[0].chart._chartSpace
    cat = mod.CategoryAxis(space.xpath(".//c:catAx")[0])
    val = mod.ValueAxis(space.xpath(".//c:valAx")[0])
    m.record(
        "reopened",
        [
            val.has_title,
            val.axis_title.has_text_frame,
            val.axis_title.text_frame.text,
            val.tick_labels.number_format,
            val.tick_labels.number_format_is_linked,
            val.tick_labels.font.italic,
            val.major_gridlines.format.line.width,
            cat.axis_title.has_text_frame,
            cat.tick_labels.offset,
        ],
    )


@scenario
def scn_axis_visible_bool_semantics(m, out):
    mod = m.imp("chart.axis")
    base = mod._BaseAxis
    log = []

    class Say:
        """`==` answers `equal`, `bool` answers `truth`; both log the axis as it is then."""

        def __init__(self, e, equal, truth):
            self.e, self.equal, self.truth = e, equal, truth

        def __eq__(self, other):
            log.append([f"eq {other!r}", xml(self.e)])
            if self.equal is None:
                raise RuntimeError("no comparison")
            return other in self.equal

        __hash__ = None

        def __bool__(self):
            log.append(["bool", xml(self.e)])
            if self.truth is None:
                raise RuntimeError("no truth")
            return self.truth

        def __repr__(self):
            return "Say()"

        def __str__(self):
            log.append(["str", xml(self.e)])
            return "said"

    values = (
        1,
        1.0,
        0,
        0.0,
        True,
        False,
        "yes",
        None,
        2,
        [],
        float("nan"),
        (1,),
        (True,),
        (1, 2),
        (),
        {},
        10**5000,
        Fraction(1),
        Decimal(0),
        1 + 0j,
        chr(0xD800),
    )
    for state in ("", "<c:delete val='0'/>", "<c:delete/>"):
        for tag in AXES:
            for j, value in enumerate(values):
                e = el(m, tag, f"<c:scaling/>{state}<c:axPos val='b'/>")
                label = f"{tag} {state} value[{j}]"
                m.attempt(f"{label} =", setattr, base(e), "visible", value)
                m.record(f"{label} xml", xml(e))
        for equal, truth in (
            ((True,), True),
            ((True,), False),
            ((False,), True),
            ((False,), None),
            ((True,), None),
            ((), True),
            (None, True),
        ):
            e = el(m, "valAx", f"<c:scaling/>{state}")
            del log[:]
            label = f"{state} say {equal} {truth}"
            m.attempt(label, setattr, base(e), "visible", Say(e, equal, truth))
            m.record(f"{label} log", [list(log), xml(e)])
    m.attempt("none element", setattr, base(None), "visible", "foobar")
    m.attempt("none element valid", setattr, base(None), "visible", True)

    for name in (
        "has_major_gridlines",
        "has_minor_gridlines",
        "has_title",
        "reverse_order",
    ):
        for truth in (True, False, None):
            e = el(m, "catAx", "<c:scaling/><c:majorGridlines/><c:crossAx val='1'/>")
            del log[:]
            label = f"{name} say {truth}"
            m.attempt(label, setattr, base(e), name, Say(e, (), truth))
            m.record(f"{label} log", [list(log), xml(e)])
    for truth in (True, False, None):
        e = parse_c(m, f"<c:title {{ns}}>{RICH}</c:title>")
        del log[:]
        label = f"has_text_frame say {truth}"
        m.attempt(label, setattr, mod.AxisTitle(e), "has_text_frame", Say(e, (), truth))
        m.record(f"{label} log", [list(log), xml(e)])

    embedded_workbooks(m)
    prs, c = chart(m, "BAR_CLUSTERED", cats=2, series=1)
    axis = mod.CategoryAxis(c._chartSpace.xpath(".//c:catAx")[0])
    axis.visible = 0.0
    m.attempt("chart failure", setattr, axis, "visible", "no")
    prs = reopen(m, prs, out, "axis_visible")
    axis = mod.CategoryAxis(
        prs.slides[0].shapes[0].chart._chartSpace.xpath(".//c:catAx")[0]
    )
    m.record("reopened", axis.visible)


@scenario
def scn_category_axis_types(m, out):
    mod = m.imp("chart.axis")
    kinds = m.imp("enum.chart").XL_CATEGORY_TYPE
    for name in ("CategoryAxis", "DateAxis"):
        klass = getattr(mod, name)
        for e in (None, el(m, "catAx"), el(m, "dateAx"), el(m, "valAx")):
            subject = klass(e)
            m.record(
                f"{name} type",
                [subject.category_type, subject.category_type is subject.category_type],
            )
        m.attempt(
            f"{name} assign", setattr, klass(None), "category_type", kinds.TIME_SCALE
        )
        m.attempt(f"{name} delete", delattr, klass(None), "category_type")
    m.attempt("ValueAxis type", getattr, mod.ValueAxis(el(m, "valAx")), "category_type")
    m.attempt("base type", getattr, mod._BaseAxis(el(m, "valAx")), "category_type")

    original = mod.XL_CATEGORY_TYPE

    class Other:
        CATEGORY_SCALE = "category"
        TIME_SCALE = "time"

    mod.XL_CATEGORY_TYPE = Other
    m.record(
        "module name",
        [mod.CategoryAxis(None).category_type, mod.DateAxis(None).category_type],
    )
    mod.XL_CATEGORY_TYPE = original

    embedded_workbooks(m)
    data_mod = m.imp("chart.data")
    import datetime

    data = data_mod.CategoryChartData()
    data.categories = [datetime.date(2020, 1, d) for d in (1, 2, 3)]
    data.add_series("S", (1, 2, 3))
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    kind = m.imp("enum.chart").XL_CHART_TYPE.LINE
    frame = slide.shapes.add_chart(kind, 0, 0, 914400, 914400, data)
    e = frame.chart._chartSpace.xpath(".//c:dateAx")[0]
    axis = mod.DateAxis(e)
    m.record("date chart", [axis.category_type, axis.has_title, axis.visible, xml(e)])
    axis.has_title = True
    m.attempt("date offset default", setattr, axis.tick_labels, "offset", 100)
    m.attempt("date offset", setattr, axis.tick_labels, "offset", 50)
    prs = reopen(m, prs, out, "axis_date")
    e = prs.slides[0].shapes[0].chart._chartSpace.xpath(".//c:dateAx")[0]
    axis = mod.DateAxis(e)
    m.record(
        "reopened",
        [axis.category_type, axis.has_title, axis.tick_labels.offset, xml(e)],
    )


LOUD = (
    "__str__",
    "__repr__",
    "__eq__",
    "__ne__",
    "__lt__",
    "__le__",
    "__gt__",
    "__ge__",
    "__bool__",
    "__len__",
    "__format__",
    "__float__",
    "__int__",
    "__index__",
    "__hash__",
)


def loud(log, kind, e):
    """A subclass of `kind` whose special methods log their name and the XML at that moment."""
    body = {}
    for name in LOUD:
        if not hasattr(kind, name):
            continue

        def call(self, *args, name=name):
            log.append([name, xml(e)])
            return getattr(kind, name)(self, *args)

        body[name] = call
    return type(f"Loud_{kind.__name__}", (kind,), body)


def asked_values(m, log, e):
    """Values whose every question is logged, `(name, value)`."""
    enum = m.imp("enum.chart")

    class Obj:
        def __init__(self, equal=(), truth=False):
            self.equal, self.truth = equal, truth

        def __eq__(self, other):
            log.append([f"eq {other!r}", xml(e)])
            return any(other is v or other == v for v in self.equal)

        def __hash__(self):
            log.append(["hash", xml(e)])
            return 1

        def __repr__(self):
            log.append(["repr", xml(e)])
            return "Obj()"

        def __str__(self):
            log.append(["str", xml(e)])
            return "obj"

        def __bool__(self):
            log.append(["bool", xml(e)])
            return self.truth

        def __le__(self, other):
            log.append([f"le {other!r}", xml(e)])
            return False

        def __lt__(self, other):
            log.append([f"lt {other!r}", xml(e)])
            return False

        def __gt__(self, other):
            log.append([f"gt {other!r}", xml(e)])
            return False

        def __float__(self):
            log.append(["float", xml(e)])
            return 0.5

    class Meta(type):
        def __str__(cls):
            log.append(["type str", xml(e)])
            return "<a type>"

        def __repr__(cls):
            log.append(["type repr", xml(e)])
            return "<a type repr>"

    class Typed(metaclass=Meta):
        def __repr__(self):
            log.append(["repr", xml(e)])
            return "Typed()"

        def __str__(self):
            log.append(["str", xml(e)])
            return "typed"

    class Claims:
        def __init__(self, kind):
            self.kind = kind

        @property
        def __class__(self):
            log.append(["__class__", xml(e)])
            return self.kind

        def __float__(self):
            log.append(["float", xml(e)])
            return 0.5

        def __repr__(self):
            return "Claims()"

    class Halved(float):
        def __float__(self):
            log.append(["__float__", xml(e)])
            return float.__mul__(self, -0.5)

    class Positive(float):
        def __le__(self, other):
            log.append(["__le__ says no", xml(e)])
            return False

    class Negative(int):
        def __le__(self, other):
            log.append(["__le__ says yes", xml(e)])
            return True

    class Unranged(int):
        def __lt__(self, other):
            log.append(["__lt__ says no", xml(e)])
            return False

        def __gt__(self, other):
            log.append(["__gt__ says no", xml(e)])
            return False

    class Failing(int):
        def __str__(self):
            raise RuntimeError("str")

        __repr__ = __str__

    class FailingFloat(float):
        def __float__(self):
            raise RuntimeError("float")

    return (
        ("str", loud(log, str, e)("0")),
        ("int 0", loud(log, int, e)(0)),
        ("int 1", loud(log, int, e)(1)),
        ("int -3", loud(log, int, e)(-3)),
        ("int 4", loud(log, int, e)(4)),
        ("int 100", loud(log, int, e)(100)),
        ("int 2000", loud(log, int, e)(2000)),
        ("int -4114", loud(log, int, e)(-4114)),
        ("int -4105", loud(log, int, e)(-4105)),
        ("float 0.25", loud(log, float, e)(0.25)),
        ("float -1.0", loud(log, float, e)(-1.0)),
        ("halved", Halved(8)),
        ("positive -2", Positive(-2)),
        ("negative 2", Negative(2)),
        ("unranged 5000", Unranged(5000)),
        ("object", Obj()),
        ("object truthy", Obj(truth=True)),
        ("object == None", Obj((None,))),
        ("object == 100", Obj((100,))),
        ("object == True", Obj((True,))),
        ("object == cross", Obj((enum.XL_TICK_MARK.CROSS,))),
        ("object == 3", Obj((3,))),
        ("object == custom", Obj((-4114,))),
        ("typed", Typed()),
        ("claims float", Claims(float)),
        ("claims int", Claims(int)),
        ("claims str", Claims(str)),
        ("failing", Failing(1)),
        ("failing -3", Failing(-3)),
        ("failing float", FailingFloat(1)),
        ("Decimal", Decimal("0.25")),
        ("tuple", (1, 2)),
        ("bytes", b"b"),
    )


SETTERS = (
    ("axis", "has_major_gridlines"),
    ("axis", "has_minor_gridlines"),
    ("axis", "has_title"),
    ("axis", "major_tick_mark"),
    ("axis", "minor_tick_mark"),
    ("axis", "maximum_scale"),
    ("axis", "minimum_scale"),
    ("axis", "reverse_order"),
    ("axis", "tick_label_position"),
    ("axis", "visible"),
    ("axis", "crosses"),
    ("axis", "crosses_at"),
    ("axis", "major_unit"),
    ("axis", "minor_unit"),
    ("labels", "number_format"),
    ("labels", "number_format_is_linked"),
    ("category labels", "offset"),
    ("title", "has_text_frame"),
)


def target(m, kind):
    """`(subject, root element)` for one write of a `SETTERS` row."""
    mod = m.imp("chart.axis")
    if kind == "title":
        e = parse_c(m, f"<c:title {{ns}}>{RICH}</c:title>")
        return mod.AxisTitle(e), e
    if kind == "category labels":
        e = el(m, "catAx", "<c:scaling/><c:lblOffset val='40'/>")
        return mod.TickLabels(e), e
    area, _cat, val = plot(
        m,
        val="<c:majorUnit val='5'/><c:minorUnit val='1'/>",
        cat="<c:crosses val='max'/>",
    )
    if kind == "labels":
        return mod.TickLabels(val), area
    return mod.ValueAxis(val), area


@scenario
def scn_axis_calls_user_methods_as_upstream(m, out):
    for kind, name in SETTERS:
        log = []
        _, probe = target(m, kind)
        for i, (label, _) in enumerate(asked_values(m, log, probe)):
            subject, root = target(m, kind)
            value = asked_values(m, log, root)[i][1]
            del log[:]
            m.attempt(f"{name} {label}", setattr, subject, name, value)
            m.record(f"{name} {label} calls", [list(log), xml(root)])


ACTIONS = (
    *(
        (kind, name, value)
        for kind, name in SETTERS
        for value in {
            "has_major_gridlines": (True, False),
            "has_minor_gridlines": (True, False),
            "has_title": (True, False),
            "major_tick_mark": ("CROSS", "INSIDE"),
            "minor_tick_mark": ("CROSS", "OUTSIDE"),
            "maximum_scale": (3, None),
            "minimum_scale": (2, None),
            "reverse_order": (True, False),
            "tick_label_position": ("HIGH", None),
            "visible": (True, False),
            "crosses": ("CUSTOM", "MINIMUM"),
            "crosses_at": (3, None),
            "major_unit": (3, None),
            "minor_unit": (2, None),
            "number_format": ("0.0",),
            "number_format_is_linked": (True, None),
            "offset": (7, 100),
            "has_text_frame": (True, False),
        }[name]
    ),
    *(
        (kind, name, ())
        for kind, name in (
            *SETTERS,
            ("axis", "axis_title"),
            ("axis", "format"),
            ("axis", "major_gridlines"),
            ("axis", "tick_labels"),
            ("axis", "_cross_xAx"),
            ("labels", "font"),
            ("title", "format"),
            ("title", "text_frame"),
            ("gridlines", "format"),
        )
    ),
)


def enum_value(m, name, value):
    enum = m.imp("enum.chart")
    owner = {
        "major_tick_mark": enum.XL_TICK_MARK,
        "minor_tick_mark": enum.XL_TICK_MARK,
        "tick_label_position": enum.XL_TICK_LABEL_POSITION,
        "crosses": enum.XL_AXIS_CROSSES,
    }.get(name)
    return value if owner is None or value is None else getattr(owner, value)


def act(m, subject, name, value):
    if value == ():
        got = getattr(subject, name)
        if name == "_cross_xAx":
            return xml(got)
        return shown(got)
    setattr(subject, name, enum_value(m, name, value))
    return None


def made(m, kind):
    if kind == "gridlines":
        area, _, val = plot(m)
        return m.imp("chart.axis").MajorGridlines(val), area
    return target(m, kind)


# element member -> where it lives, as an xpath from the element a subject holds
AXIS_METHODS = (
    "get_or_add_majorGridlines",
    "_remove_majorGridlines",
    "get_or_add_minorGridlines",
    "_remove_minorGridlines",
    "get_or_add_title",
    "_remove_title",
    "_remove_majorTickMark",
    "_add_majorTickMark",
    "_remove_minorTickMark",
    "_add_minorTickMark",
    "get_or_add_tickLblPos",
    "get_or_add_delete_",
    "get_or_add_numFmt",
    "get_or_add_txPr",
    "_remove_lblOffset",
    "_add_lblOffset",
    "_remove_majorUnit",
    "_add_majorUnit",
    "_remove_minorUnit",
    "_add_minorUnit",
    "xpath",
)
CROSS_METHODS = (
    "_remove_crosses",
    "_remove_crossesAt",
    "_add_crosses",
    "_add_crossesAt",
)
SCALING_METHODS = ("_remove_orientation", "get_or_add_orientation")
BOUND_METHODS = ("_remove_max", "_add_max", "_remove_min", "_add_min")
TITLE_METHODS = ("get_or_add_tx_rich", "_remove_tx")


@scenario
def scn_axis_follows_replaced_methods(m, out):
    log = []

    def replaced(held, name, answer):
        original = getattr(held, name)

        def stand_in(*args, **kwargs):
            log.append(f"{name}({len(args)}, {sorted(kwargs)})")
            if answer == "raise":
                raise RuntimeError(f"replacement {name}")
            return original(*args, **kwargs)

        setattr(held, name, stand_in)

    groups = (
        (AXIS_METHODS, "own"),
        (CROSS_METHODS, "cross"),
        (SCALING_METHODS, "scaling"),
        (BOUND_METHODS, "scaling"),
        (TITLE_METHODS, "own"),
    )
    for names, where in groups:
        for name in names:
            for answer in ("same", "raise"):
                for kind, member, value in ACTIONS:
                    subject, root = made(m, kind)
                    if kind == "title" and names is not TITLE_METHODS:
                        continue
                    if kind != "title" and names is TITLE_METHODS:
                        continue
                    own = subject._element
                    if where == "cross":
                        if kind != "axis":
                            continue
                        held = root[0]
                    elif where == "scaling":
                        held = own.xpath("c:scaling")[0]
                    else:
                        held = own
                    if not hasattr(held, name):
                        continue
                    replaced(held, name, answer)
                    del log[:]
                    label = f"{where} {name} {answer} {member}={value!s}"
                    m.attempt(label, act, m, subject, member, value)
                    m.record(f"{label} calls", [list(log), xml(root)])

    # an element with an attribute of its own, nothing replaced
    for kind, member, value in ACTIONS:
        subject, root = made(m, kind)
        own = subject._element
        own.note = 1
        for child in own.xpath("c:scaling | c:numFmt | c:title"):
            child.note = 1
        label = f"noted {member}={value!s}"
        m.attempt(label, act, m, subject, member, value)
        m.record(f"{label} xml", xml(root))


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

    def __call__(self, *args, **kwargs):
        self._log.append(f"call {self._name}({len(args)}, {sorted(kwargs.items())!r})")
        return Spy(self._log, f"{self._name}()", self._answers)

    def __getitem__(self, index):
        self._log.append(f"item {self._name}[{index!r}]")
        return Spy(self._log, f"{self._name}[]", self._answers)

    def __mod__(self, other):
        return NotImplemented

    def __repr__(self):
        return f"<{self._name}>"


MEMBERS_OF = {
    "axis": tuple(name for kind, name in SETTERS if kind == "axis")
    + ("axis_title", "format", "major_gridlines", "tick_labels", "_cross_xAx"),
    "labels": ("font", "number_format", "number_format_is_linked", "offset"),
    "title": ("format", "has_text_frame", "text_frame"),
    "gridlines": ("format",),
}
CLASSES = {
    "axis": "ValueAxis",
    "labels": "TickLabels",
    "title": "AxisTitle",
    "gridlines": "MajorGridlines",
}


@scenario
def scn_axis_over_stand_ins(m, out):
    mod = m.imp("chart.axis")
    answer_sets = (
        ("spies", {}),
        ("numbers", {"val": 7}),
        (
            "nones",
            dict.fromkeys(
                (
                    "majorGridlines",
                    "minorGridlines",
                    "title",
                    "tx_rich",
                    "majorTickMark",
                    "minorTickMark",
                    "tickLblPos",
                    "delete_",
                    "numFmt",
                    "lblOffset",
                    "crosses",
                    "crossesAt",
                    "majorUnit",
                    "minorUnit",
                    "maximum",
                )
            ),
        ),
        ("val none", {"val": None, "sourceLinked": None, "orientation": "maxMin"}),
        (
            "tag",
            {
                "tag": "{http://schemas.openxmlformats.org/drawingml/2006/chart}catAx",
                "val": 0,
            },
        ),
        ("custom", {"crossesAt": None, "val": -4114}),
    )
    for answers_name, answers in answer_sets:
        for kind, names in MEMBERS_OF.items():
            klass = getattr(mod, CLASSES[kind])
            for name in names:
                log = []
                label = f"{answers_name} {kind} {name}"
                m.attempt(
                    f"{label} read",
                    lambda: (
                        type(getattr(klass(Spy(log, answers=answers)), name)).__name__
                    ),
                )
                m.record(f"{label} read log", log)
        for kind, name, value in ACTIONS:
            if value == ():
                continue
            klass = getattr(mod, CLASSES["labels" if "labels" in kind else kind])
            log = []
            label = f"{answers_name} {name}={value!s}"
            m.attempt(
                label,
                setattr,
                klass(Spy(log, answers=answers)),
                name,
                enum_value(m, name, value),
            )
            m.record(f"{label} log", log)
    for kind, names in MEMBERS_OF.items():
        klass = getattr(mod, CLASSES[kind])
        for stand_in_name, make in (("None", lambda: None), ("object", lambda: 1)):
            for name in names:
                m.attempt(
                    f"{stand_in_name} {kind} {name}",
                    lambda: type(getattr(klass(make()), name)).__name__,
                )
    for kind, name, value in ACTIONS:
        if value != ():
            klass = getattr(mod, CLASSES["labels" if "labels" in kind else kind])
            m.attempt(
                f"None {name}={value!s}",
                setattr,
                klass(None),
                name,
                enum_value(m, name, value),
            )


@scenario
def scn_axis_over_other_elements(m, out):
    mod = m.imp("chart.axis")
    others = (
        ("dLbls", "<c:dLbls {ns}><c:showVal val='1'/></c:dLbls>"),
        ("legend", "<c:legend {ns}/>"),
        ("title", "<c:title {ns}><c:layout/></c:title>"),
        ("scaling", "<c:scaling {ns}/>"),
        ("catAx", "<c:catAx {ns}><c:scaling/></c:catAx>"),
        ("dateAx", "<c:dateAx {ns}><c:scaling/></c:dateAx>"),
        ("valAx", "<c:valAx {ns}><c:scaling/></c:valAx>"),
        ("bare catAx", "<c:catAx {ns}/>"),
        ("marker", "<c:marker {ns}/>"),
        ("chart", "<c:chart {ns}/>"),
        ("rich", "<c:rich {ns}><a:bodyPr/><a:p/></c:rich>"),
    )
    for other, text in others:
        for kind, member, value in ACTIONS:
            klass = getattr(mod, CLASSES["labels" if "labels" in kind else kind])
            e = parse_c(m, text)
            label = f"over {other} {kind} {member}={value!s}"
            m.attempt(label, act, m, klass(e), member, value)
            m.record(f"{label} xml", xml(e))


# the child an element method hands back -> the classes it is swapped for
SWAPPED = (
    "<c:overlap {ns}/>",
    "<c:lblOffset {ns} val='3'/>",
    "<c:numFmt {ns} formatCode='0'/>",
    "<c:delete {ns}/>",
    "<c:max {ns} val='1'/>",
    "<c:scaling {ns}/>",
    "<c:tickLblPos {ns} val='low'/>",
    "<c:crosses {ns} val='max'/>",
    "<c:title {ns}/>",
)


@scenario
def scn_axis_children_keep_their_setters(m, out):
    mod = m.imp("chart.axis")

    class Hands:
        """A foreign element every child of which is `child`."""

        def __init__(self, child):
            self.child = child
            self.tag = m.imp("oxml.ns").qn("c:catAx")

        def get_or_add_delete_(self):
            return self.child

        def get_or_add_tickLblPos(self):
            return self.child

        def get_or_add_numFmt(self):
            return self.child

        def _add_lblOffset(self):
            return self.child

        def _remove_lblOffset(self):
            pass

        @property
        def scaling(self):
            return self.child

        def get_or_add_majorGridlines(self):
            return self.child

        def get_or_add_title(self):
            return self.child

        def get_or_add_tx_rich(self):
            return self.child

        @property
        def defRPr(self):
            return self.child

    enum = m.imp("enum.chart")
    writes = (
        ("ValueAxis", "visible", (True, False, 1, 0)),
        (
            "ValueAxis",
            "tick_label_position",
            (None, enum.XL_TICK_LABEL_POSITION.HIGH, 4, "q"),
        ),
        ("ValueAxis", "maximum_scale", (1, None, "x", 10**400)),
        ("ValueAxis", "minimum_scale", (2.5, None, "x")),
        ("TickLabels", "number_format", ("0.0", "", 5)),
        ("TickLabels", "number_format_is_linked", (True, None, 0, "x")),
        ("TickLabels", "offset", (50, 100, 2000, "x", True)),
    )
    for klass, name, values in writes:
        for i, text in enumerate(SWAPPED):
            for j, value in enumerate(values):
                child = parse_c(m, text)
                subject = getattr(mod, klass)(Hands(child))
                label = f"{name} child[{i}] value[{j}]"
                m.attempt(label, setattr, subject, name, value)
                m.record(f"{label} child", xml(child))
    for klass, name in (
        ("ValueAxis", "axis_title"),
        ("MajorGridlines", "format"),
        ("AxisTitle", "text_frame"),
        ("TickLabels", "font"),
        ("ValueAxis", "maximum_scale"),
        ("ValueAxis", "minimum_scale"),
    ):
        for i, text in enumerate(SWAPPED):
            child = parse_c(m, text)
            subject = getattr(mod, klass)(Hands(child))
            if klass == "AxisTitle":
                subject = mod.AxisTitle(Hands(child))
            m.attempt(
                f"{klass} {name} child[{i}]", lambda: shown(getattr(subject, name))
            )
            m.record(f"{klass} {name} child[{i}] xml", xml(child))


@scenario
def scn_axis_reads_self_as_upstream(m, out):
    mod = m.imp("chart.axis")
    log = []

    # `self._element`, `self._title`, `self._xAx` and `self._cross_xAx` as often as upstream
    for kind, member, value in ACTIONS:
        base = getattr(mod, CLASSES["labels" if "labels" in kind else kind])
        subjects = [made(m, kind) for _ in range(4)]
        elements = [subject._element for subject, _ in subjects]
        queue = list(elements)

        class Watched(base):
            def __getattribute__(self, attr, queue=queue):
                if not attr.startswith("__"):
                    log.append(attr)
                    if attr in ("_element", "_title", "_xAx") and queue:
                        return queue.pop(0) if len(queue) > 1 else queue[0]
                return super().__getattribute__(attr)

        subject = Watched(elements[0])
        del log[:]
        label = f"self {kind} {member}={value!s}"
        m.attempt(label, act, m, subject, member, value)
        m.record(f"{label} reads", [list(log), [xml(root) for _, root in subjects]])

    # a subclass's own crossing axis
    area, _, val = plot(m)
    other, cat, _ = plot(m, cat="<c:crosses val='min'/>")

    class Crossing(mod.ValueAxis):
        @property
        def _cross_xAx(self):
            log.append("_cross_xAx")
            return cat

    subject = Crossing(val)
    del log[:]
    m.record("own cross read", [subject.crosses, subject.crosses_at])
    for name, value in (
        ("crosses", m.imp("enum.chart").XL_AXIS_CROSSES.MAXIMUM),
        ("crosses", m.imp("enum.chart").XL_AXIS_CROSSES.CUSTOM),
        ("crosses_at", 5),
        ("crosses_at", None),
    ):
        setattr(subject, name, value)
        m.record(f"own cross {name}={value!s}", [list(log), xml(area), xml(other)])

    # module names are looked up when upstream looks them up
    names = (
        "AxisTitle",
        "ChartFormat",
        "MajorGridlines",
        "TickLabels",
        "Font",
        "TextFrame",
    )
    originals = {name: getattr(mod, name) for name in names}

    def stand_in(name, tag):
        def make(*args):
            return f"{tag} {name} {len(args)}"

        return make

    def swap(tag):
        for name in names:
            setattr(mod, name, stand_in(name, tag))

    class Swaps:
        """An element whose every member read or call replaces the module's classes."""

        def __getattr__(self, attr):
            if attr.startswith("__"):
                raise AttributeError(attr)
            if attr == "defRPr":
                swap("late")
                return "rpr"

            def call():
                swap("late")
                return "child"

            return call

    class SwapsOnRead(mod.ValueAxis):
        @property
        def _element(self):
            swap("late")
            return "element"

        @_element.setter
        def _element(self, value):
            pass

    class SwapsGridlines(mod.MajorGridlines):
        @property
        def _element(self):
            swap("late")
            return "element"

        @_element.setter
        def _element(self, value):
            pass

    class SwapsTitle(mod.AxisTitle):
        @property
        def _element(self):
            swap("late")
            return "element"

        @_element.setter
        def _element(self, value):
            pass

    for label, make, name in (
        ("axis_title", lambda: mod.ValueAxis(Swaps()), "axis_title"),
        ("axis format", lambda: SwapsOnRead(None), "format"),
        ("axis major_gridlines", lambda: SwapsOnRead(None), "major_gridlines"),
        ("axis tick_labels", lambda: SwapsOnRead(None), "tick_labels"),
        ("title format", lambda: SwapsTitle(None), "format"),
        ("title text_frame", lambda: mod.AxisTitle(Swaps()), "text_frame"),
        ("gridlines format", lambda: mod.MajorGridlines(Swaps()), "format"),
        ("labels font", lambda: mod.TickLabels(Swaps()), "font"),
    ):
        subject = make()
        swap("early")
        m.attempt(f"module {label}", lambda: str(getattr(subject, name)))
        for key, value in originals.items():
            setattr(mod, key, value)

    original = mod.ST_Orientation

    class Swapped:
        MAX_MIN = "minMax"
        MIN_MAX = "maxMin"

    mod.ST_Orientation = Swapped
    for value in (True, False):
        e = el(m, "catAx")
        mod.CategoryAxis(e).reverse_order = value
        m.record(
            f"orientation swapped {value}",
            [xml(e), mod.CategoryAxis(e).reverse_order],
        )
    mod.ST_Orientation = original

    # `qn` and the enum names, after the member read before them
    original_qn = mod.qn

    class Tagged:
        @property
        def tag(self):
            mod.qn = lambda name: "late"
            return "late"

        def _remove_lblOffset(self):
            log.append("removed")

    mod.qn = lambda name: "early"
    del log[:]
    m.attempt("qn late", setattr, mod.TickLabels(Tagged()), "offset", 100)
    m.record("qn late log", list(log))
    mod.qn = original_qn

    for name, member, enum_name in (
        ("XL_TICK_MARK", "major_tick_mark", "CROSS"),
        ("XL_TICK_MARK", "minor_tick_mark", "CROSS"),
        ("XL_TICK_LABEL_POSITION", "tick_label_position", "NEXT_TO_AXIS"),
        ("XL_AXIS_CROSSES", "crosses", "CUSTOM"),
    ):
        original = getattr(mod, name)
        swapped = type("Swapped", (), {enum_name: f"swapped {member}"})
        setattr(mod, name, swapped)
        e = el(m, "catAx")
        if member == "crosses":
            area, _, e = plot(m)
            m.attempt(f"{name} {member} read", lambda: mod.ValueAxis(e).crosses)
            m.attempt(
                f"{name} {member} write",
                setattr,
                mod.ValueAxis(e),
                member,
                f"swapped {member}",
            )
            m.record(f"{name} {member} xml", xml(area))
        else:
            m.attempt(f"{name} {member} read", getattr, mod.ValueAxis(e), member)
            m.attempt(
                f"{name} {member} write",
                setattr,
                mod.ValueAxis(e),
                member,
                f"swapped {member}",
            )
            m.record(f"{name} {member} xml", xml(e))
        setattr(mod, name, original)


@scenario
def scn_axis_upstream_inputs(m, out):
    """Every input of the fixtures of python-pptx's `chart/test_axis.py`."""
    mod = m.imp("chart.axis")
    enum = m.imp("enum.chart")
    mark, pos = enum.XL_TICK_MARK, enum.XL_TICK_LABEL_POSITION

    def axis_inputs(name, states, values):
        for tag in AXES:
            for state in states:
                e = el(m, tag, state)
                m.record(
                    f"{tag} {name} {state} get", shown(getattr(mod._BaseAxis(e), name))
                )
                for value in values:
                    e = el(m, tag, state)
                    setattr(mod._BaseAxis(e), name, value)
                    m.record(f"{tag} {name} {state} = {value!s}", xml(e))

    for line in ("major", "minor"):
        axis_inputs(
            f"has_{line}_gridlines", ("", f"<c:{line}Gridlines/>"), (True, False)
        )
        axis_inputs(
            f"{line}_tick_mark",
            (
                "",
                f"<c:{line}TickMark/>",
                *(f"<c:{line}TickMark val='{v}'/>" for v in ("out", "in", "cross")),
            ),
            (mark.INSIDE, mark.OUTSIDE, mark.CROSS),
        )
    axis_inputs("has_title", ("", "<c:title/>"), (True, False))
    for name, tag in (("maximum_scale", "max"), ("minimum_scale", "min")):
        axis_inputs(
            name,
            (
                "<c:scaling/>",
                *(
                    f"<c:scaling><c:{tag} val='{v}'/></c:scaling>"
                    for v in ("12.34", "42.24", "23.45", "34.56", "42.42", "45.67")
                ),
            ),
            (34.56, 42.42, 45.67, 56.78, None),
        )
    axis_inputs(
        "reverse_order",
        (
            "<c:scaling/>",
            "<c:scaling><c:orientation/></c:scaling>",
            "<c:scaling><c:orientation val='minMax'/></c:scaling>",
            "<c:scaling><c:orientation val='maxMin'/></c:scaling>",
        ),
        (False, True),
    )
    axis_inputs(
        "tick_label_position",
        (
            "",
            "<c:tickLblPos/>",
            *(f"<c:tickLblPos val='{v}'/>" for v in ("high", "low", "none", "nextTo")),
        ),
        (pos.HIGH, pos.LOW, pos.NEXT_TO_AXIS, pos.NONE, None),
    )
    axis_inputs(
        "visible",
        ("", "<c:delete/>", *(f"<c:delete val='{v}'/>" for v in ("0", "1", "false"))),
        (False, True),
    )
    for tag in AXES:
        for klass in ("format", "major_gridlines", "tick_labels", "axis_title"):
            e = el(m, tag, "")
            m.record(
                f"{tag} {klass}",
                [type(getattr(mod._BaseAxis(e), klass)).__name__, xml(e)],
            )
    m.attempt("foobar", setattr, mod._BaseAxis(None), "visible", "foobar")

    for state in ("", "<c:tx/>", "<c:tx><c:strRef/></c:tx>", "<c:tx><c:rich/></c:tx>"):
        e = parse_c(m, f"<c:title {{ns}}>{state}</c:title>")
        m.record(f"title {state}", mod.AxisTitle(e).has_text_frame)
        for value in (True, False):
            e = parse_c(m, f"<c:title {{ns}} a:b='c'>{state}</c:title>")
            mod.AxisTitle(e).has_text_frame = value
            m.record(f"title {state} = {value}", xml(e))
        e = parse_c(m, f"<c:title {{ns}}>{state}</c:title>")
        m.record(
            f"title {state} members",
            [
                type(mod.AxisTitle(e).format).__name__,
                type(mod.AxisTitle(e).text_frame).__name__,
                xml(e),
            ],
        )
    m.record(
        "types",
        [mod.CategoryAxis(None).category_type, mod.DateAxis(None).category_type],
    )
    for tag, state in (("valAx", ""), ("catAx", "<c:majorGridlines/>")):
        e = el(m, tag, state)
        m.record(
            f"gridlines {tag}",
            [type(mod.MajorGridlines(e).format).__name__, xml(e)],
        )

    for text in (
        "<c:txPr><a:p><a:pPr><a:defRPr/></a:pPr></a:p></c:txPr>",
        "",
        "<c:txPr><a:bodyPr/><a:p/></c:txPr>",
        "<c:txPr><a:bodyPr/><a:p><a:pPr/></a:p></c:txPr>",
    ):
        for tag in ("valAx", "catAx"):
            e = parse_c(m, f"<c:{tag} {{ns}} a:b='c'>{text}</c:{tag}>")
            m.record(
                f"font {tag} {text}",
                [type(mod.TickLabels(e).font).__name__, xml(e)],
            )
    for tag in ("catAx", "valAx"):
        for state, value in (
            ("", "General"),
            ("<c:numFmt formatCode='General'/>", "00.00"),
        ):
            e = el(m, tag, state)
            m.record(f"nf {tag} {state}", mod.TickLabels(e).number_format)
            mod.TickLabels(e).number_format = value
            m.record(f"nf {tag} {state} = {value}", xml(e))
        for state in (
            "",
            "<c:numFmt/>",
            "<c:numFmt sourceLinked='0'/>",
            "<c:numFmt sourceLinked='1'/>",
        ):
            e = el(m, tag, state)
            m.record(f"linked {tag} {state}", mod.TickLabels(e).number_format_is_linked)
            for value in (True, False, None):
                e = el(m, tag, state)
                mod.TickLabels(e).number_format_is_linked = value
                m.record(f"linked {tag} {state} = {value}", xml(e))
    for state in (
        "",
        *(
            f"<c:lblOffset{v}/>"
            for v in ("", " val='420'", " val='004'", " val='42%'", " val='02%'")
        ),
    ):
        e = el(m, "catAx", state)
        m.record(f"offset {state}", mod.TickLabels(e).offset)
        for value in (420, 100):
            e = el(m, "catAx", state)
            mod.TickLabels(e).offset = value
            m.record(f"offset {state} = {value}", xml(e))

    def crossing(inner, other="valAx", tag="valAx"):
        area = parse_c(
            m,
            f"<c:plotArea {{ns}}><c:{other}><c:axId val='42'/>{inner}</c:{other}>"
            f"<c:{tag}><c:crossAx val='42'/></c:{tag}></c:plotArea>",
        )
        return area, mod.ValueAxis(area.xpath('c:valAx[c:crossAx/@val="42"]')[0])

    crosses = enum.XL_AXIS_CROSSES
    for other, inner in (
        ("valAx", ""),
        ("catAx", "<c:crossesAt val='2.4'/>"),
        ("dateAx", "<c:crossesAt val='-1.2'/>"),
        ("catAx", "<c:crosses val='autoZero'/>"),
        ("valAx", "<c:crosses val='min'/>"),
    ):
        area, axis = crossing(inner, other)
        m.record(f"cross get {other} {inner}", [axis.crosses, axis.crosses_at])
    for other, inner, name, value in (
        ("valAx", "<c:crossesAt val='2.4'/>", "crosses", crosses.AUTOMATIC),
        ("catAx", "<c:crosses val='autoZero'/>", "crosses", crosses.MINIMUM),
        ("valAx", "<c:crosses val='min'/>", "crosses", crosses.CUSTOM),
        ("catAx", "<c:crossesAt val='2.4'/>", "crosses", crosses.CUSTOM),
        ("valAx", "", "crosses_at", 2.4),
        ("catAx", "<c:crosses val='min'/>", "crosses_at", 1.5),
        ("dateAx", "<c:crossesAt val='2.4'/>", "crosses_at", 1.5),
        ("catAx", "<c:crossesAt val='1.5'/>", "crosses_at", None),
    ):
        area, axis = crossing(inner, other)
        setattr(axis, name, value)
        m.record(f"cross set {other} {inner} {name}={value!s}", xml(area))
    for name, tag, states, values in (
        ("major_unit", "majorUnit", ("4.2", "42.0"), (42, None, 24.0)),
        ("minor_unit", "minorUnit", ("2.4", "36.0"), (36, None, 12.6)),
    ):
        for state in ("", *(f"<c:{tag} val='{v}'/>" for v in states)):
            e = el(m, "valAx", state)
            m.record(f"{name} {state} get", getattr(mod.ValueAxis(e), name))
            for value in values:
                e = el(m, "valAx", state)
                setattr(mod.ValueAxis(e), name, value)
                m.record(f"{name} {state} = {value!s}", xml(e))


# every element method upstream's own element methods may call by name
LEAVES = (
    "find",
    "findall",
    "remove",
    "append",
    "addprevious",
    "get",
    "set",
    "xpath",
    "getparent",
    "insert_element_before",
    "first_child_found_in",
    "remove_all",
)
CHILDREN = (
    "delete_",
    "majorGridlines",
    "minorGridlines",
    "title",
    "numFmt",
    "majorTickMark",
    "minorTickMark",
    "tickLblPos",
    "txPr",
    "crosses",
    "crossesAt",
    "majorUnit",
    "minorUnit",
    "lblOffset",
    "orientation",
    "max",
    "min",
    "tx",
    "rich",
    "strRef",
    "pPr",
    "defRPr",
)
NAMES = LEAVES + tuple(
    f"{prefix}{child}"
    for child in CHILDREN
    for prefix in ("_add_", "_new_", "_insert_", "_remove_", "get_or_add_")
)

FULL_VAL = (
    "<c:delete val='0'/><c:majorGridlines/><c:minorGridlines/><c:title><c:tx><c:rich>"
    "<a:bodyPr/><a:p/></c:rich></c:tx></c:title><c:numFmt formatCode='0' sourceLinked='1'/>"
    "<c:majorTickMark val='out'/><c:minorTickMark val='in'/><c:tickLblPos val='low'/>"
    "<c:txPr><a:bodyPr/><a:p><a:pPr><a:defRPr/></a:pPr></a:p></c:txPr>"
)
DEEP_STATES = ("bare", "full", "half")
# python-pptx registers no element class for these, so nothing can be assigned on one
PLAIN = (
    "axId",
    "extLst",
    "axPos",
    "minorGridlines",
    "strRef",
    "auto",
    "crossBetween",
    "dispUnits",
    "tickLblSkip",
    "lstStyle",
)


def deep(m, kind, state):
    """`(subject, root element)` for one action over a tree in which the children are absent,
    present, or present without their own children."""
    mod = m.imp("chart.axis")
    full = state == "full"
    if kind == "title":
        inner = {
            "bare": "",
            "full": "<c:tx><c:rich><a:p/></c:rich></c:tx><c:layout/>",
            "half": "<c:tx><c:strRef/></c:tx><c:layout/>",
        }[state]
        e = parse_c(m, f"<c:title {{ns}}>{inner}</c:title>")
        return mod.AxisTitle(e), e
    scaling = "<c:scaling/>"
    if full:
        scaling = (
            "<c:scaling><c:orientation val='maxMin'/><c:max val='9'/><c:min val='1'/>"
            "<c:extLst/></c:scaling>"
        )
    if kind == "category labels":
        inner = {
            "bare": "",
            "full": FULL_VAL + "<c:crossAx val='1'/><c:lblOffset val='40'/>",
            "half": "<c:numFmt/><c:txPr><a:bodyPr/><a:p/></c:txPr><c:lblOffset/>",
        }[state]
        e = el(m, "catAx", f"{scaling}{inner}<c:tickLblSkip val='1'/>")
        return mod.TickLabels(e), e
    val = {
        "bare": "",
        "full": FULL_VAL,
        "half": "<c:delete/><c:title/><c:numFmt/><c:majorTickMark/><c:tickLblPos/>"
        "<c:txPr><a:bodyPr/><a:p><a:pPr/></a:p></c:txPr>",
    }[state]
    units = "<c:majorUnit val='5'/><c:minorUnit val='1'/>" if full else ""
    cross = {
        "bare": "",
        "full": "<c:crosses val='max'/>",
        "half": "<c:crossesAt val='3'/>",
    }
    area = parse_c(
        m,
        f"<c:plotArea {{ns}}><c:catAx><c:axId val='1'/><c:scaling/><c:crossAx val='2'/>"
        f"{cross[state]}<c:auto/></c:catAx><c:valAx><c:axId val='2'/>{scaling}{val}"
        f"<c:crossAx val='1'/><c:crossBetween/>{units}<c:dispUnits/></c:valAx></c:plotArea>",
    )
    axis = area[1]
    if kind == "labels":
        return mod.TickLabels(axis), area
    if kind == "gridlines":
        return mod.MajorGridlines(axis), area
    return mod.ValueAxis(axis), area


DEEP_ACTIONS = (
    *ACTIONS,
    ("axis", "maximum_scale", 4),
    ("axis", "minimum_scale", ()),
    ("axis", "visible", ()),
    ("axis", "major_tick_mark", "OUTSIDE"),
    ("labels", "number_format_is_linked", False),
)


def quietly(run):
    """Runs `run` and drops what it answers or raises."""
    try:
        run()
    except Exception:  # noqa: BLE001, S110 - the recorded run repeats it
        pass


def stand_in(log, answer, index, name, original):
    def called(*args, **kwargs):
        log.append(f"{index}.{name}({len(args)},{sorted(kwargs)})")
        if answer == "raise":
            raise RuntimeError(f"replacement {index}.{name}")
        if answer is None:
            return original(*args, **kwargs)
        original(*args, **kwargs)
        return answer

    return called


# element members rusty_pptx does not expose on these elements (DIV-073): they can be assigned,
# but there is no original to call through
HIDDEN = {
    "p": ("_add_pPr", "_insert_pPr", "_new_pPr", "_remove_pPr", "get_or_add_pPr"),
    "pPr": (
        "_add_defRPr",
        "_insert_defRPr",
        "_new_defRPr",
        "_remove_defRPr",
        "get_or_add_defRPr",
    ),
}


def instrument(m, root, log, name, answer=None):
    """Assigns on every element of the tree that has the method `name` a stand-in which logs the
    call and then calls the original, raises (`answer` "raise") or answers `answer`. The
    elements are returned to hold them. One name at a time: the original of a method does not
    call other assigned names on rusty_pptx."""
    elements = [root, *root.xpath(".//*")]
    for index, element in enumerate(elements):
        tag = element.tag.split("}")[1]
        if name in HIDDEN.get(tag, ()):
            if answer != "raise":
                continue
            original = None
        elif tag in PLAIN or not hasattr(element, name):
            continue
        else:
            original = getattr(element, name)
        setattr(element, name, stand_in(log, answer, index, name, original))
    return elements


@scenario
def scn_axis_nested_element_methods(m, out):
    """Every action with one element method replaced at a time, on every element of its tree:
    called through, raising, and for `get` answering another text."""
    for kind, member, value in DEEP_ACTIONS:
        for state in DEEP_STATES:
            for name in NAMES:
                log = []
                subject, root = deep(m, kind, state)
                held = instrument(m, root, log, name, "raise")
                quietly(lambda: act(m, subject, member, value))
                if not log:
                    continue
                answers = (
                    (None, "raise", "7", "1") if name == "get" else (None, "raise")
                )
                for answer in answers:
                    del log[:]
                    subject, root = deep(m, kind, state)
                    held = instrument(m, root, log, name, answer)
                    label = f"{kind} {member}={value!s} {state} {name} {answer}"
                    m.attempt(label, act, m, subject, member, value)
                    m.record(f"{label} calls", [list(log), xml(root), len(held)])


def converting_values(m, hook):
    """`(member, value)` for every setter that converts: the value calls `hook(asked)` each
    time upstream asks it something."""
    enum = m.imp("enum.chart")

    def number(base, given, answers):
        body = {}
        for name, answer in answers.items():

            def method(self, *args, name=name, answer=answer):
                hook(name)
                if answer is NotImplemented:
                    return getattr(base, name)(self, *args)
                return answer

            body[name] = method
        if "__eq__" in body:
            body["__hash__"] = body.get("__hash__", base.__hash__)
        return type(f"Asked_{base.__name__}", (base,), body)(given)

    class Truth:
        def __eq__(self, other):
            return True

        __hash__ = None

        def __bool__(self):
            hook("__bool__")
            return True

    class Claims:
        @property
        def __class__(self):
            hook("__class__")
            return str

        def __repr__(self):
            return "Claims()"

    def asked(member):
        given = int(member)
        return number(
            int, given, {"__eq__": NotImplemented, "__hash__": NotImplemented}
        )

    return (
        ("visible", Truth()),
        ("has_major_gridlines", Truth()),
        ("has_minor_gridlines", Truth()),
        ("has_title", Truth()),
        ("reverse_order", Truth()),
        ("has_text_frame", Truth()),
        ("major_tick_mark", asked(enum.XL_TICK_MARK.INSIDE)),
        ("minor_tick_mark", asked(enum.XL_TICK_MARK.CROSS)),
        ("minor_tick_mark", number(int, 3, {"__eq__": False})),
        ("tick_label_position", asked(enum.XL_TICK_LABEL_POSITION.HIGH)),
        ("crosses", asked(enum.XL_AXIS_CROSSES.MAXIMUM)),
        ("crosses", asked(enum.XL_AXIS_CROSSES.CUSTOM)),
        ("crosses_at", number(float, 2, {"__float__": 2.5})),
        ("maximum_scale", number(float, 2, {"__float__": 2.5})),
        ("minimum_scale", number(int, 2, {"__float__": 2.5})),
        ("major_unit", number(float, 2, {"__float__": 2.5})),
        ("major_unit", number(int, 2, {"__le__": False})),
        ("minor_unit", number(float, 2, {"__le__": False, "__float__": 2.5})),
        ("offset", number(int, 50, {"__str__": "50"})),
        ("offset", number(int, 60, {"__eq__": False, "__lt__": False})),
        ("offset", number(int, 60, {"__eq__": True})),
        ("number_format", Claims()),
        ("number_format_is_linked", number(int, 1, {"__eq__": False})),
        ("number_format_is_linked", number(int, 1, {"__eq__": True})),
    )


KIND_OF = {name: kind for kind, name in SETTERS}


@scenario
def scn_axis_conversion_replaces_methods(m, out):
    """One method is assigned from inside the value's conversion, so upstream looks it up after
    the member has already chosen how to write."""
    count = len(converting_values(m, lambda asked: None))
    for i in range(count):
        for state in DEEP_STATES:
            for name in (None, *NAMES):
                log, asked, tree, held, chosen = [], [], [None], [], [None]

                def hook(question):
                    asked.append(question)
                    if name and not held and tree[0] is not None:
                        held.append(instrument(m, tree[0], log, name, chosen[0]))

                def prepare():
                    for found in (log, asked, held):
                        del found[:]
                    tree[0] = None
                    member, value = converting_values(m, hook)[i]
                    subject, tree[0] = deep(m, KIND_OF[member], state)
                    return subject, member, value

                chosen[0] = "raise"
                subject, member, value = prepare()
                quietly(lambda: setattr(subject, member, value))
                if name and not log:
                    continue
                # a replaced adder called through converts the value itself, in the element
                # layer, which asks it less than python-pptx's adder does
                through = not (name and name.startswith("_add_"))
                answers = ((None,) if through else ()) + ("raise",)
                for answer in answers if name else (None,):
                    chosen[0] = answer
                    subject, member, value = prepare()
                    label = f"{member}[{i}] {state} {name} {answer}"
                    m.attempt(label, setattr, subject, member, value)
                    m.record(f"{label} calls", [list(asked), list(log), xml(tree[0])])


@scenario
def scn_axis_module_bindings(m, out):
    """Which binding each library reads, and when: the names of `pptx.chart.axis`, and the
    classes the element layer captured when it was imported."""
    from types import SimpleNamespace

    mod = m.imp("chart.axis")
    enum = m.imp("enum.chart")
    original = mod.ST_Orientation
    m.record(
        "orientation export",
        [original.MAX_MIN, original.MIN_MAX, list(original._members)],
    )
    mod.ST_Orientation = SimpleNamespace(MAX_MIN="changed", MIN_MAX="other")
    stand_in = SimpleNamespace(orientation="changed")
    axis = mod.ValueAxis(stand_in)
    m.record("replaced read", axis.reverse_order)
    for value in (True, False):
        axis.reverse_order = value
        m.record(f"replaced write {value}", stand_in.orientation)
    e = el(m, "catAx", "<c:scaling><c:orientation val='maxMin'/></c:scaling>")
    axis = mod.CategoryAxis(e)
    m.record("replaced over element", axis.reverse_order)
    for value in (True, False):
        label = f"replaced element write {value}"
        m.attempt(label, setattr, axis, "reverse_order", value)
        m.record(f"{label} xml", xml(e))
    mod.ST_Orientation = original

    class Reading:
        @property
        def orientation(self):
            mod.ST_Orientation = SimpleNamespace(MAX_MIN="late")
            return "late"

    m.record("looked up after the element", mod.ValueAxis(Reading()).reverse_order)
    mod.ST_Orientation = original

    # the class the element layer captured: its attributes are read at the call
    saved = (original.MAX_MIN, original.MIN_MAX)
    original.MAX_MIN = "minMax"
    for value in (True, False):
        e = el(m, "catAx", "<c:scaling><c:orientation val='maxMin'/></c:scaling>")
        axis = mod.CategoryAxis(e)
        m.attempt(f"patched attribute {value}", setattr, axis, "reverse_order", value)
        m.record(f"patched attribute {value} xml", [xml(e), axis.reverse_order])
    original.MAX_MIN, original.MIN_MAX = saved

    names = ("XL_TICK_MARK", "XL_TICK_LABEL_POSITION", "XL_AXIS_CROSSES")
    writes = (
        ("major_tick_mark", 3),
        ("minor_tick_mark", 4),
        ("tick_label_position", -4127),
        ("crosses", 2),
    )
    reads = ("major_tick_mark", "minor_tick_mark", "tick_label_position", "crosses")

    def boom(*args):
        raise RuntimeError("replaced export")

    def axis_over():
        area, _, val = plot(
            m,
            cat="<c:crosses val='min'/>",
            val="<c:majorTickMark val='in'/><c:minorTickMark val='out'/>"
            "<c:tickLblPos val='high'/>",
        )
        return area, mod.ValueAxis(val)

    def round_trip(label):
        for name in reads:
            _, axis = axis_over()
            m.attempt(f"{label} read {name}", lambda: shown(getattr(axis, name)))
        for name, value in writes:
            area, axis = axis_over()
            m.attempt(f"{label} write {name}", setattr, axis, name, value)
            m.record(f"{label} write {name} xml", xml(area))

    round_trip("as shipped")
    exports = {name: getattr(enum, name) for name in names}
    for name in names:
        setattr(enum, name, boom)
    round_trip("export replaced")
    for name, cls in exports.items():
        setattr(enum, name, cls)

    log = []
    for name in names:

        def patched_to(klass, value, name=name):
            log.append(f"to_xml {name} {int(value)}")
            return f"patched-{name}"

        def patched_from(klass, text, name=name):
            log.append(f"from_xml {name} {text}")
            return f"read-{name}"

        exports[name].to_xml = classmethod(patched_to)
        exports[name].from_xml = classmethod(patched_from)
    round_trip("methods patched")
    m.record("methods patched log", list(log))
    for name in names:
        exports[name].to_xml = classmethod(lambda klass, value: 7)
    round_trip("to_xml answers a number")

    def refuse(klass, value):
        raise RuntimeError("patched refusal")

    for name in names:
        exports[name].to_xml = classmethod(refuse)
    round_trip("to_xml refuses")
    for name in names:
        del exports[name].to_xml
        del exports[name].from_xml
    round_trip("restored")


@scenario
def scn_axis_constructors_look_up_their_class(m, out):
    mod = m.imp("chart.axis")
    for name in ("_BaseAxis", "AxisTitle", "MajorGridlines", "TickLabels"):
        cls = getattr(mod, name)

        class Under(cls):
            pass

        class Other:
            pass

        def built(klass):
            return sorted(k for k in vars(klass(None)) if k != "_element")

        for label, bound in (
            ("int", int),
            ("subclass", Under),
            ("unrelated", Other),
            ("number", 1),
            ("object", object),
        ):
            setattr(mod, name, bound)
            m.attempt(f"{name} {label}", built, cls)
            m.attempt(f"{name} {label} subclass", built, Under)
            setattr(mod, name, cls)
        m.record(f"{name} restored", built(cls))
    saved = mod._BaseAxis
    mod._BaseAxis = int
    m.attempt("value axis under int", lambda: type(mod.ValueAxis(None)).__name__)
    mod._BaseAxis = saved
