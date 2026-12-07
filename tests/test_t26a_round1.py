"""T26a round 1: differentials against python-pptx for the review findings I1-I9, in process.
Every expectation is what python-pptx does with the same input; nothing is a hand list."""

# ruff: noqa: B023
# (the lambdas handed to `outcome` run in the loop that makes them)

from __future__ import annotations

import importlib
import inspect
import json
from pathlib import Path

import pptx
import pytest
import rusty_pptx

from tests.chart_shells import CLASSES, SKIPPED, build, chart_context, elements

ROOT = Path(__file__).resolve().parent.parent
LIBS = [pptx, rusty_pptx]
ROWS = json.loads((ROOT / "contracts/oxml.json").read_text("utf-8"))["rows"]
ELEMENTS = {r["id"]: r for r in ROWS if r["kind"] == "element"}
CHART_ELEMENTS = {k: v for k, v in ELEMENTS.items() if k.startswith("pptx.oxml.chart.")}
GENERATED = [
    r
    for r in ROWS
    if r["kind"] in ("child", "attribute") and r["id"].startswith("pptx.oxml.chart.")
]


def parse(lib, text):
    oxml = importlib.import_module(f"{lib.__name__}.oxml")
    ns = importlib.import_module(f"{lib.__name__}.oxml.ns").nsdecls("c", "a", "r")
    return oxml.parse_xml(text.replace("{ns}", ns))


def show(value):
    if hasattr(value, "tag"):
        return ["element", str(value.tag).split("}")[-1]]
    if isinstance(value, (list, tuple)):
        return [type(value).__name__, [show(v) for v in value]]
    if type(value).__name__ == "generator":
        return "generator"
    return repr(value)


def outcome(call):
    try:
        return ["ok", show(call())]
    except Exception as exc:  # noqa: BLE001
        return ["raise", type(exc).__name__, str(exc)]


def xml_of(el):
    return " ".join(str(el.xml).split())


def tag_for(class_id):
    for row in CHART_ELEMENTS.values():
        if class_id in row["mro"] and row.get("tags"):
            return row["tags"][0]
    raise LookupError(class_id)


# ----------------------------------------------------------------------------------------- I1

CLASS_MEMBERS: dict[str, list[str]] = {}
for _row in GENERATED:
    CLASS_MEMBERS.setdefault(_row["id"].rpartition(".")[0], []).extend(
        _row["generated"]
    )


def generated_transcript(lib, class_id):
    tag = tag_for(class_id)
    out = []
    for member in sorted(set(CLASS_MEMBERS[class_id])):
        if member.startswith("_insert_"):
            continue
        root = parse(lib, f"<{tag} {{ns}}/>")

        def call(root=root, member=member):
            value = getattr(root, member)
            return value() if callable(value) else value

        out.append([member, outcome(call), xml_of(root)])
    return out


@pytest.mark.parametrize(
    "class_id", sorted(CLASS_MEMBERS), ids=lambda c: c.rsplit(".", 1)[1]
)
def test_generated_members_answer_like_upstream(class_id):
    theirs = generated_transcript(pptx, class_id)
    ours = generated_transcript(rusty_pptx, class_id)
    assert [o for o in ours if o not in theirs] == []
    assert len(ours) == len(theirs) > 0


def test_direct_traversal_of_a_chart_space():
    for lib in LIBS:
        space = parse(
            lib, "<c:chartSpace {ns}><c:chart><c:plotArea/></c:chart></c:chartSpace>"
        )
        ser = parse(lib, '<c:ser {ns}><c:idx val="1"/></c:ser>')
        assert space.chart.tag.endswith("}chart")
        assert ser.idx.val == 1


# ----------------------------------------------------------------------------------------- I2


def tail_class():
    class Tail:
        def __init__(self, *args, **kwargs):
            self.hit = True

    return Tail


@pytest.mark.parametrize(
    ("module", "name"),
    [c for c in CLASSES if c not in SKIPPED],
    ids=[f"{m}.{n}" for m, n in CLASSES if (m, n) not in SKIPPED],
)
def test_initializer_is_cooperative_like_upstream(module, name):
    seen = []
    for lib in LIBS:
        _prs, part = chart_context(lib)
        obj = build(lib, module, name, elements(lib), part, tail=tail_class())
        seen.append(getattr(obj, "hit", False))
    assert seen[1] == seen[0]


# ----------------------------------------------------------------------------------------- I3


def test_chart_part_lazy_functions_have_the_ledger_signature():
    from types import SimpleNamespace

    for lib in LIBS:
        part_cls = importlib.import_module(f"{lib.__name__}.parts.chart").ChartPart
        for attr in ("chart", "chart_workbook"):
            fget = inspect.getattr_static(part_cls, attr)._fget
            assert str(inspect.signature(fget)) == "(self)"
            try:
                fget(self=SimpleNamespace(_element=None))
            except Exception as exc:  # noqa: BLE001
                assert not isinstance(exc, TypeError), exc


# ----------------------------------------------------------------------------------------- I4


class IntHook:
    def __int__(self):
        raise RuntimeError("int hook")

    def __index__(self):
        raise RuntimeError("index hook")


class Fractional:
    def __int__(self):
        return 2

    def __index__(self):
        return 2


IDX = [(1,), (), (1, 2), IntHook(), Fractional(), 2.7, "1", True, None, 2, 10**30, -1]
IDX_IDS = [
    "tuple1",
    "tuple0",
    "tuple2",
    "inthook",
    "fractional",
    "float",
    "str",
    "bool",
    "none",
    "two",
    "huge",
    "neg",
]

