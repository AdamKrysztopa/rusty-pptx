"""Native XPath and ElementPath against lxml 6.1.3 / libxml2 2.14.6 as python-pptx drives them.

Every query runs through `_native._xml_edit_script` on the native side and through the
same handles on lxml, so results are compared item by item: node identity, smart-string
value and origin, float `repr`, bool, and the exception class and message.
"""

from __future__ import annotations

import ast
import collections
import copy
import json
import pathlib
import random
import re
import typing

import pytest
from lxml import etree
from pptx.oxml.ns import _nsmap as PPTX_NSMAP
from xmlsupport import REPO, corpus_decks, native, oxml_parser, read_zip

_native = native()
PARSER = oxml_parser()
NS = sorted(PPTX_NSMAP.items())
NS_PAIRS = [[p, u] for p, u in NS]
SEED = 20261119
GENERATED = 2000

# ---------------------------------------------------------------- harness


def lxml_value(v, marker):
    if isinstance(v, bool):
        return ["bool", v]
    if isinstance(v, float):
        return ["num", repr(v)]
    if isinstance(v, str):
        assert v.getparent() is None and not v.is_attribute and not v.is_tail
        return ["s", str(v)]
    items = []
    for x in v:
        if isinstance(x, str):
            assert x.is_text == (
                not x.is_attribute and not x.is_tail and x.getparent() is not None
            )
            items.append(
                [
                    "str",
                    str(x),
                    x.is_attribute,
                    x.is_tail,
                    x.attrname,
                    marker(x.getparent()),
                ]
            )
        elif isinstance(x, tuple):
            items.append(["ns", list(x)])
        else:
            items.append(["node", marker(x)])
    return ["list", items]


def error_line(e):
    return f"{type(e).__name__}: {e}"


class Session:
    """Handles are `root.iter()` order, as the native edit script numbers them."""

    def __init__(self, xml: bytes):
        self.xml = xml
        self.root = etree.fromstring(xml, PARSER)
        self.handles = list(self.root.iter())
        self.ops = []
        self.expected = []
        self.unreachable = collections.Counter()

    def marker(self, el):
        if el is None:
            return None
        for i, h in enumerate(self.handles):
            if h is el:
                return str(i)
        if not self._reachable(el):
            self.unreachable[len(self.ops) - 1] += 1
        return "x"

    def _reachable(self, el):
        """lxml keeps `el` while a live handle can reach it: through the top of its tree, or
        through the root of its document (which lxml holds as long as the document lives)."""
        roots = []
        for h in self.handles:
            if h is None:
                continue
            top = h
            while top.getparent() is not None:
                top = top.getparent()
            roots += [top, h.getroottree().getroot()]
        return any(a is r for a in (el, *el.iterancestors()) for r in roots)

    def _record(self, op, fn, encode):
        self.ops.append(op)
        try:
            self.expected.append(encode(fn()))
        except Exception as e:  # noqa: BLE001 - the exception is the observation
            self.expected.append(error_line(e))

    def remove(self, parent: int, child: int):
        self._record(
            ["remove", parent, child],
            lambda: self.handles[parent].remove(self.handles[child]),
            lambda _: "ok",
        )

    def deepcopy(self, h: int):
        def fn():
            self.handles.append(copy.deepcopy(self.handles[h]))

        self._record(["deepcopy", h], fn, lambda _: "ok")

    def addnext(self, target: int, node: int):
        self._record(
            ["addnext", target, node],
            lambda: self.handles[target].addnext(self.handles[node]),
            lambda _: "ok",
        )

    def set_attr(self, h: int, clark: str, value: str):
        self._record(
            ["set", h, clark, value],
            lambda: self.handles[h].set(clark, value),
            lambda _: "ok",
        )

    def drop(self, h: int):
        import gc

        def fn():
            self.handles[h] = None
            gc.collect()

        self._record(["drop", h], fn, lambda _: "ok")

    def clear(self, h: int):
        """lxml frees the unreferenced children at once; native frees them at the next
        reclamation, which the binding runs after every write."""
        self._record(
            ["clear", h, False], lambda: self.handles[h].clear(), lambda _: "ok"
        )
        self._record(["reclaim"], lambda: None, lambda _: "ok")

    def append(self, parent: int, child: int):
        self._record(
            ["append", parent, child],
            lambda: self.handles[parent].append(self.handles[child]),
            lambda _: "ok",
        )

    def insert(self, parent: int, index: int, child: int):
        self._record(
            ["insert", parent, index, child],
            lambda: self.handles[parent].insert(index, self.handles[child]),
            lambda _: "ok",
        )

    def setslice(self, parent: int, start, stop, step, items: list[int]):
        def fn():
            self.handles[parent][slice(start, stop, step)] = [
                self.handles[i] for i in items
            ]

        self._record(["setslice", parent, start, stop, step, items], fn, lambda _: "ok")

    def unset_attr(self, h: int, clark: str):
        self._record(
            ["unset", h, clark],
            lambda: self.handles[h].attrib.pop(clark, None),
            lambda _: "ok",
        )

    def set_text(self, h: int, value, tail=False):
        op = ["tail" if tail else "text", h, value]
        self._record(op, lambda: setattr(self.handles[h], op[0], value), lambda _: "ok")

    def xpath(self, h: int, expr: str, ns=NS_PAIRS):
        nsd = None if ns is None else {p: u for p, u in ns}
        self._record(
            ["xpath", h, expr, ns],
            lambda: self.handles[h].xpath(expr, namespaces=nsd),
            lambda v: lxml_value(v, self.marker),
        )

    def ep(self, method: str, h: int, path: str, ns=None):
        nsd = None if ns is None else {p: u for p, u in ns}
        el = self.handles[h]

        def fn():
            if method == "find":
                r = el.find(path, nsd)
                return None if r is None else ["node", self.marker(r)]
            if method == "findtext":
                r = el.findtext(path, None, nsd)
                return None if r is None else ["s", r]
            r = (
                list(el.iterfind(path, nsd))
                if method == "iterfind"
                else el.findall(path, nsd)
            )
            return ["list", [["node", self.marker(x)] for x in r]]

        self._record(["ep", method, h, path, ns], fn, lambda v: v)

    def delta(self):
        """The ops whose native result differs from lxml's."""
        log = json.loads(_native._xml_edit_script(self.xml, json.dumps(self.ops)))[0]
        got = [json.loads(x) if x.startswith("[") or x == "null" else x for x in log]
        assert len(got) == len(self.expected)
        return [
            Diff(op, e, g, self.unreachable[i])
            for i, (op, e, g) in enumerate(zip(self.ops, self.expected, got))
            if e != g
        ]

    def check(self, limit=8):
        bad = self.delta()
        assert not bad, f"{len(bad)} of {len(self.ops)} differ:\n" + "\n".join(
            f"{json.dumps(d.op)}\n  lxml   {d.lxml}\n  native {d.native}"
            for d in bad[:limit]
        )


class Diff(typing.NamedTuple):
    op: list
    lxml: object
    native: object
    unreachable: int  # nodes of lxml's result no live handle can reach


def is_div026_leak(diff):
    """lxml returns nodes nobody holds a handle to (`x`) that native lacks, they are all
    unreachable from every live handle, and no other node native lacks is among them; native
    may add nodes whose ids the kept subtree blocks in lxml."""
    if diff.lxml[0] != "list" or diff.native[0] != "list":
        return False
    mine = collections.Counter(map(tuple, diff.native[1]))
    theirs = collections.Counter(map(tuple, diff.lxml[1]))
    extra = theirs - mine
    return (
        bool(extra)
        and all(n[1] == "x" for n in extra)
        and sum(extra.values()) <= diff.unreachable
    )


def in_div026(delta):
    """DIV-026: the first divergence is an `id()` that returns unreachable nodes in lxml only.

    Whatever follows is the same state seen later: a value native has freed and lxml still
    holds, or the reverse once lxml has freed the subtree after handing out its nodes.
    """
    return bool(delta) and is_div026_leak(delta[0])


# ---------------------------------------------------------------- documents

