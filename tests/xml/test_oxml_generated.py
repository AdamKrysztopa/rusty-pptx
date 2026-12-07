"""Generated oxml accessors and simple types against python-pptx's xmlchemy classes.

Each script runs twice: on python-pptx elements (`OxmlElement`, `getattr`/`setattr`) and
through `_native._oxml_script` on native elements, and every result is compared: serialized
XML, returned element identity, values as `(type repr, repr)`, and exception class and
message. A member native does not implement is a difference, as is a result it never gives.
"""

from __future__ import annotations

import importlib
import json
import math
import random
import struct
from types import SimpleNamespace

import pptx.oxml  # noqa: F401 - registers the element classes
import pytest
from lxml import etree
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Centipoints, Emu
from xmlsupport import REPO, native

_native = native()
PPTX_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
LEDGER = json.loads((REPO / "contracts" / "oxml.json").read_text("utf-8"))["rows"]
CLASSES = {r["id"]: r for r in LEDGER if r["kind"] == "element"}
DECLS = {}
for r in LEDGER:
    if r["kind"] in ("child", "attribute"):
        DECLS.setdefault(r["id"].rsplit(".", 1)[0], []).append(r)


def py_class(cid):
    mod, name = cid.rsplit(".", 1)
    return getattr(importlib.import_module(mod), name)


def decls_of(cid, kind):
    out = []
    for k in reversed(CLASSES[cid]["mro"]):
        for r in sorted(
            DECLS.get(k, []), key=lambda r: int(r["defined_at"].rsplit(":", 1)[1])
        ):
            if r["kind"] == kind:
                out.append(r)
    return out


def prop(r):
    return r["id"].rsplit(".", 1)[1]


def value_out(v):
    return (repr(type(v)), repr(v))


class Script:
    """The python-pptx side records results while building the op list for native."""

    def __init__(self):
        self.ops, self.expected, self.handles = [], [], []

    def handle(self, el):
        for i, h in enumerate(self.handles):
            if h is el:
                return i
        self.handles.append(el)
        return len(self.handles) - 1

    def ret(self, v):
        if v is None:
            return None
        if isinstance(v, etree._Element):
            return ("node", self.handle(v))
        if isinstance(v, list):
            return ("nodes", [self.handle(x) for x in v])
        return ("val", value_out(v))

    def _do(self, op, fn):
        self.ops.append(op)
        try:
            self.expected.append(fn())
        except Exception as e:  # noqa: BLE001 - the exception is the observation
            self.expected.append(f"{type(e).__name__}: {e}")
        return self.expected[-1]

    def new(self, tag):
        return self._do(["new", tag], lambda: ("node", self.handle(OxmlElement(tag))))[
            1
        ]

    def append(self, p, c):
        return self._do(
            ["append", p, c], lambda: self.handles[p].append(self.handles[c])
        )

    def xml(self, h):
        return self._do(
            ["xml", h], lambda: etree.tostring(self.handles[h], encoding="unicode")
        )

    def setraw(self, h, clark, text):
        return self._do(
            ["setraw", h, clark, text], lambda: self.handles[h].set(clark, text)
        )

    def get(self, h, cls, member):
        return self._do(
            ["get", h, cls, member], lambda: self.ret(getattr(self.handles[h], member))
        )

    def call(self, h, cls, member, arg=None):
        el = self.handles[h]

        def fn():
            if arg is None:
                return self.ret(getattr(el, member)())
            kind, payload = arg
            if kind == "value":
                setattr(el, member, payload)
                return None
            if kind == "child":
                return self.ret(getattr(el, member)(self.handles[payload]))
            return self.ret(getattr(el, member)(**dict(payload)))

        return self._do(["call", h, cls, member, arg], fn)

    def compare(self):
        """(differences, how many are a member native says is unimplemented). An unimplemented
        member and a result list of another length are differences."""
        got = _native._oxml_script(self.ops)
        hand = 0
        bad = []
        for op, e, g in zip(self.ops, self.expected, got):
            hand += (
                isinstance(g, str)
                and g.startswith("NotImplementedError:")
                and "written by hand" in g
            )
            if _norm(e) != _norm(g):
                bad.append((op, e, g))
        if len(got) != len(self.ops):
            bad.append((["results"], len(self.ops), len(got)))
        return bad, hand