SER = "<c:ser {ns}><c:idx val='0'/><c:order val='0'/></c:ser>"
VAL = "<c:val {ns}><c:numRef><c:numCache><c:ptCount val='3'/><c:pt idx='0'><c:v>4</c:v></c:pt></c:numCache></c:numRef></c:val>"
DLBLS = "<c:dLbls {ns}><c:dLbl><c:idx val='4'/></c:dLbl><c:dLbl><c:idx val='1'/></c:dLbl></c:dLbls>"
SER_WITH_LBLS = (
    "<c:ser {ns}><c:idx val='0'/><c:order val='0'/>"
    + DLBLS[len("<c:dLbls {ns}>") - 5 :]
    + "</c:ser>"
)


def idx_cases(lib, idx):
    yield (
        "pt_v",
        parse(lib, VAL.replace("<c:val {ns}>", "<c:val {ns}>")),
        lambda e: e.pt_v(idx),
    )
    yield "dPt", parse(lib, SER), lambda e: e.get_or_add_dPt_for_point(idx)
    yield "get_dLbl none", parse(lib, SER), lambda e: e.get_dLbl(idx)
    yield "get_or_add_dLbl", parse(lib, SER), lambda e: e.get_or_add_dLbl(idx)
    yield "for_point", parse(lib, DLBLS), lambda e: e.get_dLbl_for_point(idx)
    yield (
        "get_or_add_for_point",
        parse(lib, DLBLS),
        lambda e: e.get_or_add_dLbl_for_point(idx),
    )
    yield "insert", parse(lib, DLBLS), lambda e: e._insert_dLbl_in_sequence(idx)


def idx_transcript(lib, idx):
    out = []
    for label, root, call in idx_cases(lib, idx):
        out.append([label, outcome(lambda: call(root)), xml_of(root)])
    return out


@pytest.mark.parametrize("idx", IDX, ids=IDX_IDS)
def test_index_methods_format_like_upstream(idx):
    assert idx_transcript(rusty_pptx, idx) == idx_transcript(pptx, idx)


# ----------------------------------------------------------------------------------------- I5


class EqualZero:
    def __eq__(self, other):
        return other == 0.0

    __hash__ = None


class BadEq:
    def __eq__(self, other):
        raise RuntimeError("eq hook")

    __hash__ = None


class EqualMaxMin:
    def __eq__(self, other):
        return other == "maxMin"

    __hash__ = None


def setter_transcript(lib, text, member, value):
    root = parse(lib, text)
    return [outcome(lambda: setattr(root, member, value)), xml_of(root)]


SETTERS = [
    ("<c:layout {ns}><c:manualLayout/></c:layout>", "horz_offset", EqualZero),
    ("<c:layout {ns}><c:manualLayout/></c:layout>", "horz_offset", BadEq),
    (
        "<c:legend {ns}><c:layout><c:manualLayout/></c:layout></c:legend>",
        "horz_offset",
        EqualZero,
    ),
    (
        "<c:legend {ns}><c:layout><c:manualLayout/></c:layout></c:legend>",
        "horz_offset",
        BadEq,
    ),
    (
        "<c:valAx {ns}><c:scaling><c:orientation val='maxMin'/></c:scaling></c:valAx>",
        "orientation",
        BadEq,
    ),
    (
        "<c:valAx {ns}><c:scaling><c:orientation val='maxMin'/></c:scaling></c:valAx>",
        "orientation",
        EqualMaxMin,
    ),
]


@pytest.mark.parametrize(
    ("text", "member", "value"),
    SETTERS,
    ids=lambda v: getattr(v, "__name__", None) or str(v)[:20],
)
def test_setters_compare_in_python_like_upstream(text, member, value):
    assert setter_transcript(rusty_pptx, text, member, value()) == setter_transcript(
        pptx, text, member, value()
    )


# ----------------------------------------------------------------------------------------- I6


class Tagless:
    @property
    def tag(self):
        raise RuntimeError("tag hook")


def generator_transcript(lib, children_of):
    pa = parse(lib, "<c:plotArea {ns}><c:barChart/></c:plotArea>")
    bar = pa[0]
    pa.iterchildren = lambda: children_of(bar)
    gen = pa.iter_xCharts()
    return [outcome(lambda: next(gen)), outcome(lambda: next(gen))]


@pytest.mark.parametrize(
    "make",
    [
        lambda bar: [bar],
        lambda bar: iter([Tagless()]),
        lambda bar: iter([bar, Tagless()]),
    ],
    ids=["list", "tagless", "then-tagless"],
)
def test_iter_xcharts_iterates_and_propagates_like_upstream(make):
    assert generator_transcript(rusty_pptx, make) == generator_transcript(pptx, make)


# ----------------------------------------------------------------------------------------- I9


@pytest.mark.parametrize(
    ("module", "cls", "name"),
    [
        ("series", "CT_DPt", "new_dPt"),
        ("datalabel", "CT_DLbl", "new_dLbl"),
        ("datalabel", "CT_DLbls", "new_dLbls"),
    ],
)
def test_classmethod_factories_take_cls_like_upstream(module, cls, name):
    transcripts = []
    for lib in LIBS:
        klass = getattr(
            importlib.import_module(f"{lib.__name__}.oxml.chart.{module}"), cls
        )
        fn = inspect.getattr_static(klass, name).__func__
        transcripts.append(
            [
                outcome(lambda: fn(cls=klass)),
                outcome(lambda: fn()),
                outcome(lambda: fn(klass, 1)),
                outcome(lambda: fn(klass, cls=klass)),
                outcome(lambda: getattr(klass, name)()),
            ]
        )
    ours = [[t[0], *t[1:]] for t in transcripts[1]]
    theirs = transcripts[0]
    norm = lambda t: [
        [x[0], x[1], str(x[2:]).replace("rusty_pptx", "pptx")] if x[0] == "raise" else x
        for x in t
    ]
    assert norm(ours) == norm(theirs)
