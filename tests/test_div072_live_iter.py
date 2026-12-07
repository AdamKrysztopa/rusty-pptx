"""`iter`, `itertext` and `iterfind` walk the live tree, as lxml's do (DIV-072, narrowed): every
case runs one edit from inside the loop on lxml (through python-pptx's `parse_xml`) and on
rusty_pptx, then compares what the loop saw and the tree it left."""

# ruff: noqa: BLE001
from __future__ import annotations

import random

import pytest
import rusty_pptx._native as native_factories
from lxml import etree
from pptx.oxml import parse_xml as upstream_parse
from rusty_pptx.oxml import parse_xml as native_parse

BASE = (
    "<r id='r'><a id='a'>ta<b id='b1'>t1<c id='c1'>x</c>y<c id='c2'/>z</b>tb<b id='b2'/>tb2</a>"
    "<d id='d'><e id='e'/></d>tail<a id='a2'/></r>"
)
MIXED = "<r id='r'><!--k1--><a id='a'/>t<?p x?><b id='b'>u<!--k2--></b>v<c id='c'/></r>"
IDS = ["r", "a", "b1", "c1", "c2", "b2", "d", "e", "a2"]
OWNER = {
    "ta": "a",
    "t1": "b1",
    "x": "c1",
    "y": "c1",
    "z": "c2",
    "tb": "b1",
    "tb2": "b2",
    "tail": "d",
}
CAP = 60


class Env:
    def __init__(self, parse, xml):
        self.parse = parse
        self.root = parse(xml)
        self.by = {e.get("id"): e for e in self.root.iter() if e.get("id")}
        self.count = 0

    def new(self, tag="c"):
        self.count += 1
        return self.parse(f"<{tag} id='n{self.count}'/>")


def dump(el):
    """The tree as text, built the same way on both sides so the serializers do not matter."""
    tag = el.tag if isinstance(el.tag, str) else el.tag.__name__
    kids = "".join(dump(c) for c in el)
    return f"<{tag} {sorted(el.attrib.items())}>{el.text}|{kids}</>{el.tail}"


def _parent(e):
    return e.getparent()


EDITS = {
    "append-child": lambda E, c: c.append(E.new()),
    "insert-child-first": lambda E, c: c.insert(0, E.new()),
    "addnext": lambda E, c: c.addnext(E.new()),
    "addprevious": lambda E, c: c.addprevious(E.new()),
    "append-to-parent": lambda E, c: _parent(c).append(E.new()),
    "append-to-root": lambda E, c: E.root.append(E.new()),
    "append-to-d": lambda E, c: E.by["d"].append(E.new()),
    "append-to-b1": lambda E, c: E.by["b1"].append(E.new()),
    "append-to-a": lambda E, c: E.by["a"].append(E.new()),
    "remove-self": lambda E, c: _parent(c).remove(c),
    "remove-next": lambda E, c: _parent(c).remove(c.getnext()),
    "remove-prev": lambda E, c: _parent(c).remove(c.getprevious()),
    "remove-parent": lambda E, c: _parent(_parent(c)).remove(_parent(c)),
    "remove-b1": lambda E, c: E.by["b1"].getparent().remove(E.by["b1"]),
    "remove-a": lambda E, c: E.by["a"].getparent().remove(E.by["a"]),
    "remove-d": lambda E, c: E.by["d"].getparent().remove(E.by["d"]),
    "remove-a2": lambda E, c: E.by["a2"].getparent().remove(E.by["a2"]),
    "move-self-to-d": lambda E, c: E.by["d"].append(c),
    "move-self-to-root-front": lambda E, c: E.root.insert(0, c),
    "move-self-to-a2": lambda E, c: E.by["a2"].append(c),
    "move-next-to-end": lambda E, c: E.root.append(c.getnext()),
    "move-next-to-front": lambda E, c: E.root.insert(0, c.getnext()),
    "replace-self": lambda E, c: _parent(c).replace(c, E.new()),
    "replace-next": lambda E, c: _parent(c).replace(c.getnext(), E.new()),
    "clear-self": lambda E, c: c.clear(),
    "clear-parent": lambda E, c: _parent(c).clear(),
    "set-text": lambda E, c: setattr(c, "text", "TXT"),
    "set-tail": lambda E, c: setattr(c, "tail", "TAIL"),
    "set-next-tail": lambda E, c: setattr(c.getnext(), "tail", "NT"),
    "remove-self-then-readd": lambda E, c: (_parent(c).remove(c), E.root.append(c)),
    "detach-and-drop": lambda E, c: _parent(c).remove(c),
}