HAND = "NotImplementedError: member written by hand"


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(lambda got: [*got[:2], HAND], id="unimplemented-ends-the-run"),
        pytest.param(lambda got: got[:2], id="short"),
        pytest.param(lambda got: [], id="nothing"),
        pytest.param(lambda got: [*got, None], id="long"),
    ],
)
def test_a_run_native_does_not_finish_is_a_difference(monkeypatch, answer):
    """The cited differentials close ledger rows: a result native never gave is not agreement."""
    s = Script()
    el = s.new("a:ext")
    s.get(el, "CT_PositiveSize2D", "cx")
    s.xml(el)
    assert s.compare() == ([], 0)
    real = _native._oxml_script
    broken = SimpleNamespace(_oxml_script=lambda ops: answer(real(ops)))
    monkeypatch.setitem(globals(), "_native", broken)
    bad, _ = s.compare()
    assert bad


def _norm(v):
    if isinstance(v, (list, tuple)):
        return tuple(_norm(x) for x in v)
    return v


def registered():
    out = []
    for cid, row in sorted(CLASSES.items()):
        for tag in row["tags"]:
            out.append((cid, tag))
    return out


def child_members(r):
    p = prop(r)
    card = r["cardinality"]
    if card == "ZeroOrOne":
        return [f"get_or_add_{p}", f"_add_{p}"]
    if card == "ZeroOrMore":
        return [f"_add_{p}"]
    if card == "OneOrMore":
        return [f"add_{p}", f"_add_{p}"]
    if card == "ZeroOrOneChoice":
        locs = [t.split(":", 1)[1] for t in r["choices"]]
        return [f"get_or_change_to_{x}" for x in locs] + [f"_add_{x}" for x in locs]
    return []


def child_tags(r):
    return r["choices"][:1] if r["cardinality"] == "ZeroOrOneChoice" else [r["tag"]]


def insertion_scripts(cid, tag):
    """One script per member and parent state, so one member's failure is reported alone."""
    cls = py_class(cid).__name__
    pycls = py_class(cid)
    children = decls_of(cid, "child")
    scripts = []
    for r in children:
        for member in child_members(r):
            if not hasattr(pycls, member):
                continue
            for populated in (False, True):
                s = Script()
                el = s.new(tag)
                if populated:
                    for other in children:
                        for t in child_tags(other):
                            s.append(el, s.new(t))
                s.call(el, cls, member)
                s.xml(el)
                if r["cardinality"] == "ZeroOrOne":
                    s.call(el, cls, f"get_or_add_{prop(r)}")
                    s.get(el, cls, prop(r))
                    s.call(el, cls, f"_remove_{prop(r)}")
                    s.xml(el)
                if r["cardinality"] in ("ZeroOrMore", "OneOrMore"):
                    s.get(el, cls, f"{prop(r)}_lst")
                if r["cardinality"] == "ZeroOrOneChoice":
                    s.get(el, cls, prop(r))
                    s.call(el, cls, f"_remove_{prop(r)}")
                    s.xml(el)
                scripts.append(s)
        if r["cardinality"] == "OneAndOnlyOne":
            s = Script()
            el = s.new(tag)
            s.get(el, cls, prop(r))
            for t in child_tags(r):
                s.append(el, s.new(t))
            s.get(el, cls, prop(r))
            scripts.append(s)
    return scripts


INSERTION_CASES = [(cid, tag) for cid, tag in registered() if decls_of(cid, "child")]


def test_insertion_cases_cover_every_class_with_children():
    with_children = {
        cid for cid in CLASSES if decls_of(cid, "child") and CLASSES[cid]["tags"]
    }
    assert {cid for cid, _ in INSERTION_CASES} == with_children
    assert len(with_children) > 60


