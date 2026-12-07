"""`pptx.chart.axis`'s classes as objects, and re-entered through the user code each member
reaches. Every case runs in its own subprocess on python-pptx and on rusty_pptx: with a
generator, `map`, `islice` or a subclass between the levels, at every recursion limit, the outcome
is python-pptx's (an answer, or `RecursionError`) and the process exits normally. On 3.13 the
levels reached at limits 1000 and 3000 are python-pptx's, except in the one cell DIV-135 records."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from oracle.reentry import oracle_recursed

ROOT = Path(__file__).resolve().parents[2]

OBJECTS = """
import gc, importlib, json, weakref

lib = {lib!r}
mod = importlib.import_module(lib + ".chart.axis")
oxml = importlib.import_module(lib + ".oxml")
ns = importlib.import_module(lib + ".oxml.ns").nsdecls("c", "a")
gc.disable()


def parse(text):
    return oxml.parse_xml(text.replace("NS", ns))


def error(fn):
    try:
        fn()
    except Exception as exc:
        return [type(exc).__name__, str(exc).replace(lib, "LIB")]
    return None


def axis():
    return mod.ValueAxis(parse("<c:valAx NS><c:scaling/></c:valAx>"))


LAZY = (
    ("axis format", axis, "format"),
    ("axis major_gridlines", axis, "major_gridlines"),
    ("axis tick_labels", axis, "tick_labels"),
    ("title format", lambda: axis().axis_title, "format"),
    ("gridlines format", lambda: axis().major_gridlines, "format"),
    ("labels font", lambda: axis().tick_labels, "font"),
)


def lazy_facts():
    out = {{}}
    for name, make, member in LAZY:
        subject = make()
        value = getattr(subject, member)
        out[name] = [
            getattr(subject, member) is value,
            member in vars(subject),
            error(lambda: setattr(subject, member, value)),
            error(lambda: delattr(subject, member)),
            getattr(subject, member) is value,
        ]
    return out


def title_facts():
    subject = axis()
    first = subject.axis_title
    second = subject.axis_title
    frame = first.text_frame
    frame.text = "before"
    subject.has_title = False
    first.has_text_frame = False
    first.text_frame.text = "after"
    return [
        first is second,
        first == second,
        first != second,
        error(lambda: hash(first)),
        error(lambda: hash(subject.major_gridlines)),
        first.has_text_frame,
        first.text_frame.text,
        frame.text,
        subject.has_title,
        subject.axis_title == first,
    ]


def gridlines_facts():
    subject = axis()
    lines = subject.major_gridlines
    form = lines.format
    subject.has_major_gridlines = False
    form.fill.solid()
    return [lines.format is form, subject.has_major_gridlines, form.fill.type == 1]


def identity_facts():
    first = axis()
    element = first._element
    other = mod.ValueAxis(element)
    labels = first.tick_labels
    return [
        first == first,
        first == other,
        len({{first, other}}),
        first._element is first._xAx,
        labels._element is element,
        len({{labels, mod.TickLabels(element)}}),
        mod.MajorGridlines(element) == first.major_gridlines,
        weakref.ref(first)() is first,
        weakref.ref(labels)() is labels,
        weakref.ref(first.axis_title) is not None,
    ]


def cycles():
    def made(build):
        return weakref.ref(build())

    def axis_itself():
        subject = axis()
        subject.me = subject
        return subject

    def through(member):
        def build():
            subject = axis()
            getattr(subject, member).back = subject
            return subject

        return build

    def title_cycle():
        subject = axis().axis_title
        subject.format.back = subject
        return subject

    def gridlines_cycle():
        subject = axis().major_gridlines
        subject.format.back = subject
        return subject

    def font_cycle():
        subject = axis().tick_labels
        subject.font.back = subject
        return subject

    def element_cycle():
        class Holder:
            pass

        holder = Holder()
        subject = mod.ValueAxis(holder)
        holder.back = subject
        return subject

    def title_element_cycle():
        class Holder:
            pass

        holder = Holder()
        subject = mod.AxisTitle(holder)
        holder.back = subject
        return subject

    def labels_element_cycle():
        class Holder:
            pass

        holder = Holder()
        subject = mod.TickLabels(holder)
        holder.back = subject
        return subject

    refs = {{
        "axis": made(axis_itself),
        "axis and its format": made(through("format")),
        "axis and its gridlines": made(through("major_gridlines")),
        "axis and its labels": made(through("tick_labels")),
        "title and its format": made(title_cycle),
        "gridlines and their format": made(gridlines_cycle),
        "labels and their font": made(font_cycle),
        "axis through its element": made(element_cycle),
        "title through its element": made(title_element_cycle),
        "labels through their element": made(labels_element_cycle),
    }}
    gc.collect()
    return {{key: ref() is None for key, ref in refs.items()}}