KINDS = {
    "iter": lambda e: e.iter(),
    "iter-star": lambda e: e.iter("*"),
    "iter-c": lambda e: e.iter("c"),
    "iter-b-c": lambda e: e.iter("b", "c"),
    "itertext": lambda e: e.itertext(),
    "itertext-notail": lambda e: e.itertext(with_tail=False),
    "itertext-c": lambda e: e.itertext("c"),
    "find-desc-c": lambda e: e.iterfind(".//c"),
    "find-a": lambda e: e.iterfind("a"),
    "find-a-b": lambda e: e.iterfind("a/b"),
    "find-id-pred": lambda e: e.iterfind(".//*[@id]"),
    "find-index": lambda e: e.iterfind("a/b[1]"),
    "find-child-pred": lambda e: e.iterfind("*/b[c]"),
    "find-star": lambda e: e.iterfind("*"),
}
TEXT_KINDS = {"itertext", "itertext-notail", "itertext-c"}


def _tag(item):
    tag = item.tag
    return tag if isinstance(tag, str) else tag.__name__


def _key(kind, item):
    return item if kind in TEXT_KINDS else (_tag(item), item.get("id"))


def run(parse, xml, kind, start, trigger, edit):
    E = Env(parse, xml)
    seen, outcome, fired = [], None, False
    try:
        for item in KINDS[kind](E.by[start]):
            seen.append(_key(kind, item))
            tid = item if kind in TEXT_KINDS else item.get("id")
            if len(seen) >= CAP:
                seen.append("CAP")
                break
            if not fired and tid == trigger:
                fired = True
                owner = E.by[OWNER.get(trigger, "r") if kind in TEXT_KINDS else tid]
                try:
                    EDITS[edit](E, owner)
                except Exception as exc:
                    outcome = f"edit:{type(exc).__name__}"
                    break
    except Exception as exc:
        outcome = f"iter:{type(exc).__name__}"
    return seen, outcome, dump(E.root), fired


def _reached(parse, xml, kind, start):
    """What the unedited walk yields: the triggers an edit can fire on."""
    E = Env(parse, xml)
    return {
        _key(kind, item)[1] if kind not in TEXT_KINDS else item
        for item in KINDS[kind](E.by[start])
    }


def _cases(start="r", triggers=None, edits=None, kinds=None):
    for kind in kinds or KINDS:
        wanted = triggers or (list(OWNER) if kind in TEXT_KINDS else IDS)
        reached = _reached(upstream_parse, BASE, kind, start)
        for trigger in (t for t in wanted if t in reached):
            for edit in edits or EDITS:
                yield pytest.param(kind, trigger, edit, id=f"{kind}-{trigger}-{edit}")


@pytest.mark.parametrize("kind,trigger,edit", _cases())
def test_edit_in_loop_matches_lxml(kind, trigger, edit):
    want = run(upstream_parse, BASE, kind, "r", trigger, edit)
    got = run(native_parse, BASE, kind, "r", trigger, edit)
    assert want[3], "the edit never ran"
    assert got == want


BELOW_ROOT = [
    *_cases(
        "a",
        ["b1", "c1", "c2", "b2"],
        ["remove-self", "remove-parent", "move-self-to-d"],
        ["iter", "iter-star", "find-desc-c"],
    ),
    *_cases(
        "a",
        ["t1", "x", "y", "z", "tb", "tb2"],
        ["remove-self", "remove-parent", "move-self-to-d"],
        ["itertext"],
    ),
]


@pytest.mark.parametrize("kind,trigger,edit", BELOW_ROOT)
def test_walk_started_below_root(kind, trigger, edit):
    want = run(upstream_parse, BASE, kind, "a", trigger, edit)
    got = run(native_parse, BASE, kind, "a", trigger, edit)
    assert want[3], "the edit never ran"
    assert got == want


MIXED_OWNER = {"t": "a", "u": "b", "v": "b"}