@pytest.mark.parametrize(
    "cid, tag", INSERTION_CASES, ids=lambda x: x.rsplit(".", 1)[-1]
)
def test_generated_accessors_match_upstream_insertions(cid, tag):
    scripts = insertion_scripts(cid, tag)
    assert scripts
    bad = [difference for s in scripts for difference in s.compare()[0]]
    assert not bad, f"{len(bad)} differ:\n" + "\n".join(
        f"{op}\n  upstream {e!r}\n  native   {g!r}" for op, e, g in bad[:8]
    )


def test_hand_members_are_reported_not_faked():
    """No hand `_new_` member is unported now, so generated `_add_title` must reach the
    hand-written `CT_Chart._new_title` and agree with upstream, not stop at a report."""
    s = Script()
    el = s.new("c:chart")
    s.call(el, "CT_Chart", "_add_title")
    s.xml(el)
    bad, hand = s.compare()
    assert not bad
    assert hand == 0


# ---------------------------------------------------------------- attributes and simple types

BATTERY = [
    None,
    True,
    False,
    0,
    1,
    -1,
    2,
    7,
    48,
    49,
    100,
    255,
    256,
    1000,
    1001,
    65535,
    400000,
    914400,
    914399,
    20116800,
    20116801,
    27273042316900,
    2147483647,
    2147483648,
    -2147483649,
    4294967296,
    0.0,
    -0.0,
    0.5,
    1.0,
    1.5,
    -1.5,
    42.42,
    -42.42,
    -427.42,
    360.0,
    720.5,
    -360.0,
    99.9999,
    100.0,
    132.0,
    21474.83647,
    float("nan"),
    float("inf"),
    float("-inf"),
    "",
    "abc",
    "bar",
    "col",
    "FF00aa",
    "ff00AA",
    "FF00A",
    "GG0000",
    " fF00a",
    "+fF00a",
    "ab_cde",
    "External",
    "Internal",
    "horz",
    "maxMin",
    "edge",
    "full",
    "square",
    "none",
    (),
    (5,),
    (1, 2),
    "0xff00aa",
    "0X12AB",
    "0x_ff0a",
    "-0xff0a",
    "0b1010",
    "ff_00_a",
    "\u0661\u0662\u0663\u0664\u0665\u0666",
    "\u200bff00a",
    "\x85",
    "x\U0001f600",
    10**40,
    -(10**40),
    2**200,
    10**400,
    -(10**30) - 7,
    1e300,
    -1e300,
    3.0e38,
    ("bar",),
    (True,),
    Emu(914400),
    Emu(-1),
    Centipoints(12),
    [1],
    1 + 2j,
]
RAW = [
    "1" + "0" * 50,
    "-" + "9" * 45,
    "1" + "0" * 50 + "%",
    "1" + "0" * 400 + "in",
    "1e400",
    "1\u200b",
    "\x85",
    "x\U0001f600",
    "\u0661\u0662",
    "",
    "0",
    "1",
    "true",
    "false",
    "True",
    "-1",
    "42",
    "-60000",
    "21600000",
    "1.5",
    "50%",
    "42.5%",
    "1000%",
    "12pt",
    "1in",
    "2.5cm",
    "3mm",
    "1pc",
    "1pi",
    "1xx",
    "12p",
    "abc",
    "1e3",
    " 7 ",
    "+7",
    "1_000",
    "inf",
    "nan",
    "FF00AA",
    "ctr",
    "b",
    "solid",
    "minMax",
    "col",
    "100",
    "%",
]


def enum_values(r):
    st = r["simple_type"]
    if not st.startswith("pptx.enum."):
        return [], []
    mod, name = st.rsplit(".", 1)
    e = getattr(importlib.import_module(mod), name)
    members = list(e)
    return members, [m.xml_value for m in members if m.xml_value]


ATTR_CASES = [
    (cid, CLASSES[cid]["tags"][0], r)
    for cid in sorted(CLASSES)
    if CLASSES[cid]["tags"]
    for r in decls_of(cid, "attribute")
]


def attr_clark(r):
    name = r["attribute"]
    if ":" in name:
        from pptx.oxml.ns import qn

        return qn(name)
    return name