print(json.dumps({{
    "lazy": lazy_facts(),
    "title": title_facts(),
    "gridlines": gridlines_facts(),
    "identity": identity_facts(),
    "cycles": cycles(),
}}))
"""


def child(script, **format):
    return subprocess.run(
        [sys.executable, "-c", script.format(**format)],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
        cwd=str(ROOT),
    )


@pytest.fixture(scope="module")
def facts():
    out = {}
    for lib in ("pptx", "rusty_pptx"):
        done = child(OBJECTS, lib=lib)
        assert done.returncode == 0, (lib, done.returncode, done.stderr[-800:])
        out[lib] = json.loads(done.stdout.splitlines()[-1])
    return out


@pytest.mark.parametrize("fact", ["lazy", "title", "gridlines", "identity"])
def test_axis_objects_behave_like_upstream(facts, fact):
    assert facts["rusty_pptx"][fact] == facts["pptx"][fact]


def test_every_axis_cycle_is_collected_like_upstream(facts):
    assert all(facts["pptx"]["cycles"].values()), facts["pptx"]["cycles"]
    assert facts["rusty_pptx"]["cycles"] == facts["pptx"]["cycles"]


SCRIPT = """
import importlib, itertools, sys
incoming = sys.getrecursionlimit()
sys.setrecursionlimit({limit})
root = {root!r}
mod = importlib.import_module(root + ".chart.axis")
parse = importlib.import_module(root + ".oxml").parse_xml
ns = importlib.import_module(root + ".oxml.ns").nsdecls("c", "a")
CASE = {case!r}
via = {via!r}
reached = [0]


def via_call(fn):
    if via == "direct":
        return fn()
    if via == "generator":
        return next(iter(fn() for _ in [0]))
    if via == "map":
        return next(iter(map(lambda _: fn(), [0])))
    if via == "islice":
        return next(itertools.islice((fn() for _ in [0]), 1))

    class Through:
        def __call__(self):
            return fn()

    class Sub(Through):
        def __call__(self):
            return super().__call__()

    return Sub()()


def element(text):
    return parse(text.replace("NS", ns))


def step():
    reached[0] += 1
    return via_call(ACT)


class Foreign:
    # an element whose every member re-enters

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return step()


class Truthy:
    def __bool__(self):
        step()
        return True


class Equal:
    def __init__(self, answer):
        self.answer = answer

    def __eq__(self, other):
        step()
        return self.answer

    __hash__ = None


class Negated:
    # passes `value in (True, False)`, then re-enters from `not value`
    def __eq__(self, other):
        return True

    __hash__ = None

    def __bool__(self):
        step()
        return True


class Refused:
    def __eq__(self, other):
        return False

    __hash__ = None

    def __str__(self):
        step()
        return "refused"


class Late:
    # equal to nothing it is asked first, so the question that recurses is the later one
    def __init__(self, first):
        self.first = first

    def __eq__(self, other):
        if other == self.first and type(other) is type(self.first):
            return False
        step()
        return True

    __hash__ = None


class Member:
    def __init__(self, code, default):
        self.code, self.default = code, default

    def __eq__(self, other):
        if getattr(other, "name", "") == self.default:
            return False
        step()
        return other == self.code

    def __hash__(self):
        return hash(self.code)


class Halved(float):
    def __float__(self):
        step()
        return 0.5


class Kind:
    def __init__(self, kind):
        self.kind = kind

    @property
    def __class__(self):
        step()
        return self.kind

    def __float__(self):
        return 0.5


class Positive(int):
    def __le__(self, other):
        step()
        return False


