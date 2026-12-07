"""`DataLabels`, `DataLabel` and `Legend` as objects, and re-entered through the user code each
member reaches. Every case runs in its own subprocess on python-pptx and on rusty_pptx: with a
generator, `map`, `islice` or a subclass between the levels, at every recursion limit, the outcome
is python-pptx's (an answer, or `RecursionError`) and the process exits normally. On 3.13 the
levels reached at limits 1000 and 3000 are python-pptx's, give or take the last one."""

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
labels_mod = importlib.import_module(lib + ".chart.datalabel")
legend_mod = importlib.import_module(lib + ".chart.legend")
oxml = importlib.import_module(lib + ".oxml")
ns = importlib.import_module(lib + ".oxml.ns").nsdecls("c", "a")
gc.disable()


def parse(text):
    return oxml.parse_xml(text.replace("NS", ns))


def ser():
    return parse("<c:barChart NS><c:ser><c:idx val='0'/></c:ser></c:barChart>")[0]


def error(fn):
    try:
        fn()
    except Exception as exc:
        return type(exc).__name__
    return None


def legend():
    return legend_mod.Legend(parse("<c:legend NS/>"))


def font_facts():
    out = {{}}
    for name, subject in (
        ("legend", legend()),
        ("labels", labels_mod.DataLabels(parse("<c:dLbls NS/>"))),
        ("label", labels_mod.DataLabel(ser(), 1)),
    ):
        font = subject.font
        out[name] = [
            subject.font is font,
            "font" in vars(subject),
            error(lambda: setattr(subject, "font", font)),
            error(lambda: delattr(subject, "font")),
            subject.font is font,
        ]
    return out


def identity_facts():
    first = legend()
    element = first._element
    other = legend_mod.Legend(element)
    return [
        first == first,
        first == other,
        len({{first, other}}),
        hash(first) == hash(first),
        weakref.ref(first)() is first,
    ]


class Index(int):
    pass


def label_facts():
    series, index = ser(), Index(1)
    label = labels_mod.DataLabel(series, index)
    out = [label._idx is index, label._ser is label._element, label._ser is series]
    label.position = 0
    out.append(label._idx is index)
    return out


def detached_font_facts():
    label = labels_mod.DataLabel(ser(), 1)
    font = label.font
    label.text_frame
    font.bold = True
    return [label.font is font, label.font.bold, label._dLbl.txPr is None]


def cycles():
    def legend_cycle():
        subject = legend()
        subject.font.back = subject
        subject.me = subject
        return weakref.ref(subject)

    def labels_cycle():
        subject = labels_mod.DataLabels(parse("<c:dLbls NS/>"))
        subject.font.back = subject
        return weakref.ref(subject)

    def label_font_cycle():
        subject = labels_mod.DataLabel(ser(), 1)
        subject.font.back = subject
        return weakref.ref(subject)

    def index_cycle():
        index = Index(1)
        subject = labels_mod.DataLabel(ser(), index)
        index.back = subject
        return weakref.ref(subject)

    def series_cycle():
        class Holder:
            pass

        holder = Holder()
        subject = labels_mod.DataLabel(holder, 1)
        holder.back = subject
        return weakref.ref(subject)

    def text_frame_cycle():
        subject = labels_mod.DataLabel(ser(), 1)
        subject.frame = subject.text_frame
        return weakref.ref(subject)

    refs = {{
        "legend and its font": legend_cycle(),
        "labels and their font": labels_cycle(),
        "label and its font": label_font_cycle(),
        "label through its index": index_cycle(),
        "label through its series": series_cycle(),
        "label through its text frame": text_frame_cycle(),
    }}
    gc.collect()
    return {{key: ref() is None for key, ref in refs.items()}}