DOC = b"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<!--prolog--><?pi-top data?>
<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:cSld name="x"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr/><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="10" y="20"/><a:ext cx="300" cy="400"/></a:xfrm></p:spPr><p:txBody><a:bodyPr/><a:p><a:r><a:rPr lang="en-US" sz="1800"/><a:t>Hello</a:t></a:r><a:r><a:t> </a:t></a:r><!--c1-->tail<?pi2 d?><a:fld id="{1}" type="slidenum"><a:t>3</a:t></a:fld></a:p><a:p><a:r><a:t>12.5</a:t></a:r></a:p></p:txBody></p:sp><p:pic><p:nvPicPr><p:cNvPr id="7" name="Picture 6" descr="d"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="rId2"/></p:blipFill></p:pic></p:spTree></p:cSld><p:timing><p:tnLst><p:par><p:cTn id="1"><p:childTnLst><p:par><p:cTn id="2"/></p:par></p:childTnLst></p:cTn></p:par></p:tnLst></p:timing></p:sld><!--epilog-->"""

ENTITY_DOC = b'<!DOCTYPE a [<!ENTITY e "xyz"><!ENTITY f "q&e;r"><!ENTITY g "<i>in</i>t">]><a x="1&e;2" y="&amp;"><z/>1&e;2<b/>&f;t<c>&g;</c><d xml:lang="en-GB" xml:id="i1">4</d></a>'

PARTS = re.compile(
    r"ppt/(slides/slide\d+|charts/chart\d+|presentation|slideMasters/slideMaster\d+|slideLayouts/slideLayout1)\.xml$"
)


def corpus_parts():
    """Real slide, table, chart, master, layout and presentation parts, deterministic."""
    picked = {"chart": [], "table": [], "slide": [], "other": []}
    for deck in corpus_decks():
        z = read_zip(deck)
        for name in sorted(z.namelist()):
            if not PARTS.search(name):
                continue
            data = z.read(name)
            kind = (
                "chart"
                if "/charts/" in name
                else "table"
                if b"<a:tbl>" in data
                else "slide"
                if "/slides/" in name
                else "other"
            )
            picked[kind].append((f"{deck.name}:{name}", data))
    out = []
    for kind, limit in (("chart", 8), ("table", 4), ("slide", 8), ("other", 6)):
        rng = random.Random(f"{SEED}-{kind}")
        items = picked[kind]
        out += rng.sample(items, min(limit, len(items)))
    return out


# ---------------------------------------------------------------- upstream and recipe expressions


def upstream_expressions():
    """Every `.xpath(...)` argument in python-pptx 1.0.2, literal or %-formatted."""
    import pptx

    root = pathlib.Path(pptx.__file__).parent
    found = set()
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        assigns = {}
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                assigns[node.targets[0].id] = node.value
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "xpath"
            ):
                continue
            if not node.args:
                continue
            arg = node.args[0]
            if isinstance(arg, ast.Name) and arg.id in assigns:
                arg = assigns[arg.id]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                found.add(arg.value)
            elif (
                isinstance(arg, ast.BinOp)
                and isinstance(arg.op, ast.Mod)
                and isinstance(arg.left, ast.Constant)
            ):
                for v in (0, 1, 2, 3, 7, 4294967295):
                    found.add(arg.left.value % v)
    return sorted(found)


def recipe_expressions():
    """`.xpath("...")` arguments in the recipe snippets and their checks."""
    data = json.loads((REPO / "contracts" / "recipes.json").read_text("utf-8"))
    found = set()

    def walk(v):
        if isinstance(v, str):
            found.update(m.group(2) for m in re.finditer(r"xpath\((['\"])(.*?)\1\)", v))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(data)
    return sorted(found)


def test_upstream_inventory_is_complete():
    exprs = upstream_expressions()
    assert len(exprs) >= 45
    assert "//@id" in exprs and "./c:ser[1]/c:cat//c:lvl[1]/c:pt" in exprs
    assert 'c:dLbl[c:idx[@val="7"]]' in exprs
    assert any(
        e.startswith("(../c:catAx | ../c:valAx | ../c:dateAx)/c:axId") for e in exprs
    )
    assert "./a:lnL/a:solidFill/a:srgbClr/@val" in recipe_expressions()


def contexts(root, n, rng):
    els = [e for e in root.iter()]
    picks = [0] + rng.sample(range(len(els)), min(n, len(els)))
    return sorted(set(picks))


@pytest.mark.parametrize(
    "name, data", corpus_parts(), ids=lambda x: x if isinstance(x, str) else ""
)
def test_upstream_and_recipe_expressions_on_corpus(name, data):
    s = Session(data)
    rng = random.Random(f"{SEED}-{name}")
    exprs = upstream_expressions() + recipe_expressions()
    for h in contexts(s.root, 24, rng):
        for e in exprs:
            s.xpath(h, e)
    s.check()


# ---------------------------------------------------------------- generated expressions


AXES = [
    "child",
    "descendant",
    "parent",
    "ancestor",
    "following-sibling",
    "preceding-sibling",
    "following",
    "preceding",
    "attribute",
    "self",
    "descendant-or-self",
    "ancestor-or-self",
]
FUNCS0 = [
    "last()",
    "position()",
    "true()",
    "false()",
    "name()",
    "local-name()",
    "namespace-uri()",
    "string()",
    "string-length()",
    "normalize-space()",
    "number()",
]


class Gen:
    def __init__(self, rng, root):
        self.rng = rng
        tags, attrs, vals, texts = set(), set(), set(), set()
        for el in root.iter():
            if isinstance(el.tag, str):
                q = etree.QName(el)
                pfx = el.prefix
                tags.add(f"{pfx}:{q.localname}" if pfx else q.localname)
                for k, v in el.attrib.items():
                    kq = etree.QName(k)
                    ap = (
                        next((p for p, u in NS if u == kq.namespace), None)
                        if kq.namespace
                        else None
                    )
                    attrs.add(f"{ap}:{kq.localname}" if ap else kq.localname)
                    vals.add(v[:12])
                if el.text and el.text.strip():
                    texts.add(el.text[:12])
        self.chains = []
        for el in root.iter():
            if isinstance(el.tag, str):
                chain = []
                cur = el
                while cur is not None:
                    chain.append(
                        f"{cur.prefix}:{etree.QName(cur).localname}"
                        if cur.prefix
                        else etree.QName(cur).localname
                    )
                    cur = cur.getparent()
                self.chains.append(chain[::-1])
        self.tags = sorted(tags) or ["a"]
        self.attrs = sorted(attrs) or ["id"]
        self.vals = sorted(vals) or ["1"]
        self.texts = sorted(texts) or ["x"]

    def c(self, seq):
        return self.rng.choice(seq)

    def lit(self):
        v = self.c(self.vals + self.texts + ["", "1", "0", "-1.5", " 2 ", "abc"])
        q = "'" if '"' in v else '"'
        return f"{q}{v}{q}" if q not in v else '"x"'

    def num(self):
        return self.c(
            ["0", "1", "2", "3", "1.5", "-1", ".5", "10", "0.1", "1e2", "2.0"]
        )

    def test(self, axis):
        if axis == "attribute":
            return self.c(self.attrs + ["*", "r:*", "node()"])
        return self.c(
            self.tags * 3
            + [
                "*",
                "a:*",
                "p:*",
                "c:*",
                "node()",
                "text()",
                "comment()",
                "processing-instruction()",
            ]
        )

    def step(self, d):
        r = self.rng.random()
        if r < 0.15:
            s = self.c([".", "..", "@" + self.c(self.attrs), "@*"])
        elif r < 0.55:
            s = self.test("child")
        else:
            axis = self.c(AXES)
            s = f"{axis}::{self.test(axis)}"
        if d < 4 and not s.startswith(".") and self.rng.random() < 0.4:
            s += f"[{self.pred(d + 1)}]"
            if self.rng.random() < 0.2:
                s += f"[{self.pred(d + 1)}]"
        return s

    def rel(self, d):
        n = self.rng.randint(1, 3)
        out = self.step(d)
        for _ in range(n - 1):
            out += self.c(["/", "/", "//"]) + self.step(d)
        return out

    def real(self, d):
        chain = self.c(self.chains)
        start = self.rng.randrange(len(chain))
        steps = []
        for t in chain[start:]:
            r = self.rng.random()
            t = "*" if r < 0.1 else t
            if d < 4 and r > 0.9:
                t += f"[{self.pred(d + 1)}]"
            steps.append(t)
        lead = "/" if start == 0 else self.c(["//", "//", "//", ".//"])
        out = lead + "/".join(steps)
        if self.rng.random() < 0.3:
            out += self.c(
                ["/@" + self.c(self.attrs), "/text()", "/@*", "/node()", "/.."]
            )
        return out

    def path(self, d):
        if self.rng.random() < 0.6:
            return self.real(d)
        r = self.rng.random() if d < 5 else 0.9
        if r < 0.2:
            return "/" + self.rel(d) if self.rng.random() < 0.7 else "/"
        if r < 0.35:
            return "//" + self.rel(d)
        if r < 0.45 and d < 3:
            tail = self.pick(
                lambda: "", lambda: "/" + self.rel(d), lambda: "//" + self.rel(d)
            )
            return f"({self.path(d + 1)})[{self.pred(d + 1)}]" + tail
        if r < 0.52 and d < 3:
            return f"{self.path(d + 1)} | {self.path(d + 1)}"
        return self.rel(d)

    def pred(self, d):
        r = self.rng.random()
        if r < 0.25:
            return self.c(
                [
                    "1",
                    "2",
                    "3",
                    "last()",
                    "last()-1",
                    "position()>1",
                    "position()=last()",
                    "0",
                    "1.5",
                ]
            )
        if r < 0.45:
            a = self.c(self.attrs)
            return self.pick(
                lambda: f"@{a}",
                lambda: f"@{a}={self.lit()}",
                lambda: f"@{a}!={self.lit()}",
                lambda: f"@{a}>{self.num()}",
                lambda: f"not(@{a})",
            )
        if r < 0.6 or d > 3:
            return self.rel(d + 1)

        return self.expr(d + 1)

    def pick(self, *makers):
        return self.rng.choice(makers)()

    def func(self, d):
        if d > 4:
            return self.c(FUNCS0)
        p = lambda: self.path(d + 1)
        s = lambda: self.pick(self.lit, p, lambda: self.expr(d + 1))
        n = lambda: self.pick(self.num, p, lambda: self.expr(d + 1))
        lang = lambda: self.c(['"en"', '"EN-gb"', '"de"'])
        return self.pick(
            lambda: f"count({p()})",
            lambda: f"sum({p()})",
            lambda: f"string({p()})",
            lambda: f"string-length({s()})",
            lambda: f"name({p()})",
            lambda: f"local-name({p()})",
            lambda: f"namespace-uri({p()})",
            lambda: f"boolean({p()})",
            lambda: f"not({p()})",
            lambda: f"number({s()})",
            lambda: f"concat({s()}, {s()})",
            lambda: f"concat({s()}, {s()}, {s()})",
            lambda: f"contains({s()}, {s()})",
            lambda: f"starts-with({s()}, {s()})",
            lambda: f"substring({s()}, {n()})",
            lambda: f"substring({s()}, {n()}, {n()})",
            lambda: f"substring-before({s()}, {s()})",
            lambda: f"substring-after({s()}, {s()})",
            lambda: f"normalize-space({s()})",
            lambda: f"translate({s()}, {s()}, {s()})",
            lambda: f"floor({n()})",
            lambda: f"ceiling({n()})",
            lambda: f"round({n()})",
            lambda: f"lang({lang()})",
            lambda: f"id({s()})",
            lambda: self.c(FUNCS0),
        )

    def expr(self, d=0):
        r = self.rng.random()
        if d > 4 or r < 0.4:
            return self.path(d)
        if r < 0.6:
            return self.func(d)
        if r < 0.7:
            op = self.c(["=", "!=", "<", "<=", ">", ">="])
            return f"{self.expr(d + 1)} {op} {self.pick(self.lit, self.num, lambda: self.expr(d + 1))}"
        if r < 0.8:
            op = self.c(["+", "-", "*", "div", "mod"])
            side = lambda: self.pick(self.num, lambda: self.expr(d + 1))
            return f"{side()} {op} {side()}"
        if r < 0.87:
            return f"{self.expr(d + 1)} {self.c(['and', 'or'])} {self.expr(d + 1)}"
        if r < 0.92:
            return "-" + self.expr(d + 1)
        return self.pick(self.lit, self.num)


def generated_cases():
    rng = random.Random(SEED)
    parts = corpus_parts() + [("synthetic", DOC)]
    per = GENERATED // len(parts) + 1
    out = []
    for name, data in parts:
        root = etree.fromstring(data, PARSER)
        gen = Gen(rng, root)
        n = len(list(root.iter()))
        exprs = [(rng.randrange(n), gen.expr()) for _ in range(per)]
        out.append((name, data, exprs))
    return out


@pytest.mark.parametrize(
    "name, data, exprs",
    generated_cases(),
    ids=lambda x: x if isinstance(x, str) else "",
)
def test_generated_expressions_match_lxml(name, data, exprs):
    s = Session(data)
    for h, e in exprs:
        s.xpath(h, e)
    s.check()


def test_generated_count():
    assert sum(len(e) for _, _, e in generated_cases()) >= GENERATED


@pytest.mark.parametrize(
    "name, data, exprs",
    generated_cases()[:6],
    ids=lambda x: x if isinstance(x, str) else "",
)
def test_generated_expressions_in_detached_contexts(name, data, exprs):
    """The same expressions from a removed subtree and from a deep copy (own document)."""
    s = Session(data)
    rng = random.Random(f"{SEED}-detached-{name}")
    kids = [
        i for i, el in enumerate(s.handles) if el.getparent() is not None and len(el)
    ]
    child = rng.choice(kids)
    parent = s.handles.index(s.handles[child].getparent())
    copied = rng.choice(kids)
    s.remove(parent, child)
    s.deepcopy(copied)
    for _, e in exprs[:60]:
        s.xpath(child, e)
        s.xpath(len(s.handles) - 1, e)
        s.xpath(parent, e)
    s.check()


LOCAL = [
    ".",
    ".//*",
    "*",
    "descendant::node()",
    "following-sibling::*",
    "preceding-sibling::*",
    ".//text()",
    "@*",
    "*/@*",
]
GLOBAL = [
    "/*",
    "//*",
    "//text()",
    "/descendant::*[2]",
    "//@*",
    "/",
    "/node()",
    "//*[last()]",
]


def cross_tree_exprs(rng, n):
    out = [
        "(. | /*)",
        ". | /*",
        "/* | .",
        "(.//* | //*)[1]",
        "(.//* | //*)[last()]",
        "count(. | /)",
        "string(. | /*)",
    ]
    for _ in range(n):
        parts = [rng.choice(LOCAL + GLOBAL) for _ in range(rng.randint(2, 4))]
        e = " | ".join(parts)
        r = rng.random()
        if r < 0.3:
            e = f"({e})[{rng.choice(['1', '2', '3', 'last()', 'last()-1', 'position() > 1'])}]"
        elif r < 0.45:
            e = f"{rng.choice(['string', 'name', 'count', 'local-name', 'boolean', 'sum'])}({e})"
        elif r < 0.55:
            e = f"({e})/{rng.choice(['..', '*', '@*', 'text()'])}"
        out.append(e)
    return out


@pytest.mark.parametrize(
    "name, data",
    corpus_parts()[:8] + [("synthetic", DOC)],
    ids=lambda x: x if isinstance(x, str) else "",
)
def test_cross_tree_unions_sort_like_libxml2(name, data):
    """Unions of nodes from a removed subtree, a parentless sibling chain and the document:
    libxml2's timsort sees -2 for nodes of different trees and keeps its merge order."""
    s = Session(data)
    rng = random.Random(f"{SEED}-cross-{name}")
    kids = [
        i
        for i, el in enumerate(s.handles)
        if el.getparent() is not None and len(el) >= 2
    ]
    a = rng.choice(kids)
    parent = s.handles.index(s.handles[a].getparent())
    s.remove(parent, a)
    b_el = s.handles[a][0]
    b = s.handles.index(b_el)
    c = s.handles.index(s.handles[a][1])
    s.remove(a, b)
    s.remove(a, c)
    s.addnext(b, c)
    exprs = cross_tree_exprs(rng, 80)
    for h in (a, b, c, parent):
        for e in exprs:
            s.xpath(h, e)
    s.check(limit=10)