@pytest.mark.parametrize(
    "cid, tag, r",
    ATTR_CASES,
    ids=lambda x: (
        x["id"].rsplit(".", 2)[-2] + "." + prop(x) if isinstance(x, dict) else ""
    ),
)
def test_attribute_get_set_matches_upstream(cid, tag, r):
    cls = py_class(cid).__name__
    s = Script()
    members, xmls = enum_values(r)
    rng = random.Random(r["id"])
    other = [
        m
        for m in rng.sample(
            list(importlib.import_module("pptx.enum.text").MSO_ANCHOR), 3
        )
    ]
    for v in BATTERY + members + other:
        el = s.new(tag)
        s.get(el, cls, prop(r))
        s.call(el, cls, prop(r), ("value", v))
        s.xml(el)
        s.get(el, cls, prop(r))
        s.call(el, cls, prop(r), ("value", None))
        s.xml(el)
    for raw in RAW + xmls:
        el = s.new(tag)
        s.setraw(el, attr_clark(r), raw)
        s.get(el, cls, prop(r))
    bad, _ = s.compare()
    assert not bad, f"{len(bad)} differ:\n" + "\n".join(
        f"{op}\n  upstream {e!r}\n  native   {g!r}" for op, e, g in bad[:8]
    )


def test_add_with_attribute_keywords_matches_upstream():
    s = Script()
    el = s.new("c:catAx")
    s.call(
        el,
        "CT_CatAx",
        "_add_crosses",
        (
            "attrs",
            [
                (
                    "val",
                    importlib.import_module("pptx.enum.chart").XL_AXIS_CROSSES.MAXIMUM,
                )
            ],
        ),
    )
    s.call(el, "CT_CatAx", "_add_lblOffset", ("attrs", [("val", 300)]))
    s.call(el, "CT_CatAx", "_add_lblOffset", ("attrs", [("val", 3000)]))
    s.call(el, "CT_CatAx", "_add_majorTickMark", ("attrs", [("nope", 1)]))
    s.xml(el)
    bad, _ = s.compare()
    assert not bad, bad


def test_py_float_str_matches_python_str_on_100k_floats():
    rng = random.Random(20261119)
    values = []
    for _ in range(50_000):
        bits = rng.getrandbits(64)
        f = struct.unpack("<d", struct.pack("<Q", bits))[0]
        if not math.isnan(f):
            values.append(f)
    while len(values) < 100_000:
        values.append(
            round(rng.uniform(-1e6, 1e6), rng.randint(0, 12))
            * 10 ** rng.randint(-30, 30)
        )
    values += [
        0.0,
        -0.0,
        1e16,
        1e15,
        9999999999999998.0,
        1e-4,
        1e-5,
        5e-324,
        float("inf"),
        float("-inf"),
        float("nan"),
    ]
    got = _native._py_float_str(values)
    assert len(got) == len(values)
    bad = [(v, str(v), g) for v, g in zip(values, got) if str(v) != g]
    assert not bad, bad[:10]
    assert len(values) >= 100_000


ST_NAMES = sorted(
    n
    for n, o in vars(importlib.import_module("pptx.oxml.simpletypes")).items()
    if isinstance(o, type)
    and n.startswith(("ST_", "Xsd"))
    and n not in ("XsdStringEnumeration", "XsdTokenEnumeration")
)


@pytest.mark.parametrize("name", ST_NAMES)
def test_simple_types_match_upstream(name):
    """`from_xml` / `to_xml` of every simple type in `pptx.oxml.simpletypes` (the behaviour
    upstream's tests/oxml/test_simpletypes.py pins), over values and texts chosen to hit
    every validation branch."""
    st = getattr(importlib.import_module("pptx.oxml.simpletypes"), name)
    ops, expected = [], []
    for raw in RAW:
        ops.append(["st_from", name, raw])
        try:
            v = st.from_xml(raw)
            expected.append(None if v is None else ("val", value_out(v)))
        except Exception as e:  # noqa: BLE001
            expected.append(f"{type(e).__name__}: {e}")
    for v in BATTERY:
        ops.append(["st_to", name, v])
        try:
            expected.append(st.to_xml(v))
        except Exception as e:  # noqa: BLE001
            expected.append(f"{type(e).__name__}: {e}")
    got = _native._oxml_script(ops)
    assert len(got) == len(ops)
    bad = [(op, e, g) for op, e, g in zip(ops, expected, got) if _norm(e) != _norm(g)]
    assert not bad, "\n".join(
        f"{op}\n  upstream {e!r}\n  native   {g!r}" for op, e, g in bad[:10]
    )