print(json.dumps({{
    "font": font_facts(),
    "identity": identity_facts(),
    "label": label_facts(),
    "detached font": detached_font_facts(),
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


@pytest.mark.parametrize("fact", ["font", "identity", "label", "detached font"])
def test_objects_behave_like_upstream(facts, fact):
    assert facts["rusty_pptx"][fact] == facts["pptx"][fact]


def test_every_cycle_is_collected_like_upstream(facts):
    assert all(facts["pptx"]["cycles"].values()), facts["pptx"]["cycles"]
    assert facts["rusty_pptx"]["cycles"] == facts["pptx"]["cycles"]


SCRIPT = """
import importlib, itertools, sys
incoming = sys.getrecursionlimit()
sys.setrecursionlimit({limit})
root = {root!r}
mod = importlib.import_module(root + ".chart.datalabel")
Legend = importlib.import_module(root + ".chart.legend").Legend
DataLabels, DataLabel = mod.DataLabels, mod.DataLabel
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


LABELS = "<c:dLbls NS/>"
SER = (
    "<c:barChart NS><c:ser><c:dLbls><c:dLbl><c:idx val='1'/></c:dLbl></c:dLbls></c:ser>"
    "<c:ser/></c:barChart>"
)


def step():
    reached[0] += 1
    return via_call(ACT)


class Val:
    @property
    def val(self):
        return step()


class Foreign:
    def get_or_add_showVal(self):
        return Val()

    @property
    def numFmt(self):
        return step()

    @property
    def dLblPos(self):
        return Val()

    @property
    def overlay(self):
        return Val()

    @property
    def legendPos(self):
        return Val()

    @property
    def horz_offset(self):
        return step()

    @property
    def defRPr(self):
        return step()

    def get_dLbl(self, idx):
        return step()

    def get_or_add_dLbl(self, idx):
        return step()


class Truthy:
    def __bool__(self):
        step()
        return True


class Linked(DataLabels):
    @property
    def number_format_is_linked(self):
        return True

    @number_format_is_linked.setter
    def number_format_is_linked(self, value):
        step()


class Index:
    def __int__(self):
        step()
        return 1


class Equal:
    def __init__(self, answer):
        self.answer = answer

    def __eq__(self, other):
        step()
        return self.answer

    __hash__ = None


class Text(int):
    def __str__(self):
        step()
        return "1"


class Late:
    # equal to nothing it is asked first, so the question that recurses is the later one
    def __eq__(self, other):
        if other is None:
            return False
        step()
        return True

    __hash__ = None


class Named:
    def __eq__(self, other):
        return False

    __hash__ = None

    def __str__(self):
        step()
        return "named"


class Member:
    def __init__(self, code):
        self.code = code

    def __eq__(self, other):
        if getattr(other, "name", "") == "RIGHT":
            return False
        step()
        return other == self.code

    def __hash__(self):
        return hash(self.code)


class Halved(float):
    def __float__(self):
        step()
        return 0.5


class OwnLabel(DataLabel):
    def _get_or_add_dLbl(self):
        return step()


class Reading(DataLabel):
    @property
    def _dLbl(self):
        return step()


class OwnElement(Legend):
    @property
    def _element(self):
        return step()

    @_element.setter
    def _element(self, value):
        pass


labels_element = element(LABELS)
ser_element = element(SER)[0]


def bare_series():
    return element(SER)[1]

legend_element = element("<c:legend NS/>")

ACTS = {{
    "show": lambda: DataLabels(Foreign()).show_value,
    "number_format": lambda: DataLabels(Foreign()).number_format,
    "position": lambda: DataLabels(Foreign()).position,
    "font": lambda: DataLabels(Foreign()).font,
    "show_bool": lambda: setattr(DataLabels(labels_element), "show_value", Truthy()),
    "linked": lambda: setattr(Linked(labels_element), "number_format", "0"),
    "linked_eq": lambda: setattr(
        DataLabels(labels_element), "number_format_is_linked", Equal(True)
    ),
    "index_read": lambda: DataLabel(ser_element, Index()).position,
    "index_write": lambda: setattr(DataLabel(ser_element, Index()), "position", 0),
    "point_position": lambda: DataLabel(Foreign(), 0).position,
    "point_text": lambda: DataLabel(Foreign(), 0).text_frame,
    "point_font": lambda: DataLabel(Foreign(), 0).font,
    "point_bool": lambda: setattr(
        DataLabel(ser_element, 1), "has_text_frame", Truthy()
    ),
    "index_text": lambda: setattr(DataLabel(bare_series(), Text(1)), "position", 0),
    "linked_in": lambda: setattr(
        DataLabels(labels_element), "number_format_is_linked", Late()
    ),
    "linked_text": lambda: setattr(
        DataLabels(labels_element), "number_format_is_linked", Named()
    ),
    "labels_member": lambda: setattr(DataLabels(labels_element), "position", Member(-4108)),
    "point_member": lambda: setattr(DataLabel(ser_element, 1), "position", Member(-4108)),
    "legend_member": lambda: setattr(Legend(legend_element), "position", Member(-4107)),
    "legend_float": lambda: setattr(Legend(legend_element), "horz_offset", Halved(1)),
    "own_helper": lambda: setattr(OwnLabel(ser_element, 1), "has_text_frame", True),
    "own_dlbl": lambda: Reading(ser_element, 1).has_text_frame,
    "legend_offset": lambda: Legend(Foreign()).horz_offset,
    "legend_overlay": lambda: Legend(Foreign()).include_in_layout,
    "legend_position": lambda: Legend(Foreign()).position,
    "legend_font": lambda: Legend(Foreign()).font,
    "legend_eq": lambda: setattr(Legend(legend_element), "horz_offset", Equal(True)),
    "legend_default": lambda: setattr(Legend(legend_element), "position", Equal(True)),
    "legend_bool": lambda: setattr(
        Legend(legend_element), "include_in_layout", Truthy()
    ),
    "legend_element": lambda: OwnElement(None).include_in_layout,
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
    "show",
    "number_format",
    "position",
    "font",
    "show_bool",
    "linked",
    "linked_eq",
    "index_read",
    "index_write",
    "point_position",
    "point_text",
    "point_font",
    "point_bool",
    "own_helper",
    "own_dlbl",
    "index_text",
    "linked_in",
    "linked_text",
    "labels_member",
    "point_member",
    "legend_member",
    "legend_float",
    "legend_offset",
    "legend_overlay",
    "legend_position",
    "legend_font",
    "legend_eq",
    "legend_default",
    "legend_bool",
    "legend_element",
)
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
    (3, 9): {10000: _all_but("show_bool", "point_bool", "legend_bool"), 100000: CASES},
    (3, 10): {10000: CASES, 100000: CASES},
    (3, 11): {100000: CASES},
    (3, 12): {
        100000: (
            "linked",
            "index_read",
            "index_write",
            "own_helper",
        )
    },
    (3, 13): {
        10000: ("linked",),
        100000: (
            "font",
            "linked",
            "index_read",
            "index_write",
            "point_font",
            "own_helper",
            "legend_font",
        ),
    },
    (3, 14): {100000: ("linked",)},
    (3, 15): {100000: ("linked",)},
}


@pytest.mark.parametrize(("case", "limit", "via"), CELLS)
def test_reentry_ends_like_upstream(case, limit, via):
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
        # A frame missing from a level would show as tens of levels. The one level allowed is the
        # last: upstream can run out inside the element calls it makes there, which are native here.
        ahead = int(ours[1].split()[1]) - int(oracle[1].split()[1])
        assert ahead in (0, 1), (ours, oracle)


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
        test_reentry_ends_like_upstream(CASES[0], 200, "direct")


def test_a_named_overflow_cell_accepts_only_the_overflow(monkeypatch):
    overflow = subprocess.CompletedProcess([], -signal.SIGSEGV, "", "")
    failure = subprocess.CompletedProcess([], 1, "", "ImportError: oracle")
    native = subprocess.CompletedProcess([], 0, NATIVE_RECURSED, "")
    runs = iter([native, overflow, native, failure])
    monkeypatch.setitem(globals(), "child", lambda *args, **kwargs: next(runs))
    monkeypatch.setitem(
        globals(), "ORACLE_OVERFLOWS", {sys.version_info[:2]: {200: (CASES[0],)}}
    )
    test_reentry_ends_like_upstream(CASES[0], 200, "direct")
    with pytest.raises(AssertionError):
        test_reentry_ends_like_upstream(CASES[0], 200, "direct")


DIVERGENCES = """
import importlib, json, numbers
lib = {lib!r}
DataLabel = importlib.import_module(lib + ".chart.datalabel").DataLabel
parse = importlib.import_module(lib + ".oxml").parse_xml
ns = importlib.import_module(lib + ".oxml.ns").nsdecls("c", "a")
log = []


class Compared(int):
    def __lt__(self, other):
        log.append("lt")
        return int.__lt__(self, other)

    def __gt__(self, other):
        log.append("gt")
        return int.__gt__(self, other)

    def __str__(self):
        log.append("str")
        return int.__repr__(self)


class Refusing(int):
    def __lt__(self, other):
        raise RuntimeError("compared")


class Registered:
    def __int__(self):
        log.append("int")
        return 3

    def __lt__(self, other):
        return 3 < other

    def __gt__(self, other):
        return 3 > other

    def __str__(self):
        return "3"


numbers.Integral.register(Registered)


def label(idx):
    series = parse(
        "<c:barChart %s><c:ser><c:dLbls><c:dLbl><c:idx val='5'/></c:dLbl>"
        "</c:dLbls></c:ser></c:barChart>" % ns
    )[0]
    del log[:]
    try:
        DataLabel(series, idx).position = 0
    except Exception as exc:
        return [type(exc).__name__, list(log)]
    return [[str(v) for v in series.xpath("c:dLbls/c:dLbl/c:idx/@val")], list(log)]


print(json.dumps({{
    "compared": label(Compared(3)),
    "refusing": label(Refusing(3)),
    "registered": label(Registered()),
}}))
"""


@pytest.fixture(scope="module")
def divergences():
    out = {}
    for lib in ("pptx", "rusty_pptx"):
        done = child(DIVERGENCES, lib=lib)
        assert done.returncode == 0, (lib, done.returncode, done.stderr[-800:])
        out[lib] = json.loads(done.stdout.splitlines()[-1])
    return out


def test_div_140_a_new_labels_index_is_not_compared(divergences):
    ours, theirs = divergences["rusty_pptx"], divergences["pptx"]
    assert theirs["compared"] == [["3", "5"], ["lt", "gt", "str", "lt"]]
    assert ours["compared"] == [["3", "5"], ["str"]]
    assert theirs["refusing"] == ["RuntimeError", []]
    assert ours["refusing"] == [["3", "5"], []]
    assert theirs["registered"] == [["3", "5"], ["int"]]
    assert ours["registered"] == [["3", "5"], ["int", "int"]]


def test_div_142_the_last_level_is_reached_once_more():
    reached = {}
    for lib in ("pptx", "rusty_pptx"):
        done = child(SCRIPT, root=lib, limit=1000, case="linked", via="direct")
        assert done.returncode == 0, (lib, done.stderr[-300:])
        reached[lib] = done.stdout.split("\n")[:2]
    assert reached["pptx"][0] == reached["rusty_pptx"][0] == "RecursionError"
    if sys.version_info[:2] == (3, 13):  # the level counts were measured on 3.13
        assert reached["pptx"][1] == "depth 199"
        assert reached["rusty_pptx"][1] == "depth 200"