# ---------------------------------------------------------------- hand-picked semantics

SEMANTICS = [
    "/",
    "/..",
    "/node()",
    "/*",
    "..",
    "/comment()",
    "string(/)",
    "name(/)",
    "count(//node())",
    "//text()",
    "//a:t/text()",
    "//@*",
    "//a:off/@*",
    "//p:cNvPr/@name",
    "//a:r[2]/a:t/text()",
    "//comment()/following-sibling::node()",
    "//processing-instruction()",
    "//processing-instruction('pi2')",
    "name(//processing-instruction())",
    "string(//comment())",
    "//a:p/node()",
    "//a:p/text()",
    "//a:fld/preceding-sibling::node()",
    "//a:fld/preceding::node()[1]",
    "//a:fld/ancestor::*",
    "//a:fld/ancestor::*[1]",
    "//a:fld/ancestor::*[last()]",
    "(//a:fld/ancestor::*)[1]",
    "//a:t[1]",
    "(//a:t)[1]",
    "(//a:t)[last()]",
    "//a:t[last()]",
    "(//a:t)[2]",
    "//a:r/a:t[.='Hello']",
    "//a:t = 'Hello'",
    "//a:t != 'Hello'",
    "//a:t = 12.5",
    "//a:t > 12",
    "//a:t < //a:t",
    "//a:off/@x + //a:off/@y",
    "sum(//a:ext/@*)",
    "//p:cNvPr[@id > 1]/@name",
    "//p:cNvPr[@id = '2' or @id = 7]",
    "//*[@id][2]",
    "//p:cTn/@id",
    "/p:sld/p:timing//p:cTn/@id",
    "//p:cTn[not(p:childTnLst)]",
    "count(//p:par)",
    "//a:r[a:t]/a:rPr/@sz",
    "//*[local-name()='off']",
    "//*[namespace-uri()='http://schemas.openxmlformats.org/drawingml/2006/main'][1]",
    "name(//a:blip/@r:embed)",
    "local-name(//a:blip/@r:embed)",
    "namespace-uri(//a:blip/@r:embed)",
    "//@r:embed",
    "//@r:*",
    "//a:*[2]",
    "//p:*[@name]",
    "string(//a:p)",
    "normalize-space(//a:p[1])",
    "string-length(//a:p[1])",
    "//a:t[string-length(.) > 3]",
    "//a:t[contains(., 'l')]",
    "//a:t[starts-with(., 'H')]",
    "substring-before(//a:t, 'l')",
    "substring-after(//a:t, 'l')",
    "translate(//a:t, 'Hel', 'hE')",
    "concat(//a:t, '-', //p:cNvPr/@id)",
    "//a:p[2]/a:r/a:t + 1",
    "round(//a:p[2]//a:t)",
    "floor(-//a:p[2]//a:t)",
    "ceiling(//a:p[2]//a:t)",
    "number(//a:t)",
    "boolean(//a:nothing)",
    "not(//a:nothing)",
    "//a:nothing = //a:nothing",
    "//a:nothing != 1",
    "true() = //a:t",
    "false() = //a:nothing",
    "//a:t[position() = last()]",
    "//a:r[position() mod 2 = 0]",
    "//a:r[last()]/preceding-sibling::*",
    "//a:xfrm/following::*[1]",
    "//a:xfrm/following::node()",
    "//a:xfrm/descendant-or-self::*",
    "//a:off/self::a:off",
    "//a:off/self::*/@x",
    "//a:off/@x/..",
    "//a:off/@x/ancestor::*[1]",
    "//a:off/@x/following::*[1]",
    "//a:off/@x/preceding::*[1]",
    "//a:off/@x/following-sibling::node()",
    "//a:off/@x/self::node()",
    "//a:off/@x/parent::*",
    "//a:off/@x/descendant-or-self::node()",
    "//@x | //@y | //a:off",
    "//a:off | //@x",
    "count(//a:t | //a:r)",
    "1 div 3",
    "string(1 div 3)",
    "string(123456789012)",
    "string(0.000001)",
    "string(1e20)",
    "string(-0)",
    "string(0.1 + 0.2)",
    "string(-1 div 0)",
    "string(0 div 0)",
    "2 mod 0",
    "-5 mod 3",
    "5.5 mod -2",
    "1 = 1 = 1",
    "number(' 12 ')",
    "number('1e3')",
    "number('-.5')",
    "number('.')",
    "number('+1')",
    "number('0x10')",
    "substring('12345', 1.5, 2.6)",
    "substring('12345', 0, 3)",
    "substring('12345', 0 div 0, 3)",
    "substring('12345', -42, 1 div 0)",
    "substring('ünïcødé', 2, 3)",
    "string-length('ünï')",
    "round(2.5)",
    "round(-2.5)",
    "round(-0.4)",
    "string(round(-0.4))",
    "translate('ünï', 'ü', 'u')",
    "lang('en')",
    "id('x')",
    "concat('a', 'b', 1, true())",
    "'a' < 'b'",
    "'2' < '3'",
    "1 + true()",
    "true() > false()",
    "- - 1",
    "1--1",
    "div",
    "div div div",
    "mod",
    "and",
    "or or or",
    "a:t",
    "string(",
    "count(",
    "concat('a', 'b'",
    "count(.//*",
    "*/a:t",
    "./*[1]/p:nvPr/p:ph",
    "//p:cNvPr/@id[. > 1]",
    "//p:cNvPr[@descr]/@id",
    "//*[@descr='d']",
    "//*[@name='']",
    "//*[@name!='']/@name",
    "//a:t[. = ' ']",
    "//a:t[normalize-space(.) = '']",
    "(//p:cNvPr/@id)[last()]",
    "(//@id)[2]",
    "//p:cNvPr[2]/@id",
    "//p:sp//a:t[1]",
    "(//p:sp//a:t)[1]",
    "//p:sp/descendant::a:t[2]",
    "//p:sp/descendant::a:t[last()]",
    "//a:fld/@id",
    "//a:fld/@type = 'slidenum'",
    "//a:rPr[@lang='en-US' and @sz=1800]",
    "count(/p:sld/p:cSld/p:spTree/*)",
    "/p:sld/p:cSld/@name",
    "//p:cSld[@name]/p:spTree/p:sp[1]/p:nvSpPr/p:cNvPr",
    "//a:t[ancestor::p:sp]",
    "//a:t[not(ancestor::a:fld)]",
    "//*[count(*) > 2]",
    "//*[count(@*) = 2]/@*",
    "//*[text()]",
    "//*[comment()]",
    "//*[processing-instruction()]",
    "//node()[self::comment()]",
    "//node()[not(self::*)]",
    "//text()[. = 'tail']/..",
    "//text()[. = 'tail']/preceding-sibling::node()[1]",
    "//text()[. = 'tail']/following-sibling::node()",
    "//text()/parent::a:t",
    "//text()[1]",
    "(//text())[1]",
    "(//text())[last()]",
    "//a:t/text()[1]",
    "/descendant::node()[3]",
    "/descendant-or-self::node()[1]",
    "//p:cTn[@id=2]/ancestor-or-self::p:cTn/@id",
    "//p:cTn[@id=2]/ancestor::p:par[2]",
]