class Named(int):
    def __le__(self, other):
        return True

    def __str__(self):
        step()
        return "named"


class Floated(int):
    def __le__(self, other):
        return False

    def __float__(self):
        step()
        return 2.0


class Hundred(int):
    def __eq__(self, other):
        step()
        return False

    __hash__ = int.__hash__


class Second(int):
    asked = 0

    def __eq__(self, other):
        self.asked += 1
        if self.asked == 1:
            return False
        step()
        return False

    __hash__ = int.__hash__


class Ranged(int):
    def __lt__(self, other):
        step()
        return False


class Texted(int):
    def __str__(self):
        step()
        return "5"


class Linked(mod.TickLabels):
    @property
    def number_format_is_linked(self):
        return True

    @number_format_is_linked.setter
    def number_format_is_linked(self, value):
        step()


class OwnElement(mod.ValueAxis):
    @property
    def _element(self):
        return step()

    @_element.setter
    def _element(self, value):
        pass


class OwnCross(mod.ValueAxis):
    @property
    def _cross_xAx(self):
        return step()


AREA = (
    "<c:plotArea NS><c:catAx><c:axId val='1'/><c:scaling/><c:crossAx val='2'/></c:catAx>"
    "<c:valAx><c:axId val='2'/><c:scaling/><c:crossAx val='1'/></c:valAx></c:plotArea>"
)
area = element(AREA)
value_element = area[1]
category_element = element("<c:catAx NS><c:scaling/></c:catAx>")
title_element = element("<c:title NS/>")


# made once, so a level holds no constructor's frames
value = mod.ValueAxis(value_element)
labels = mod.TickLabels(category_element)
title = mod.AxisTitle(title_element)


def write(subject, name, given):
    return lambda: setattr(subject, name, given())


linked = Linked(category_element)

ACTS = {{
    "visible_read": lambda: mod.ValueAxis(Foreign()).visible,
    "gridlines_read": lambda: mod.ValueAxis(Foreign()).has_major_gridlines,
    "title_read": lambda: mod.ValueAxis(Foreign()).axis_title,
    "mark_read": lambda: mod.ValueAxis(Foreign()).major_tick_mark,
    "position_read": lambda: mod.ValueAxis(Foreign()).tick_label_position,
    "scale_read": lambda: mod.ValueAxis(Foreign()).maximum_scale,
    "order_read": lambda: mod.ValueAxis(Foreign()).reverse_order,
    "crosses_read": lambda: mod.ValueAxis(Foreign()).crosses,
    "crosses_at_read": lambda: mod.ValueAxis(Foreign()).crosses_at,
    "unit_read": lambda: mod.ValueAxis(Foreign()).major_unit,
    "gridlines_format": lambda: mod.MajorGridlines(Foreign()).format,
    "font": lambda: mod.TickLabels(Foreign()).font,
    "format_code_read": lambda: mod.TickLabels(Foreign()).number_format,
    "linked_read": lambda: mod.TickLabels(Foreign()).number_format_is_linked,
    "offset_read": lambda: mod.TickLabels(Foreign()).offset,
    "offset_tag": lambda: setattr(mod.TickLabels(Foreign()), "offset", 5),
    "tf_read": lambda: mod.AxisTitle(Foreign()).has_text_frame,
    "text_frame": lambda: mod.AxisTitle(Foreign()).text_frame,
    "own_element": lambda: OwnElement(None).has_title,
    "own_cross": lambda: OwnCross(None).crosses,
    "own_format": lambda: OwnElement(None).format,
    "visible_in": write(value, "visible", lambda: Equal(True)),
    "visible_not": write(value, "visible", Negated),
    "visible_text": write(value, "visible", Refused),
    "gridlines_bool": write(value, "has_major_gridlines", Truthy),
    "title_bool": write(value, "has_title", Truthy),
    "order_bool": write(value, "reverse_order", Truthy),
    "tf_bool": write(title, "has_text_frame", Truthy),
    "mark_default": write(value, "major_tick_mark", lambda: Equal(True)),
    "mark_member": write(value, "minor_tick_mark", lambda: Member(3, "CROSS")),
    "position_default": write(value, "tick_label_position", lambda: Equal(True)),
    "position_member": write(value, "tick_label_position", lambda: Member(-4127, "x")),
    "scale_float": write(value, "maximum_scale", lambda: Halved(1)),
    "scale_class": write(value, "minimum_scale", lambda: Kind(float)),
    "crosses_eq": write(value, "crosses", lambda: Equal(False)),
    "crosses_member": write(value, "crosses", lambda: Member(2, "CUSTOM")),
    "crosses_at_float": write(value, "crosses_at", lambda: Halved(1)),
    "crosses_at_class": write(value, "crosses_at", lambda: Kind(float)),
    "unit_class": write(value, "major_unit", lambda: Kind(float)),
    "unit_le": write(value, "major_unit", lambda: Positive(2)),
    "unit_text": write(value, "minor_unit", lambda: Named(2)),
    "unit_float": write(value, "major_unit", lambda: Floated(2)),
    "offset_default": write(labels, "offset", lambda: Hundred(5)),
    "offset_attribute": write(labels, "offset", lambda: Second(5)),
    "offset_range": write(labels, "offset", lambda: Ranged(5)),
    "offset_text": write(labels, "offset", lambda: Texted(5)),
    "offset_class": write(labels, "offset", lambda: Kind(str)),
    "format_linked": write(linked, "number_format", lambda: "0"),
    "format_class": write(labels, "number_format", lambda: Kind(int)),
    "linked_default": write(labels, "number_format_is_linked", lambda: Equal(True)),
    "linked_in": write(labels, "number_format_is_linked", lambda: Late(None)),
    "linked_text": write(labels, "number_format_is_linked", Refused),
}}
ACT = ACTS[CASE]