def test_registered_classes_match_upstream():
    """`register_element_cls`: the class `oxml_parser` constructs for every registered tag,
    and plain `_Element` for an unregistered one."""
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls

    tags = sorted({t for r in CLASSES.values() for t in r["tags"]}) + [
        "a:nope",
        "p:nope",
        "c:nope",
    ]
    expected = []
    for t in tags:
        pfx = t.split(":")[0]
        el = parse_xml(f"<{t} {nsdecls(pfx)}/>")
        expected.append(None if type(el) is etree._Element else type(el).__name__)
    got = _native._oxml_script([["class_for", t] for t in tags])
    assert got == expected
    assert len(tags) == 196 + 3


def test_divergence_lxml_prefix_registry_is_not_consulted():
    """DIV-024: `etree.register_namespace` (openpyxl calls it on import) changes the prefix
    lxml invents for a namespace no ancestor declares; native always uses lxml's built-in
    registry."""
    from conftest import reset_lxml_prefix_registry

    r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ops = [["new", "a:hlinkClick"], ["setraw", 0, f"{{{r}}}id", "rId1"], ["xml", 0]]
    expected = f'<a:hlinkClick xmlns:a="{PPTX_A}" xmlns:ns0="{r}" ns0:id="rId1"/>'
    assert _native._oxml_script(ops)[2] == expected

    etree.register_namespace("r", r)
    try:
        el = OxmlElement("a:hlinkClick")
        el.set(f"{{{r}}}id", "rId1")
        assert etree.tostring(el, encoding="unicode") == expected.replace("ns0", "r")
        assert _native._oxml_script(ops)[2] == expected
    finally:
        reset_lxml_prefix_registry({r})


@pytest.mark.parametrize(
    "op", [[], ["new"], ["append", 0], ["setraw", 0, "name"], ["call", 0, "CT_Shape"]]
)
def test_truncated_script_operations_raise_value_error(op):
    with pytest.raises(ValueError, match="oxml script: missing operand"):
        _native._oxml_script([["new", "p:sp"], op])


def test_repr_matches_the_running_interpreter_on_every_code_point():
    """`repr()` escapes what `str.isprintable()` rejects, and that set changes with each
    CPython minor's Unicode database: native selects its table from `sys.version_info`."""
    chunks = []
    for start in range(0, 0x110000, 256):
        chunk = "".join(
            chr(c) for c in range(start, start + 256) if not 0xD800 <= c <= 0xDFFF
        )
        if chunk:
            chunks.append(chunk + "'\"")
    got = _native._py_repr(chunks)
    assert len(got) == len(chunks)
    bad = [
        (hex(ord(c[0])), repr(c)[:60], g[:60])
        for c, g in zip(chunks, got)
        if repr(c) != g
    ]
    assert not bad, bad[:5]


def test_every_generated_row_is_in_the_cases_its_evidence_names():
    """contracts/oxml.json cites these differentials for its generated rows; a row no case
    builds would be cited for a run that never touched it."""
    run = {
        "element": {k for cid, _ in registered() for k in CLASSES[cid]["mro"]},
        "attribute": {r["id"] for _, _, r in ATTR_CASES},
        "child": {
            r["id"]
            for cid, _ in INSERTION_CASES
            for r in decls_of(cid, "child")
            if r["cardinality"] == "OneAndOnlyOne"
            or any(hasattr(py_class(cid), m) for m in child_members(r))
        },
    }
    generated = [r for r in LEDGER if r["kind"] in run]
    assert len(generated) > 500
    assert [r["id"] for r in generated if r["id"] not in run[r["kind"]]] == []
    for row in generated:
        [cited] = row["evidence"]
        module, _, name = cited.partition("::")
        assert (REPO / module).samefile(__file__) and callable(globals()[name]), cited