def test_hand_picked_semantics_match_lxml():
    s = Session(DOC)
    for h in (0, 5, 17, 30, 40):
        for e in SEMANTICS:
            s.xpath(h, e)
    s.check(limit=20)


def test_text_and_tail_edits_match_lxml():
    s = Session(DOC)
    t = next(i for i, el in enumerate(s.handles) if el.tag == f"{{{PPTX_NSMAP['a']}}}t")
    s.set_text(t, "")
    s.set_text(t, "", tail=True)
    s.set_text(0, "lead")
    s.set_text(0, "after", tail=True)
    for e in [
        "//a:t[1]/text()",
        "//a:t[1]/node()",
        "string(//a:t[1])",
        "//a:t[1]/following-sibling::node()",
        "/node()",
        "string(/)",
        "/text()",
        "//text()",
        "count(//text())",
    ]:
        s.xpath(0, e)
        s.xpath(t, e)
    s.check()


ENTITY_EXPRS = [
    "string(.)",
    "node()",
    "text()",
    "string(@x)",
    "@x",
    "@y",
    "count(node())",
    ".//node()",
    "string(node()[2])",
    "name(node()[2])",
    "node()[2]/self::*",
    "node()[2]/node()",
    "node()[2]/self::text()",
    "string-length(.)",
    "node()[2]/following-sibling::node()[1]",
    "node()[2]/parent::*",
    "//text()",
    "normalize-space(node()[2])",
    "node()[2] = 'xyz'",
    ". = '1xyz2qxyzrtint4'",
    "@x = '1xyz2'",
    "c = 'int'",
    "string(c)",
    "c/node()",
    "number(d)",
    "boolean(node()[2]/self::node())",
    "count(//node())",
    "b/following-sibling::node()",
    "lang('en')",
    "d[lang('EN')]",
    "lang('en-gb')",
    "id('i1')",
    "id('i1 i2')",
    "d/@xml:lang",
    "name(d/@xml:id)",
]