try:
    ACT()
    outcome = "answer"
except BaseException as exc:
    outcome = type(exc).__name__
finally:
    sys.setrecursionlimit(incoming)
print(outcome)
print("depth", reached[0])
print("finished")
"""

CASES = (
    "visible_read",
    "gridlines_read",
    "title_read",
    "mark_read",
    "position_read",
    "scale_read",
    "order_read",
    "crosses_read",
    "crosses_at_read",
    "unit_read",
    "gridlines_format",
    "font",
    "format_code_read",
    "linked_read",
    "offset_read",
    "offset_tag",
    "tf_read",
    "text_frame",
    "own_element",
    "own_cross",
    "own_format",
    "visible_in",
    "visible_not",
    "visible_text",
    "gridlines_bool",
    "title_bool",
    "order_bool",
    "tf_bool",
    "mark_default",
    "mark_member",
    "position_default",
    "position_member",
    "scale_float",
    "scale_class",
    "crosses_eq",
    "crosses_member",
    "crosses_at_float",
    "crosses_at_class",
    "unit_class",
    "unit_le",
    "unit_text",
    "unit_float",
    "offset_default",
    "offset_attribute",
    "offset_range",
    "offset_text",
    "offset_class",
    "format_linked",
    "format_class",
    "linked_default",
    "linked_in",
    "linked_text",
)

SWEEP = """
import importlib, json, sys
lib = {lib!r}
mod = importlib.import_module(lib + ".chart.axis")
enum = importlib.import_module(lib + ".enum.chart")
parse = importlib.import_module(lib + ".oxml").parse_xml
ns = importlib.import_module(lib + ".oxml.ns").nsdecls("c", "a")
MARK, POSITION, CROSSES = (
    enum.XL_TICK_MARK,
    enum.XL_TICK_LABEL_POSITION,
    enum.XL_AXIS_CROSSES,
)

FULL = (
    "<c:scaling><c:orientation val='maxMin'/><c:max val='9'/><c:min val='1'/></c:scaling>"
    "<c:delete val='0'/><c:majorGridlines/><c:minorGridlines/><c:title><c:tx><c:rich>"
    "<a:bodyPr/><a:p/></c:rich></c:tx></c:title><c:numFmt formatCode='0' sourceLinked='1'/>"
    "<c:majorTickMark val='out'/><c:minorTickMark val='in'/><c:tickLblPos val='low'/>"
    "<c:txPr><a:bodyPr/><a:p><a:pPr><a:defRPr/></a:pPr></a:p></c:txPr>"
)
HALF = "<c:scaling/><c:txPr><a:bodyPr/><a:p/></c:txPr><c:title><c:tx/></c:title>"
CROSS = {{"bare": "", "full": "<c:crosses val='max'/>", "half": "<c:crossesAt val='3'/>"}}