@pytest.mark.parametrize(
    "edit", ["remove-self", "remove-next", "append-child", "set-tail"]
)
@pytest.mark.parametrize(
    "kind,trigger",
    [(k, t) for k in ("iter", "iter-star") for t in "abc"]
    + [("itertext", t) for t in MIXED_OWNER]
    + [("itertext-notail", "u")],
)
def test_comments_and_pis(kind, trigger, edit):
    def go(parse):
        E = Env(parse, MIXED)
        seen, fired = [], False
        for item in KINDS[kind](E.root):
            seen.append(item if kind in TEXT_KINDS else item.get("id") or item.text)
            hit = item == trigger if kind in TEXT_KINDS else item.get("id") == trigger
            if not fired and hit:
                fired = True
                owner = E.by[MIXED_OWNER[trigger]] if kind in TEXT_KINDS else item
                try:
                    EDITS[edit](E, owner)
                except Exception as exc:
                    seen.append(f"edit:{type(exc).__name__}")
                    break
            if len(seen) > CAP:
                break
        return seen, dump(E.root), fired

    want = go(upstream_parse)
    assert want[2], "the edit never ran"
    assert go(native_parse) == want


def test_iter_over_an_unmodified_tree_is_unchanged():
    for xml in (BASE, MIXED):
        want = [(_tag(e), e.get("id")) for e in upstream_parse(xml).iter()]
        got = [(_tag(e), e.get("id")) for e in native_parse(xml).iter()]
        assert got == want


def random_walk(parse, seed, sweep=None):
    rng = random.Random(seed)
    root = parse(BASE)
    edits = 0
    log = []
    counter = [0]

    def fresh():
        counter[0] += 1
        return parse(f"<c id='n{counter[0]}'>t</c>")

    while edits < 10_000:
        walk = rng.choice(["iter", "itertext", "iterfind"])
        it = {
            "iter": lambda: root.iter(),
            "itertext": lambda: root.itertext(),
            "iterfind": lambda: root.iterfind(".//*"),
        }[walk]()
        for steps, item in enumerate(it, 1):
            if steps > 200:
                break
            log.append(item if walk == "itertext" else item.get("id"))
            els = list(root.iter())
            op = rng.randrange(8)
            a = els[rng.randrange(len(els))]
            b = els[rng.randrange(len(els))]
            try:
                if op == 0 and a is not root:
                    a.getparent().remove(a)
                elif op == 1:
                    a.append(fresh())
                elif op == 2 and a is not root:
                    b.append(a)
                elif op == 3 and a is not root:
                    a.getparent().replace(a, fresh())
                elif op == 4:
                    a.clear()
                elif op == 5 and a is not root:
                    a.addnext(fresh())
                elif op == 6:
                    a.tail = None if a is root else "T"
                elif op == 7 and a is not root:
                    a.addprevious(b)
            except Exception as exc:
                log.append(type(exc).__name__)
            edits += 1
            del els, a, b
            if sweep is not None:
                sweep(root)
            if edits >= 10_000:
                break
        if len(list(root.iter())) < 3:
            root.append(fresh())
    return log, dump(root)


def test_random_edits_never_crash_and_match_lxml():
    assert random_walk(native_parse, 7) == random_walk(upstream_parse, 7)


FILTERS = {
    "comment": lambda L: (L.Comment,),
    "pi": lambda L: (L.ProcessingInstruction,),
    "comment-pi-a": lambda L: (L.Comment, L.ProcessingInstruction, "a"),
    "list": lambda L: ([L.Comment, "b"],),
    "nested": lambda L: (("a", [L.ProcessingInstruction]),),
    "star": lambda L: ("*",),
    "any-ns-star": lambda L: ("{*}*",),
    "none": lambda L: (None,),
    "none-then-tag": lambda L: (None, "c"),
}


@pytest.mark.parametrize("name", FILTERS)
@pytest.mark.parametrize("method", ["iter", "itertext"])
def test_iter_accepts_lxml_factories_and_sequences(name, method):
    def go(parse, lib):
        root = parse(MIXED)
        out = getattr(root, method)(*FILTERS[name](lib))
        return [
            x if isinstance(x, str) else (_tag(x), x.get("id") or x.text) for x in out
        ]

    assert go(native_parse, native_factories) == go(upstream_parse, etree)


def test_a_filter_that_is_not_a_tag_fails_like_lxml():
    def go(parse):
        try:
            parse(MIXED).iter(5)
        except Exception as exc:
            return type(exc).__name__, str(exc)

    assert go(native_parse) == go(upstream_parse)