def test_entity_references_match_lxml():
    """Entity references are invisible to node tests and expand in string values. Contexts
    are elements: lxml walks into the DTD from an entity reference (DIV-023)."""
    s = Session(ENTITY_DOC)
    for h in [i for i, el in enumerate(s.handles) if isinstance(el.tag, str)]:
        for e in ENTITY_EXPRS:
            s.xpath(h, e)
    s.check()


# ---------------------------------------------------------------- errors

INVALID = [
    "",
    " ",
    "///",
    "a[",
    "1 +",
    "@",
    "child::",
    "p:",
    '"abc',
    "'abc",
    "1.2.3",
    "a:t[1",
    "*|",
    "boo::x",
    "a:t]",
    "a:t)",
    "(a:t",
    "a:t[]",
    "[1]",
    "a:t[1]]",
    "f(",
    "count(1,",
    "comment(x)",
    "processing-instruction(pi)",
    "processing-instruction('pi' x)",
    "text(1)",
    "node( ",
    "foo()",
    "true(1)",
    "count()",
    "count(1)",
    "name(1)",
    "last()",
    "position()",
    "concat('a')",
    "substring('a')",
    "substring('a', 1, 2, 3)",
    "sum(1)",
    "local-name('a')",
    "translate('a', 'b')",
    "1[1]",
    "(1)[1]",
    "'a' | //a:t",
    "count(//a:t | 1)",
    "(//a:t)[1] | 2",
    "1/a:t",
    "'x'//a:t",
    "$x",
    "$p:x",
    "$q:x",
    "a:t[$x]",
    "a:t/$x",
    "--",
    "a:t!",
    "a:t=",
    "a:t=>1",
    "1 <",
    "and 1",
    "@@x",
    "..x",
    "a:t/[1]",
    "/[1]",
    "a:t/..[1]",
    "./*[",
    "*[@]",
    "*[@*",
    "child::*::*",
    "ancestor::",
    "following::text(",
    "a:t/@x::y",
    "//nothing/namespace::*",
    "//nothing[namespace::*]",
    "1" + "+1" * 5000,
    "(" * 600 + "1" + ")" * 600,
    "(" * 499 + "1" + ")" * 499,
    "-" * 6000 + "1",
    "string(" * 300 + ")" * 300,
    "a:" + "b" * 60000,
    "x" + "y" * 60000 + "()",
    "x" * 49990 + "(1)",
]
UNDEFINED_PREFIX = [
    "q:x",
    "//q:x",
    "@q:x",
    "q:*",
    "@q:*",
    "q:f()",
    "a:t/q:x",
    "//nothing/q:x",
    "//nothing[q:x]",
    "false() and q:x",
    "true() or q:x",
    "(//a:t | //a:r[q:x])[1]",
    "//a:t | //a:r[q:x]",
    "(//a:r | //a:t[q:x])[1]",
    "(//a:t | //a:r[q:x])[last()]",
    "count(q:x)",
    "//a:t[1][q:x]",
    "//a:t[5][q:x]",
    "q:x | a:t",
    "exsl:node-set(.)",
    "math:max(//@id)",
    "re:test('a', 'b')",
    "$q:v",
    "a:f()",
    "p:last()",
]


def test_invalid_syntax_errors():
    s = Session(DOC)
    for e in INVALID:
        s.xpath(5, e)
    s.check(limit=20)


def test_undefined_prefix_errors():
    s = Session(DOC)
    for e in UNDEFINED_PREFIX:
        s.xpath(5, e)
        s.xpath(5, e, ns=None)
    s.check(limit=20)


def test_namespace_argument_errors():
    """Checked entry by entry (prefix, then URI, then both encoded) before the expression."""
    s = Session(DOC)
    bad_ns = (
        [["", "urn:x"]],
        [[None, "urn:x"]],
        [["x", "urn:x"], ["", "urn:y"]],
        [["p", ""]],
        [["p", None]],
        [["p", "a\x00"]],
        [["p\x00", "u"]],
        [["", ""]],
        [["p\x00", ""]],
        [["p", "u"], ["q", None]],
        [["x", "urn:x"]],
    )
    for ns in bad_ns:
        for e in ("x:a", "1 +", "a\x00"):
            s.xpath(5, e, ns)
    s.check()


ID_DOC = (
    b'<r xmlns:p="urn:p"><a xml:id="i1">1</a><b xml:id="i2"><c xml:id="i3"/></b>'
    b'<d>dup</d><e xml:id=" i4 "/></r>'
)


XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
MOVE_XML = b'<r><a/><g><f xml:id="i1"><h xml:id="i2"/></f></g><k/></r>'


@pytest.mark.parametrize(
    "xml, steps",
    [
        (b'<r><a/><b xml:id="i1"/><c/></r>', [("set", 1, "i1")]),
        (b'<r><a xml:id="i1"/><b/></r>', [("set", 2, "i1"), ("set", 1, "z")]),
        (b'<r><a xml:id="i1"/><b/></r>', [("set", 2, "i1"), ("unset", 1)]),
        (b"<r><a/><b/></r>", [("set", 2, "i1"), ("set", 1, "i1")]),
        (
            b'<r><a xml:id="i1"/><b xml:id="i2"/></r>',
            [("set", 1, "i2"), ("set", 2, "i3"), ("set", 1, "i3")],
        ),
        (
            b'<r><a xml:id="i1"><b/></a></r>',
            [("remove", 0, 1), ("set", 2, "i1"), ("unset", 1)],
        ),
        (b'<r><a xml:id="i1"/><b/></r>', [("set", 2, "i1"), ("set", 2, "i9")]),
        (
            b'<r><a xml:id="i1"/><b/></r>',
            [("remove", 0, 1), ("drop", 1), ("set", 2, "i1")],
        ),
        (
            b'<r><a xml:id="i1"/></r>',
            [("deepcopy", 1), ("set", 1, "z"), ("append", 0, 2), ("set", 2, "i2")],
        ),
        (
            b'<r><a><b xml:id="i1"/></a><c/></r>',
            [("drop", 2), ("clear", 1), ("set", 3, "i1")],
        ),
        (b'<r><a xml:id="i1"/></r>', [("set", 0, "i1"), ("deepcopy", 0)]),
        (
            b"<r><a/></r>",
            [
                ("deepcopy", 1),
                ("set", 2, "i1"),
                ("append", 2, 1),
                ("remove", 2, 1),
                ("drop", 2),
            ],
        ),
        (MOVE_XML, [("append", 1, 3)]),
        (MOVE_XML, [("append", 1, 3), ("set", 3, "i3"), ("set", 5, "i1")]),
        (MOVE_XML, [("append", 1, 3), ("set", 3, "i1"), ("set", 4, "i2")]),
        (MOVE_XML, [("set", 3, ""), ("append", 1, 3), ("set", 3, "i1")]),
        (MOVE_XML, [("append", 2, 3)]),
        (MOVE_XML, [("insert", 1, 5, 3)]),
        (MOVE_XML, [("setslice", 0, 3, None, None, [3])]),
        (MOVE_XML, [("setslice", 1, None, None, -1, [3])]),
        (MOVE_XML, [("setslice", 0, 1, 0, -1, [3])]),
        (MOVE_XML, [("addnext", 1, 3)]),
        (MOVE_XML, [("insert", 0, 0, 3)]),
    ],
    ids=[
        "dup-set-on-earlier",
        "registered-changed",
        "registered-deleted",
        "later-set-first",
        "chain",
        "removed-then-deleted",
        "e-dup-then-change",
        "f-freed-then-reused",
        "g-copy-moved-changed",
        "h-clear-freed",
        "copy-keeps-first-duplicate",
        "copied-root-kept-by-a-live-proxy",
        "move-append-unregisters",
        "move-append-then-set",
        "move-append-then-reset-same",
        "move-keeps-the-type-of-an-unregistered-attribute",
        "move-append-last-child",
        "move-insert-at-end",
        "move-slice-append",
        "move-slice-reverse-end",
        "move-slice-reverse-before-keeps",
        "move-addnext-keeps",
        "move-insert-before-sibling-keeps",
    ],
)
def test_id_registration_order_matches_libxml2(xml, steps):
    """`xmlAddIDInternal`: the first registration of a value wins; changing or deleting the
    registered attribute drops the entry (`xmlRemoveID`) without promoting a later holder."""
    s = Session(xml)
    for st in steps:
        if st[0] == "set":
            s.set_attr(st[1], XML_ID, st[2])
        elif st[0] == "unset":
            s.unset_attr(st[1], XML_ID)
        elif st[0] == "drop":
            s.drop(st[1])
        elif st[0] == "clear":
            s.clear(st[1])
        elif st[0] == "deepcopy":
            s.deepcopy(st[1])
        elif st[0] == "append":
            s.append(st[1], st[2])
        elif st[0] == "insert":
            s.insert(st[1], st[2], st[3])
        elif st[0] == "setslice":
            s.setslice(*st[1:])
        elif st[0] == "addnext":
            s.addnext(st[1], st[2])
        else:
            s.remove(st[1], st[2])
        for h, handle in enumerate(s.handles):
            if handle is None:
                continue
            for e in (
                'id("i1")',
                'id("i2")',
                'id("i3")',
                'id("i9")',
                'id("z")',
                'count(id("i1 i2 i3 i9 z"))',
            ):
                s.xpath(h, e)
    s.check()