def tree(kind, state):
    if kind == "title":
        inner = {{
            "bare": "",
            "full": "<c:tx><c:rich><a:p/></c:rich></c:tx><c:layout/>",
            "half": "<c:tx><c:strRef/></c:tx><c:layout/>",
        }}[state]
        e = parse("<c:title %s>%s</c:title>" % (ns, inner))
        return mod.AxisTitle(e), e
    body = {{"bare": "<c:scaling/>", "full": FULL, "half": HALF}}[state]
    if kind == "category labels":
        offset = {{"bare": "", "full": "<c:lblOffset val='40'/>", "half": "<c:lblOffset/>"}}
        e = parse(
            "<c:catAx %s>%s<c:crossAx val='1'/>%s</c:catAx>" % (ns, body, offset[state])
        )
        return mod.TickLabels(e), e
    units = "<c:majorUnit val='5'/><c:minorUnit val='1'/>" if state == "full" else ""
    area = parse(
        "<c:plotArea %s><c:catAx><c:axId val='1'/><c:scaling/><c:crossAx val='2'/>%s"
        "</c:catAx><c:valAx><c:axId val='2'/>%s<c:crossAx val='1'/>%s</c:valAx>"
        "</c:plotArea>" % (ns, CROSS[state], body, units)
    )
    classes = {{"labels": mod.TickLabels, "gridlines": mod.MajorGridlines}}
    return classes.get(kind, mod.ValueAxis)(area[1]), area


def writes(name, *values):
    return [
        ("%s %s=%s" % (kind, name, getattr(v, "name", v)), kind, name, v)
        for kind in [KIND.get(name, "axis")]
        for v in values
    ]


KIND = {{
    "number_format": "labels",
    "number_format_is_linked": "labels",
    "offset": "category labels",
    "has_text_frame": "title",
}}
READ = object()
ACTIONS = [
    *writes("has_major_gridlines", True, False),
    *writes("has_minor_gridlines", True, False),
    *writes("has_title", True, False),
    *writes("visible", True, False),
    *writes("major_tick_mark", MARK.INSIDE, MARK.CROSS, 99),
    *writes("minor_tick_mark", MARK.OUTSIDE),
    *writes("tick_label_position", POSITION.HIGH, None, 99),
    *writes("maximum_scale", 3, None, "x"),
    *writes("minimum_scale", 2.5),
    *writes("reverse_order", True, False),
    *writes("crosses", CROSSES.MINIMUM, CROSSES.CUSTOM, 99),
    *writes("crosses_at", 3, None),
    *writes("major_unit", 3, None, -1),
    *writes("minor_unit", 2),
    *writes("number_format", "0.0", 5),
    *writes("number_format_is_linked", True, None, "x"),
    *writes("offset", 7, 100, 2000),
    *writes("has_text_frame", True, False),
]
for kind, names in (
    (
        "axis",
        "has_major_gridlines has_minor_gridlines has_title visible major_tick_mark "
        "minor_tick_mark tick_label_position maximum_scale minimum_scale reverse_order "
        "crosses crosses_at major_unit minor_unit axis_title format major_gridlines "
        "tick_labels",
    ),
    ("labels", "number_format number_format_is_linked font"),
    ("category labels", "offset"),
    ("title", "has_text_frame text_frame format"),
    ("gridlines", "format"),
):
    ACTIONS += [("%s %s" % (kind, n), kind, n, READ) for n in names.split()]


def run(subject, name, value):
    if value is READ:
        getattr(subject, name)
    else:
        setattr(subject, name, value)


def descend(n, subject, name, value):
    if n:
        return descend(n - 1, subject, name, value)
    run(subject, name, value)