def test_id_function_sees_the_id_table_including_removed_elements():
    """An element removed from the tree keeps its registration, as in libxml2's ID table."""
    s = Session(ID_DOC)
    exprs = [
        'id("i1")',
        'id("i2 i3")',
        'id("i3 i2 i1 i3")',
        'id(" i4 ")',
        'id("i4")',
        'id("nope")',
        "id(//e/@xml:id)",
        'count(id("i1 i2 i3"))',
        'id("i5")',
        'id("i1")/text()',
    ]
    for h in (0, 1, 3):
        for e in exprs:
            s.xpath(h, e)
    s.set_attr(4, "{http://www.w3.org/XML/1998/namespace}id", "i1")
    for e in exprs:
        s.xpath(0, e)
    s.remove(0, 2)
    s.set_attr(5, "{http://www.w3.org/XML/1998/namespace}id", "i5")
    for h in (0, 2, 3):
        for e in exprs:
            s.xpath(h, e)
    s.check()


def test_non_xml_expression_is_a_value_error():
    s = Session(DOC)
    for e in ["a\x00b", "a\x01", "\x7f", "￾"]:
        s.xpath(5, e)
    s.check()


# ---------------------------------------------------------------- divergences (DIV-021, DIV-022)

DIVERGENT = [
    "namespace::*",
    "//namespace::*",
    "count(namespace::*)",
    "//a:t[namespace::*]",
]


def test_namespace_axis_matches_lxml():
    """Namespace results, predicates, parents and conversions match lxml on this corpus."""
    session = Session(DOC)
    for expr in DIVERGENT + [
        "namespace::xml",
        "namespace::node()",
        "namespace::*[1]",
        "namespace::*[last()]",
        "namespace::*/..",
        "name(namespace::*[1])",
        "local-name(namespace::*[1])",
        "namespace-uri(namespace::*[1])",
        "string(namespace::*[1])",
        "namespace::* | @*",
        "@* | namespace::*",
        "//nothing/namespace::*",
        "boolean(namespace::*)",
    ]:
        session.xpath(0, expr)
    session.check()


def test_divergence_variables_cannot_be_bound():
    """DIV-021: lxml binds `$x` from `xpath()` keyword arguments; native has no way to."""
    log = json.loads(
        _native._xml_edit_script(DOC, json.dumps([["xpath", 0, "$x", NS_PAIRS]]))
    )[0]
    assert log == ["XPathEvalError: Undefined variable"]
    root = etree.fromstring(DOC, PARSER)
    assert root.xpath("$x", x=1.0) == 1.0


def test_divergence_extension_functions_are_not_registered():
    """DIV-022: lxml registers EXSLT functions when a prefix maps to their namespace."""
    exslt = [
        ["math", "http://exslt.org/math"],
        ["str", "http://exslt.org/strings"],
        ["p", PPTX_NSMAP["p"]],
    ]
    ops = [
        ["xpath", 0, "math:max(//p:cNvPr/@id)", exslt],
        ["xpath", 0, "str:concat('a')", exslt],
    ]
    log = json.loads(_native._xml_edit_script(DOC, json.dumps(ops)))[0]
    assert log == ["XPathEvalError: Unregistered function"] * 2
    root = etree.fromstring(DOC, PARSER)
    assert root.xpath("math:max(//p:cNvPr/@id)", namespaces=dict(exslt)) == 7.0


# ---------------------------------------------------------------- ElementPath

EP_PATHS = [
    "a:t",
    "p:cSld",
    "p:cSld/p:spTree",
    "*",
    ".",
    "..",
    "*/*",
    ".//a:t",
    ".//*",
    "p:cSld//a:r",
    "p:cSld/..",
    "a:t[1]",
    "a:r[2]",
    "a:r[last()]",
    "a:r[last()-1]",
    "*[@id]",
    "*[@id='2']",
    "*[@name='Title 1']",
    "*[a:t]",
    "a:r[a:t='Hello']",
    "a:t[.='Hello']",
    ".//a:t[.='3']",
    ".//p:cNvPr[@id]",
    ".//*[@descr]",
    "{http://schemas.openxmlformats.org/presentationml/2006/main}cSld",
    "{*}cSld",
    "{*}*",
    "{}x",
    ".//{*}t",
    "p:cSld/",
    "p:cSld//",
    ".//",
    "",
    "/p:cSld",
    "//a:t",
    "@id",
    "(",
    "[",
    "a:t[0]",
    "a:t[-1]",
    "a:t[x y]",
    "a:t[text()]",
    "a:t[last()+1]",
    "a:t[last()-x]",
    "q:x",
    ".//q:x",
    " a:t",
    "a:t ",
    "{",
    "{x",
    ".//a:r[1]",
    ".//a:r[2]",
    ".//*[2]",
    "p:cSld/p:spTree/*[3]",
    "*[@x]",
    "*[@{}x]",
    "*[@{x]",
    "*[@=1]",
    "a:t::x",
    "a:t//*[1]",
    ".//a:off[@x='10']",
    './/a:off[@x="10"]',
    "a:x/*",
    "p:",
    "p:*",
    ".//p:*[1]",
    ".//a:t[1][.='Hello']",
    "x[1]",
    "*[1]",
    "*[2]",
    "*[last()]",
    "*[3][@id]",
]
EP_NS = [
    None,
    NS_PAIRS,
    [["p", PPTX_NSMAP["p"]]],
    [[None, PPTX_NSMAP["a"]]],
    [["", PPTX_NSMAP["p"]]],
    [[None, "urn:x"], ["", "urn:y"]],
    [],
]


@pytest.mark.parametrize("method", ["find", "findall", "iterfind", "findtext"])
def test_elementpath_matches_lxml(method):
    s = Session(DOC)
    for h in (0, 1, 2, 5, 13, 16, 20):
        for p in EP_PATHS:
            for ns in EP_NS:
                s.ep(method, h, p, ns)
    s.check(limit=20)


@pytest.mark.parametrize(
    "name, data", corpus_parts()[:10], ids=lambda x: x if isinstance(x, str) else ""
)
def test_elementpath_generated_on_corpus(name, data):
    s = Session(data)
    rng = random.Random(f"{SEED}-ep-{name}")
    gen = Gen(rng, s.root)
    for _ in range(150):
        h = rng.randrange(len(s.handles))
        steps = []
        for _ in range(rng.randint(1, 3)):
            t = rng.choice(
                [
                    gen.c(gen.tags),
                    "*",
                    ".",
                    "..",
                    "//" + gen.c(gen.tags),
                    "{*}" + gen.c(gen.tags).split(":")[-1],
                ]
            )
            if rng.random() < 0.4:
                t += rng.choice(
                    [
                        "[1]",
                        "[2]",
                        "[last()]",
                        f"[@{gen.c(gen.attrs)}]",
                        f"[{gen.c(gen.tags)}]",
                        f"[@{gen.c(gen.attrs)}='{gen.c(gen.vals)}']",
                    ]
                )
            steps.append(t)
        path = "/".join(steps)
        if path.startswith("//"):
            path = "." + path
        path = path.replace("///", "//")
        s.ep(rng.choice(["find", "findall", "findtext"]), h, path, NS_PAIRS)
    s.check(limit=20)


DTD_DOC = b'<!DOCTYPE a [<!ATTLIST b k ID #IMPLIED><!-- in dtd --><!ENTITY e "xyz">]><a><b k="x1"/><!--c-->&e;<z/></a>'


def test_divergence_internal_subset_is_outside_the_xpath_tree():
    """DIV-023: libxml2 links the DOCTYPE's internal subset into the tree XPath walks; native
    leaves it out, and entity references are leaves on every axis."""
    exprs = [
        'id("x1")',
        "//comment()",
        "string(/)",
        "count(/descendant::node())",
        "z/preceding::node()",
        "b/following::node()",
    ]
    log = json.loads(
        _native._xml_edit_script(
            DTD_DOC, json.dumps([["xpath", 0, e, None] for e in exprs])
        )
    )[0]
    assert [json.loads(x) for x in log] == [
        ["list", []],
        ["list", [["node", "2"]]],
        ["s", "xyz"],
        ["num", "4.0"],
        ["list", [["node", "1"], ["node", "2"]]],
        ["list", [["node", "2"], ["node", "4"]]],
    ]
    root = etree.fromstring(DTD_DOC, PARSER)
    assert len(root.xpath('id("x1")')) == 1
    assert [c.text for c in root.xpath("//comment()")] == [" in dtd ", "c"]
    assert root.xpath("string(/)") == "xyzxyz"


def long_decimals():
    rng = random.Random(f"{SEED}-decimals")
    out = [
        "0.55471067243295025",
        "0.49999999999999994",
        "354814542124720198",
        "12.3456789012345678901",
        "0.1000000000000000055511151231257827",
    ]
    for _ in range(1500):
        ip = rng.choice(
            [
                "0",
                str(rng.randrange(10)),
                str(rng.randrange(10**6)),
                str(rng.randrange(10**18)),
            ]
        )
        fp = "".join(rng.choice("0123456789") for _ in range(rng.randint(14, 22)))
        exp = rng.choice(["", "", f"e{rng.randint(-30, 30)}"])
        out.append(f"{ip}.{fp}{exp}")
    for _ in range(300):
        out.append(
            "".join(rng.choice("0123456789") for _ in range(rng.randint(15, 22)))
        )
    return out


def test_long_decimal_literals_and_numbers_match_lxml():
    """Each lxml wheel's libxml2 fuses its XPath digit loops differently (DIV-025)."""
    s = Session(DOC)
    for d in long_decimals():
        s.xpath(0, d)
        s.xpath(0, f'number("{d}")')
        s.xpath(0, f"round({d})")
        s.xpath(0, f"{d} < 0.5")
        s.xpath(0, f"string({d})")
    s.check(limit=10)


LINEAR_DEEP = [
    "string(.)",
    "count(//x)",
    "count(.//text())",
    "string-length(string(/))",
    "count((//x)[last()]/ancestor::*)",
    "name((//x)[last()])",
    "count(/descendant::node()[last()]/preceding::*)",
    "count((//x)[last()]/following::node())",
    "ep:.//x",
]
# Every node's string value is a walk to the bottom of the chain, so these are quadratic in
# lxml as well and run on a shallower chain.
QUADRATIC_DEEP = [
    ".//x = 'deep'",
    "sum(//x)",
    "boolean(//x[. = 'deep'])",
    "//x != 'deep'",
]