incoming = sys.getrecursionlimit()
out = {{}}
for label, kind, name, value in ACTIONS:
    for state in ("bare", "full", "half"):
        try:
            run(tree(kind, state)[0], name, value)
        except Exception:
            pass
        rows = []
        for n in range(12, 38):
            subject, root = tree(kind, state)
            sys.setrecursionlimit(40)
            try:
                descend(n, subject, name, value)
                outcome = "ok"
            except BaseException as exc:
                outcome = type(exc).__name__
            finally:
                sys.setrecursionlimit(incoming)
            rows.append([n, outcome, root.xml.split(">", 1)[1]])
        out["%s %s" % (label, state)] = rows
print(json.dumps(out))
"""


@pytest.fixture(scope="module")
def sweeps():
    out = {}
    for lib in ("pptx", "rusty_pptx"):
        done = child(SWEEP, lib=lib)
        assert done.returncode == 0, (lib, done.returncode, done.stderr[-800:])
        out[lib] = json.loads(done.stdout.splitlines()[-1])
    return out


def first_refused(rows):
    """The shallowest depth at which the case raised `RecursionError`."""
    return next(n for n, outcome, _ in rows if outcome == "RecursionError")


def test_axis_statements_stop_where_upstream_stops(sweeps):
    """Every member, on children that are absent, present and half present, called 12 to 37
    frames deep under a recursion limit of 40: the outcome and the XML left behind. On 3.12 and
    3.13 every row is python-pptx's; elsewhere a case may stop one frame apart (DIV-136)."""
    ours, theirs = sweeps["rusty_pptx"], sweeps["pptx"]
    assert ours.keys() == theirs.keys()
    reached = {row[1] for rows in theirs.values() for row in rows}
    assert "RecursionError" in reached and "ok" in reached
    wrong = {}
    for label, other in theirs.items():
        mine = ours[label]
        stops = first_refused(mine), first_refused(other)
        below = [row for row in other if row[0] < min(stops)]
        if mine[: len(below)] != below or abs(stops[0] - stops[1]) > 1:
            wrong[label] = stops
        elif stops[0] == stops[1] and mine != other:
            wrong[label] = [(a, b) for a, b in zip(mine, other) if a != b][:2]
        elif sys.version_info[:2] in ((3, 12), (3, 13)) and mine != other:
            wrong[label] = stops
    assert not wrong, (len(wrong), dict(list(wrong.items())[:20]))


# how many of the cases above stop one frame apart from python-pptx, by interpreter
ONE_APART = {
    (3, 9): 27,
    (3, 10): 27,
    (3, 11): 14,
    (3, 12): 0,
    (3, 13): 0,
    (3, 14): 9,
    (3, 15): 4,
}


def test_div_136_the_recursion_boundary_is_a_frame_apart_on_some_interpreters(sweeps):
    ours, theirs = sweeps["rusty_pptx"], sweeps["pptx"]
    apart = [
        label
        for label in theirs
        if first_refused(ours[label]) != first_refused(theirs[label])
    ]
    assert len(theirs) == 198
    expected = ONE_APART.get(sys.version_info[:2])
    assert expected is None or len(apart) == expected, (len(apart), apart[:20])


# (case, limit) where, on 3.13, one more level is reached than python-pptx reaches
LAST_LEVEL = {("offset_class", 1000)}

CELLS = [
    pytest.param(case, limit, via, id=f"{case}-{limit}-{via}")
    for case in CASES
    for limit in (200, 1000, 10000, 100000)
    for via in ("direct", "generator", "map", "islice", "subclass")
] + [pytest.param(case, 3000, "direct", id=f"{case}-3000-direct") for case in CASES]


def _all_but(*cases):
    return tuple(c for c in CASES if c not in cases)


# Cells where python-pptx's interpreter overflows the C stack (SIGSEGV), under any
# intermediary: python-pptx run alone on every cell, macOS arm64, CPython 3.9 to 3.15.
# Any other failure of the oracle, and an overflow elsewhere, fails the comparison.
ORACLE_OVERFLOWS = {
    (3, 9): {
        10000: _all_but(
            "visible_in",
            "visible_text",
            "gridlines_bool",
            "title_bool",
            "order_bool",
            "tf_bool",
            "mark_default",
            "mark_member",
            "crosses_eq",
            "crosses_member",
            "crosses_at_class",
            "unit_class",
            "unit_text",
            "offset_default",
            "offset_text",
            "offset_class",
        ),
        100000: CASES,
    },
    (3, 10): {10000: CASES, 100000: CASES},
    (3, 11): {100000: CASES},
    (3, 12): {100000: ("format_linked",)},
    (3, 13): {
        10000: (
            "crosses_eq",
            "crosses_member",
        ),
        100000: (
            "own_format",
            "crosses_eq",
            "crosses_member",
            "crosses_at_float",
            "crosses_at_class",
            "unit_float",
            "format_linked",
            "format_class",
        ),
    },
    (3, 14): {
        100000: (
            "crosses_eq",
            "crosses_member",
            "crosses_at_float",
            "crosses_at_class",
        )
    },
    (3, 15): {
        100000: (
            "crosses_eq",
            "crosses_member",
            "crosses_at_float",
            "crosses_at_class",
        )
    },
}