def native_deep(depth, exprs):
    import subprocess
    import sys

    code = (
        "import json\n"
        "from rusty_pptx import _native\n"
        f"print(json.dumps(_native._xpath_deep_chain({depth}, {exprs!r})))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return [tuple(x) for x in json.loads(proc.stdout)]


@pytest.mark.parametrize("depth", [0, 1, 199, 200, 201, 400])
def test_native_deep_chain_uses_the_requested_depth(depth):
    exprs = ["count(//x)", "string(/*)", "ep:.//x"]
    assert native_deep(depth, exprs) == lxml_deep(depth, exprs)


def lxml_deep(depth, exprs):
    root = etree.Element("r")
    cur = root
    for _ in range(depth):
        cur = etree.SubElement(cur, "x")
    cur.text = "deep"
    out = []
    for e in exprs:
        if e.startswith("ep:"):
            out.append(("count", str(len(root.findall(e[3:])))))
            continue
        v = root.xpath(e)
        if isinstance(v, bool):
            out.append(("bool", str(v).lower()))
        elif isinstance(v, float):
            out.append(("num", repr(v)))
        elif isinstance(v, str):
            out.append(("str", str(v)))
        else:
            out.append(("items", str(len(v))))
    return out


def linear_expected(depth):
    n = repr(float(depth))
    return [
        ("str", "deep"),
        ("num", n),
        ("num", "1.0"),
        ("num", "4.0"),
        ("num", n),
        ("str", "x"),
        ("num", "0.0"),
        ("num", "0.0"),
        ("count", str(depth)),
    ]


def test_deep_api_built_tree_does_not_overflow_the_stack():
    """A 200k-deep chain built through the tree API (the parser stops at 256): every walk is
    iterative. Native runs in a subprocess so a stack overflow fails the test, not the run.
    lxml builds deep chains in quadratic time, so it pins the expected values at 2,000 and
    5,000 levels; the 200k values follow the same formula."""
    for depth in (2_000, 5_000):
        assert lxml_deep(depth, LINEAR_DEEP) == linear_expected(depth)
        assert native_deep(depth, LINEAR_DEEP) == linear_expected(depth)
        assert native_deep(depth, QUADRATIC_DEEP) == lxml_deep(depth, QUADRATIC_DEEP)
    assert native_deep(200_000, LINEAR_DEEP) == linear_expected(200_000)
    assert native_deep(20_000, ["sum(//x)", ".//x = 'deep'"]) == [
        ("num", "nan"),
        ("bool", "true"),
    ]


DIV026_XML = b'<r><a xml:id="i1"><b xml:id="i2"/><c/></a><d/></r>'
DIV026_LEAK = [("remove", 0, 1), ("drop", 2), ("drop", 1)]
DIV026_IDS = ("xpath", 0, 'id("i1 i2")', [])


def div026_session(steps, other=False):
    s = Session(DIV026_XML)
    if other:
        s._record(
            ["parse", '<other><kid xml:id="i1"/></other>'],
            lambda: s.handles.append(
                etree.fromstring(b'<other><kid xml:id="i1"/></other>', PARSER)
            ),
            lambda _: "ok",
        )
    for name, *args in DIV026_LEAK + steps:
        getattr(s, name)(*args)
    return s


def div026_delta(steps, other=False):
    delta = div026_session(steps, other).delta()
    assert in_div026(delta)
    return [(d.op[0], d.op[1], d.lxml, d.native) for d in delta]


NO_HANDLE = ["node", "x"]


def test_divergence_unreachable_subtree_keeps_its_ids_in_lxml():
    """DIV-026: `a` loses its last proxy while its child `c` still has one, so lxml keeps
    `a` and its ids; when `c` moves out, native reclaims `a` and forgets them."""
    leaked = ["list", [NO_HANDLE, NO_HANDLE]]
    assert div026_delta([("append", 0, 3), DIV026_IDS]) == [
        ("xpath", 0, leaked, ["list", []])
    ]
    assert div026_delta([("append", 5, 3), DIV026_IDS], other=True) == [
        ("xpath", 0, leaked, ["list", []])
    ]


def test_divergence_unreachable_subtree_frees_in_lxml_once_observed():
    """DIV-026: lxml frees the kept subtree when `id()` hands out its nodes and they die,
    so a value it blocked first and then released is the follow-on difference."""
    leaked = ["list", [NO_HANDLE, NO_HANDLE]]
    d = div026_delta(
        [
            ("append", 0, 3),
            ("set_attr", 4, XML_ID, "i1"),
            DIV026_IDS,
            ("set_attr", 4, XML_ID, "i2"),
            ("xpath", 4, 'id("i1 i2")', []),
        ]
    )
    assert d == [
        ("xpath", 0, leaked, ["list", [["node", "4"]]]),
        ("xpath", 4, ["list", []], ["list", [["node", "4"]]]),
    ]


def test_div026_classifier_rejects_other_differences():
    node = ["list", [["node", "1"]]]
    leak = ["list", [NO_HANDLE]]

    def diff(lxml, native, unreachable=1):
        return Diff(["xpath"], lxml, native, unreachable)

    assert not in_div026([])
    assert not in_div026([diff(node, ["list", []])])
    assert not in_div026([diff(["list", [["node", "2"]]], node)])
    assert not in_div026([diff(["num", "1"], ["num", "2"])])
    assert in_div026([diff(["list", [NO_HANDLE, ["node", "1"]]], node)])
    assert in_div026([diff(leak, node)])
    assert not in_div026([diff(leak, ["list", []], unreachable=0)])


def test_copied_document_root_is_reachable_not_a_div026_leak():
    """The copy `c` is the root of the document `a` was moved into, so lxml (and native) keep
    it and its ids while `a` lives, although no handle reaches it through the tree."""
    s = Session(b"<r><a/></r>")
    for step in (
        ("deepcopy", 1),
        ("set_attr", 2, XML_ID, "i1"),
        ("append", 2, 1),
        ("remove", 2, 1),
        ("drop", 2),
        ("xpath", 1, 'id("i1")', []),
    ):
        getattr(s, step[0])(*step[1:])
    assert s.expected[-1] == ["list", [NO_HANDLE]]
    assert s.unreachable[len(s.ops) - 1] == 0
    assert s.delta() == []
    forged = Diff(s.ops[-1], s.expected[-1], ["list", []], 0)
    assert not in_div026([forged])


# ------------------------------------------- the namespace axis on generated documents

NS_URIS = ["urn:1", "urn:2", "urn:3", "http://example.com/long/namespace/uri"]
NS_PREFIXES = ["a", "b", "c", "x", "p", "q"]
NS_DOCUMENTS = 200
NS_EXPRESSIONS = 40


def ns_document(rng):
    """A well-formed document whose elements declare, shadow, repeat and undeclare namespaces
    at random: default namespaces (also `xmlns=""`), prefixes rebound or bound twice to one URI,
    prefixed attributes, `xml:` attributes, and text, comments and processing instructions."""

    limit = rng.choice([3, 4, 5])

    def name_for(scope):
        usable = [p for p, u in scope.items() if p is not None and u]
        if usable and rng.random() < 0.7:
            return f"{rng.choice(usable)}:{rng.choice(['e', 'f', 'g'])}"
        return rng.choice(["e", "f", "g"])

    def element(depth, scope):
        scope = dict(scope)
        declared = {}
        for _ in range(rng.choice([0, 0, 1, 1, 2, 3, 5])):
            prefix = rng.choice([None, None, *NS_PREFIXES])
            uri = rng.choice(NS_URIS + ([""] if prefix is None else []))
            declared[prefix] = uri
        scope.update(declared)
        tag = name_for(scope)
        attrs = []
        for _ in range(rng.choice([0, 0, 1, 2])):
            usable = [p for p, u in scope.items() if p is not None and u]
            if usable and rng.random() < 0.4:
                attrs.append(f"{rng.choice(usable)}:at{len(attrs)}")
            elif rng.random() < 0.2:
                attrs.append("xml:lang")
            else:
                attrs.append(f"at{len(attrs)}")
        attrs = list(dict.fromkeys(attrs))
        text = "".join(
            f' xmlns{"" if p is None else ":" + p}="{u}"' for p, u in declared.items()
        ) + "".join(
            f' {a}="{rng.choice(["en", "EN-us", "de", ""]) if a == "xml:lang" else f"v{i}"}"'
            for i, a in enumerate(attrs)
        )
        body = []
        for _ in range(rng.choice([0, 1, 2, 3, 6]) if depth < limit else 0):
            body.append(element(depth + 1, scope))
            if rng.random() < 0.2:
                body.append(rng.choice(["t", "<!--c-->", "<?pi d?>"]))
        return f"<{tag}{text}>{''.join(body)}</{tag}>"

    return element(0, {}).encode()


def ns_expression(rng):
    contexts = [
        "",
        ".//",
        "//",
        "/*/",
        "//*/",
        "ancestor::*/",
        "ancestor-or-self::*/",
        "descendant::*/",
        "following::*/",
        "preceding::*/",
        "following-sibling::*/",
        "preceding-sibling::*/",
        "child::*/",
        "parent::*/",
        "self::*/",
        "descendant-or-self::node()/",
    ]
    tests = [
        "*",
        "*",
        "node()",
        "xml",
        "a",
        "b",
        "c",
        "x",
        "p",
        "q",
        "text()",
        "comment()",
    ]
    tests += [
        "processing-instruction()",
        "nope",
        "a:*",
        "xml:*",
        "xml:xml",
        "a:a",
        "p:q",
    ]
    predicates = [
        "",
        "",
        "",
        "[1]",
        "[2]",
        "[last()]",
        "[position()>1]",
        "[position()=last()]",
        "[name()='a']",
        "[name()='']",
        "[local-name()='xml']",
        "[.='urn:1']",
        "[string-length()>5]",
        "[namespace-uri()='']",
        "[not(self::node()=//namespace::*)]",
        "[1][1]",
        "[count(../namespace::*)>2]",
        "[lang('en')]",
        "[lang('')]",
        "[not(lang('de'))]",
    ]
    after = [
        "",
        "",
        "",
        "/..",
        "/parent::*",
        "/ancestor::*",
        "/following-sibling::node()",
        "/preceding-sibling::node()",
        "/following::*",
        "/preceding::*",
        "/self::node()",
        "/@*",
        "/*",
        "/namespace::*",
        "/descendant::node()",
        "/ancestor-or-self::node()",
    ]

    def path():
        return (
            f"{rng.choice(contexts)}namespace::{rng.choice(tests)}{rng.choice(predicates)}"
            f"{rng.choice(after)}"
        )

    def plain():
        return rng.choice(
            [
                "@*",
                "*",
                "node()",
                "//*",
                "//node()",
                ".//@*",
                "ancestor::node()",
                "descendant::*[namespace::a]",
                "//*[namespace::*[2]]",
                "//*[count(namespace::*)>3]",
                "//*[namespace::*[.='urn:1']]",
                "//*[namespace::x][1]",
            ]
        )

    r = rng.random()
    if r < 0.3:
        return path()
    if r < 0.4:
        return f"({path()}) | ({plain()})"
    if r < 0.5:
        return f"({path()}) | ({path()})"
    if r < 0.55:
        return f"({plain()}) | ({path()}) | ({plain()})"
    if r < 0.6:
        return f"({path()})[{rng.randint(1, 6)}]"
    wrap = rng.choice(
        [
            "count({})",
            "string({})",
            "name({})",
            "local-name({})",
            "namespace-uri({})",
            "boolean({})",
            "not({})",
            "number({})",
            "sum({})",
            "string-length({})",
            "{} = 'urn:1'",
            "{} != 'urn:2'",
            "{} = {}",
            "{} = //@*",
            "{} < 2",
            "concat('<', {}, '>')",
            "normalize-space({})",
            "count({}) = count({})",
            "lang('en')",
            "id('x')",
        ]
    )
    return wrap.format(*(rng.choice([path, plain])() for _ in range(wrap.count("{}"))))


def ns_cases():
    rng = random.Random(f"{SEED}-ns-axis")
    for number in range(NS_DOCUMENTS):
        data = ns_document(rng)
        try:
            root = etree.fromstring(data, PARSER)
        except etree.XMLSyntaxError:
            continue
        count = len(list(root.iter()))
        yield (
            number,
            data,
            [(rng.randrange(count), ns_expression(rng)) for _ in range(NS_EXPRESSIONS)],
        )


@pytest.mark.parametrize("number, data, exprs", list(ns_cases()))
def test_namespace_axis_on_generated_documents_matches_lxml(number, data, exprs):
    """The namespace axis, in steps, predicates, unions, conversions and from
    contexts of every kind, on documents that declare, shadow and undeclare namespaces at
    random, answers item by item as lxml does."""
    session = Session(data)
    for handle, expr in exprs:
        session.xpath(handle, expr, NS_PAIRS)
    session.check()


def test_the_generated_namespace_documents_vary():
    cases = list(ns_cases())
    assert len(cases) >= NS_DOCUMENTS * 0.9
    assert sum(len(e) for _, _, e in cases) >= NS_DOCUMENTS * NS_EXPRESSIONS * 0.9
    sizes = {len(etree.fromstring(d, PARSER).nsmap) for _, d, _ in cases}
    assert len(sizes) >= 3