@pytest.mark.parametrize(("case", "limit", "via"), CELLS)
def test_axis_reentry_matrix(case, limit, via):
    done = child(SCRIPT, root="rusty_pptx", limit=limit, case=case, via=via)
    ours = done.stdout.split("\n")
    assert done.returncode == 0, (limit, via, done.returncode, done.stderr[-300:])
    assert ours[-2] == "finished", ours
    oracle_run = child(SCRIPT, root="pptx", limit=limit, case=case, via=via)
    if not oracle_recursed(oracle_run, ORACLE_OVERFLOWS, case, limit):
        assert ours[0] == "RecursionError", ours
        return
    oracle = oracle_run.stdout.split("\n")
    assert ours[0] == oracle[0], (ours, oracle)
    if limit in (1000, 3000) and via == "direct" and sys.version_info[:2] == (3, 13):
        ahead = int(ours[1].split()[1]) - int(oracle[1].split()[1])
        assert ahead == ((case, limit) in LAST_LEVEL), (ours, oracle)


NATIVE_RECURSED = "RecursionError\ndepth 1\nfinished\n"


@pytest.mark.parametrize(
    ("returncode", "stdout"),
    [
        (1, ""),
        (-6, ""),
        (-11, ""),
        (0, "answer\ndepth 1\nfinished\n"),
        (0, "RecursionError\n"),
    ],
    ids=["import error", "abort", "unnamed overflow", "no recursion", "cut short"],
)
def test_a_failed_oracle_run_fails_the_comparison(monkeypatch, returncode, stdout):
    runs = iter(
        [
            subprocess.CompletedProcess([], 0, NATIVE_RECURSED, ""),
            subprocess.CompletedProcess([], returncode, stdout, "ImportError: oracle"),
        ]
    )
    monkeypatch.setitem(globals(), "child", lambda *args, **kwargs: next(runs))
    with pytest.raises(AssertionError):
        test_axis_reentry_matrix(CASES[0], 200, "direct")


def test_a_named_overflow_cell_accepts_only_the_overflow(monkeypatch):
    overflow = subprocess.CompletedProcess([], -signal.SIGSEGV, "", "")
    failure = subprocess.CompletedProcess([], 1, "", "ImportError: oracle")
    native = subprocess.CompletedProcess([], 0, NATIVE_RECURSED, "")
    runs = iter([native, overflow, native, failure])
    monkeypatch.setitem(globals(), "child", lambda *args, **kwargs: next(runs))
    monkeypatch.setitem(
        globals(), "ORACLE_OVERFLOWS", {sys.version_info[:2]: {200: (CASES[0],)}}
    )
    test_axis_reentry_matrix(CASES[0], 200, "direct")
    with pytest.raises(AssertionError):
        test_axis_reentry_matrix(CASES[0], 200, "direct")


def test_div_135_the_last_level_is_reached_once_more():
    reached = {}
    for lib in ("pptx", "rusty_pptx"):
        done = child(SCRIPT, root=lib, limit=1000, case="offset_class", via="direct")
        assert done.returncode == 0, (lib, done.stderr[-300:])
        reached[lib] = done.stdout.split("\n")[:2]
    assert reached["pptx"][0] == reached["rusty_pptx"][0] == "RecursionError"
    if sys.version_info[:2] == (3, 13):  # the level counts were measured on 3.13
        assert reached["pptx"][1] == "depth 90"
        assert reached["rusty_pptx"][1] == "depth 91"
