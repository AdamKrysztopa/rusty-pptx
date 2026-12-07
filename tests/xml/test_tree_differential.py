"""Random edit scripts run through lxml and through the native tree must leave identical state.

Each script is generated while it runs on lxml, so the generator can see the lxml tree. `Run.valid`
skips only: edits that are undefined behaviour in lxml (an entity reference moved to another lxml
document, `find` on an entity, a node assigned over itself or an ancestor into `[i]` or a slice
middle, `[::0] =` on a childless element) and the native divergences DIV-011 to DIV-014
and DIV-287 (pinned by focused tests below). Observations: every op's
outcome, each document serialized, and for every held handle its `tostring`, parent/previous/next
handle, index path and `nsmap`.

The default run covers `SEEDS[:FAST_SEEDS]` with `FAST_SCRIPTS` scripts each; set
`RUSTY_PPTX_NIGHTLY=1` for every seed at `SCRIPTS` scripts.
"""

import copy
import json
import os
import random
import subprocess
import sys

import pytest
from lxml import etree
from rusty_pptx import _native

pytestmark = pytest.mark.hooks

SEEDS = [20261119, *range(1, 16)]
SEED = SEEDS[0]
SCRIPTS = 2000
FAST_SEEDS = 10
FAST_SCRIPTS = 400
NIGHTLY = os.environ.get("RUSTY_PPTX_NIGHTLY") == "1"
CLEAN_RERUN = "RUSTY_PPTX_CLEAN_RERUN"
OPS_PER_SCRIPT = 40

PARSER = etree.XMLParser(remove_blank_text=True, resolve_entities=False)
# module-level, so collection in the release lane (no hooks) must not call the hook
PFXMAP = (
    {uri: pfx for pfx, uri in _native._xml_nsmap().items()}
    if hasattr(_native, "_xml_nsmap")
    else {}
)
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML_NS = "http://www.w3.org/XML/1998/namespace"

DOCS = [
    (
        f'<p:sld xmlns:a="{A}" xmlns:r="{R}" xmlns:p="{P}"><p:cSld><p:spTree>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="T"/></p:nvSpPr><p:txBody><a:bodyPr/>'
        "<a:p><a:r><a:t> </a:t></a:r></a:p></p:txBody></p:sp>"
        '<p:pic><p:blipFill><a:blip r:embed="rId2"/></p:blipFill></p:pic>'
        "</p:spTree></p:cSld></p:sld>"
    ),
    (
        '<r xmlns="u" xmlns:a="u2" xmlns:b="v"><a:x b:k="1">t<y/><!--c--><?p d?></a:x>tail'
        '<b:z xmlns:b="v"><w xmlns="">w1</w>w2</b:z><q xml:space="preserve"> </q></r>'
    ),
    (
        '<!DOCTYPE r [<!ENTITY e "v"><!ENTITY f "<g/>">]><r xmlns:x="X" xmlns:y="X">'
        '<x:a y:k="&e;">&e;<x:b/>&f;</x:a><y:c><x:d xmlns:x="Z"/></y:c></r>'
    ),
    (
        '<?pi first?><!--prolog--><root xmlns:s="S"><s:one/>1<two s:at="v">2</two>3'
        "<three><four/><five/></three></root><!--epilog-->"
    ),
]
FRAGMENTS = [
    '<n:o xmlns:n="u"><n:p/></n:o>',
    f'<a:r xmlns:a="{A}"><a:t>x</a:t></a:r>',
    '<other xmlns="v"><kid/></other>',
    '<b:m xmlns:b="u"/>',
]
TAGS = [
    "e",
    "{u}e",
    "{v}f",
    "{X}g",
    f"{{{A}}}p",
    f"{{{P}}}sp",
    "{http://www.w3.org/1999/xhtml}div",
]
BAD_TAGS = [
    "",
    "{u}",
    "{}",
    "{",
    "{u",
    "a:b",
    "q r",
    "1a",
    "-a",
    "{u}a:b",
    "{}z",
    "{u}ü",
    "x\x00",
]
NSMAPS = [None, None, None, {"b": "v"}, {None: "u"}, {"z": "u", None: "v"}]
ATTRS = ["k", "{u}k", "{v}m", "{X}n", f"{{{R}}}embed", f"{{{XML_NS}}}space"]
VALUES = [None, "", " ", "a&b<c>", '"q"', "\n\t", "ünï", "x\x01", "--", "v"]
INDICES = [-100, -6, -3, -2, -1, 0, 1, 2, 3, 6, 100]
SLICE_PARTS = [None, None, -3, -1, 0, 1, 2, 5]
STEPS = [None, None, 1, 2, -1, -2, 3, 0]
HANDLE_ARGS = {
    "append": (1, 2),
    "addnext": (1, 2),
    "addprevious": (1, 2),
    "remove": (1, 2),
    "insert": (1, 3),
    "replace": (1, 2, 3),
    "setitem": (1, 3),
    "insert_in_sequence": (1, 2),
    **dict.fromkeys(
        [
            "delitem",
            "delslice",
            "setslice",
            "clear",
            "set",
            "unset",
            "text",
            "tail",
            "rename",
        ]
        + ["deepcopy", "drop", "get_or_add"],
        (1,),
    ),
}


def outcome(fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001 - every exception type is part of the comparison
        return f"{type(e).__name__}: {e}"
    return "ok"


def lxml_create(tag, nsmap):
    if nsmap is not None:
        return etree.Element(tag, nsmap=nsmap)
    if tag.startswith("{"):
        uri = tag[1 : tag.index("}")]
        if uri in PFXMAP:
            return etree.Element(tag, nsmap={PFXMAP[uri]: uri})
    return etree.Element(tag)


def insert_in_sequence(parent, elm, tags):
    for t in tags:
        succ = parent.find(t)
        if succ is not None:
            succ.addprevious(elm)
            return
    parent.append(elm)


def inherits_namespace(node):
    """Whether an element or attribute name uses a declaration outside this subtree."""
    if not isinstance(node.tag, str):
        return False
    scopes = [{"xml": XML_NS}]
    declarations = {}
    for event, value in etree.iterwalk(node, events=("start-ns", "start", "end")):
        if event == "start-ns":
            prefix, uri = value
            declarations[prefix or None] = uri
        elif event == "end":
            scopes.pop()
        else:
            scope = scopes[-1] | declarations
            scopes.append(scope)
            declarations.clear()
            uri = etree.QName(value).namespace
            if uri is not None and scope.get(value.prefix) != uri:
                return True
            for position, name in enumerate(value.attrib, 1):
                uri = etree.QName(name).namespace
                if uri is not None:
                    prefix = value.xpath("name(@*[$n])", n=position).partition(":")[0]
                    if scope.get(prefix) != uri:
                        return True
    return False


class Run:
    """One script: lxml state, the arena each handle lives in on the native side, and the
    lxml document each handle belongs to."""

    def __init__(self, rng, xml):
        self.rng = rng
        self.roots = [etree.fromstring(xml, PARSER)]
        self.handles = list(self.roots[0].iter())
        self.arena = [0] * len(self.handles)
        self.ldoc = [0] * len(self.handles)
        self.ldocs = 1
        self.ops = []
        self.log = []

    def live(self):
        return [i for i, h in enumerate(self.handles) if h is not None]

    def pick(self):
        return self.rng.choice(self.live())

    def contains(self, a, b):
        """`b` is `a` or inside it."""
        n = b
        while n is not None:
            if n is a:
                return True
            n = n.getparent()
        return False

    def settle(self, moved, target):
        for i in self.live():
            if self.contains(self.handles[moved], self.handles[i]):
                self.arena[i] = self.arena[target]
                self.ldoc[i] = self.ldoc[target]

    def entity_hazard(self, moved, target):
        """lxml leaves a moved entity reference (a node, or inside an attribute value) pointing
        into its old document's DTD, a use-after-free once that document goes; such moves are
        not generated."""
        if self.ldoc[moved] == self.ldoc[target]:
            return False
        xml = etree.tostring(self.handles[moved], with_tail=False)
        return b"&e;" in xml or b"&f;" in xml

    def holds_root(self, h):
        node = self.handles[h]
        return any(self.contains(node, r) for r in self.roots)

    def movable(self, child, target):
        if self.arena[child] != self.arena[target] and self.holds_root(child):
            return False
        return not self.entity_hazard(child, target)

    def add(self, el, arena):
        self.handles.append(el)
        self.arena.append(arena)
        self.ldoc.append(self.ldocs)
        self.ldocs += 1

    def step(self):
        op = self.choose()
        if op is not None:
            self.apply(op)

    def choose(self):
        """A random op, or None when it is one the differential does not cover."""
        rng = self.rng
        kind = rng.choice(
            ["append"] * 4
            + ["insert"] * 3
            + ["addnext"] * 2
            + ["addprevious"] * 2
            + ["remove"] * 2
            + ["replace", "setitem", "delitem", "delslice", "setslice", "clear"]
            + ["set"] * 2
            + [
                "unset",
                "text",
                "tail",
                "deepcopy",
                "create",
                "comment",
                "rename",
                "rename",
            ]
            + ["parse", "drop", "reclaim", "insert_in_sequence", "get_or_add"]
        )
        pick = self.pick
        if kind in ("append", "addnext", "addprevious", "remove"):
            op = [kind, pick(), pick()]
        elif kind == "insert":
            op = [kind, pick(), rng.choice(INDICES), pick()]
        elif kind == "replace":
            op = [kind, pick(), pick(), pick()]
        elif kind == "setitem":
            op = [kind, pick(), rng.choice(INDICES), pick()]
        elif kind == "delitem":
            op = [kind, pick(), rng.choice(INDICES)]
        elif kind in ("delslice", "setslice"):
            sl = [rng.choice(SLICE_PARTS), rng.choice(SLICE_PARTS), rng.choice(STEPS)]
            op = [kind, pick(), *sl]
            if kind == "setslice":
                op.append([pick() for _ in range(rng.choice([0, 1, 2, 3]))])
        elif kind == "clear":
            op = [kind, pick(), rng.random() < 0.5]
        elif kind == "set":
            op = [kind, pick(), rng.choice(ATTRS), rng.choice(VALUES[1:])]
        elif kind == "unset":
            op = [kind, pick(), rng.choice(ATTRS)]
        elif kind in ("text", "tail"):
            op = [kind, pick(), rng.choice(VALUES)]
        elif kind == "deepcopy":
            op = [kind, pick()]
        elif kind == "rename":
            op = [kind, pick(), rng.choice(TAGS + BAD_TAGS)]
        elif kind == "create":
            nsmap = rng.choice(NSMAPS)
            op = [
                kind,
                rng.randrange(len(self.roots)),
                rng.choice(TAGS),
                None if nsmap is None else [list(kv) for kv in nsmap.items()],
            ]
        elif kind == "comment":
            op = [kind, rng.randrange(len(self.roots)), rng.choice(VALUES)]
        elif kind == "parse":
            op = [kind, rng.choice(FRAGMENTS)]
        elif kind == "drop":
            op = [kind, pick()]
        elif kind == "reclaim":
            op = [kind]
        elif kind == "insert_in_sequence":
            op = [kind, pick(), pick(), rng.sample(TAGS, 2)]
        else:
            op = [kind, pick(), rng.choice(TAGS), rng.sample(TAGS, 2)]
        return op if self.valid(op) else None

    def valid(self, op):
        """Keep away from lxml's undefined behaviour and declared divergences."""
        h = self.handles
        kind, args = op[0], op[1:]
        positions = HANDLE_ARGS.get(kind, ())
        used = [op[i] for i in positions] + (op[5] if kind == "setslice" else [])
        if any(u >= len(h) or h[u] is None for u in used):
            return False
        if kind in ("append", "addnext", "addprevious", "insert"):
            t, c = (args[0], args[2]) if kind == "insert" else args
            return self.movable(c, t)
        if kind == "replace":
            p, _, n = args
            return self.movable(n, p)
        if kind == "setitem":
            p, i, c = args
            if self.contains(h[c], h[p]) or not self.movable(c, p):
                return False
            try:
                return h[p][i] is not h[c]
            except (IndexError, TypeError):
                return True
        if kind == "setslice":
            p, els = args[0], args[4]
            if args[3] == 0 and isinstance(h[p].tag, str) and len(h[p]) == 0:
                return False
            return not any(
                self.contains(h[e], h[p])
                or not self.movable(e, p)
                or (self.arena[e] != self.arena[p] and inherits_namespace(h[e]))
                for e in els
            )
        if kind == "unset":
            return isinstance(h[args[0]].tag, str)
        if kind in ("create", "comment"):
            return args[0] < len(self.roots)
        if kind == "parse":
            return len(self.roots) < 3
        if kind == "drop":
            return len(self.live()) >= 4
        if kind == "insert_in_sequence":
            p, c = args[0], args[1]
            if isinstance(h[p], etree._Entity):
                return False
            return self.movable(c, p)
        if kind == "get_or_add":
            # lxml's find() on an entity reference walks the entity declaration's children
            return not isinstance(h[args[0]], etree._Entity)
        return True

    def apply(self, op):
        """Run `op` on lxml, record its outcome, and track which native arena moved nodes join."""
        h = self.handles
        kind, args = op[0], op[1:]
        moved = []
        if kind in ("append", "addnext", "addprevious"):
            t, c = args
            fn = lambda: getattr(h[t], kind)(h[c])
            moved = [(c, t)]
        elif kind == "insert":
            t, i, c = args
            fn = lambda: h[t].insert(i, h[c])
            moved = [(c, t)]
        elif kind == "remove":
            fn = lambda: h[args[0]].remove(h[args[1]])
        elif kind == "replace":
            p, o, n = args
            fn = lambda: h[p].replace(h[o], h[n])
            moved = [(n, p)]
        elif kind == "setitem":
            p, i, c = args

            def fn():
                h[p][i] = h[c]

            moved = [(c, p)]
        elif kind == "delitem":
            p, i = args

            def fn():
                del h[p][i]

        elif kind == "delslice":
            p, s = args[0], slice(*args[1:4])

            def fn():
                del h[p][s]

        elif kind == "setslice":
            p, s, els = args[0], slice(*args[1:4]), args[4]

            def fn():
                h[p][s] = [h[e] for e in els]

            moved = [(e, p) for e in els]
        elif kind == "clear":
            fn = lambda: h[args[0]].clear(keep_tail=args[1])
        elif kind == "set":
            fn = lambda: h[args[0]].set(args[1], args[2])
        elif kind == "unset":
            fn = lambda: h[args[0]].attrib.pop(args[1], None)
        elif kind in ("text", "tail", "rename"):
            fn = lambda: setattr(
                h[args[0]], "tag" if kind == "rename" else kind, args[1]
            )
        elif kind == "deepcopy":
            fn = lambda: self.add(copy.deepcopy(h[args[0]]), self.arena[args[0]])
        elif kind == "create":
            nsmap = None if args[2] is None else dict(map(tuple, args[2]))
            fn = lambda: self.add(lxml_create(args[1], nsmap), args[0])
        elif kind == "comment":
            fn = lambda: self.add(etree.Comment(args[1]), args[0])
        elif kind == "parse":

            def fn():
                self.roots.append(etree.fromstring(args[0], PARSER))
                self.add(self.roots[-1], len(self.roots) - 1)

        elif kind == "drop":

            def fn():
                h[args[0]] = None

        elif kind == "reclaim":
            fn = lambda: None
        elif kind == "insert_in_sequence":
            p, c, tags = args
            fn = lambda: insert_in_sequence(h[p], h[c], tags)
            moved = [(c, p)]
        else:
            p, tag, tags = args

            def fn():
                if h[p].find(tag) is None:
                    new = lxml_create(tag, None)
                    self.add(new, self.arena[p])
                    insert_in_sequence(h[p], new, tags)
                    self.settle(len(h) - 1, p)

        self.ops.append(op)
        self.log.append(outcome(fn))
        if self.log[-1] == "ok":
            for c, t in moved:
                self.settle(c, t)

    def observe(self):
        index = {id(h): i for i, h in enumerate(self.handles) if h is not None}

        def marker(el):
            if el is None:
                return None
            return str(index.get(id(el), "x"))

        handles = []
        for i, el in enumerate(self.handles):
            if el is None:
                continue
            path = []
            cur = el
            while cur.getparent() is not None:
                path.append(str(cur.getparent().index(cur)))
                cur = cur.getparent()
            nsmap = None
            if isinstance(el.tag, str):
                nsmap = " ".join(f"{p or ''}={u}" for p, u in el.nsmap.items())
            handles.append(
                [
                    str(i),
                    etree.tostring(el, encoding="unicode"),
                    marker(el.getparent()),
                    marker(el.getprevious()),
                    marker(el.getnext()),
                    "/".join(reversed(path)),
                    nsmap,
                    (
                        "{{{}}}{}".format(
                            str(el.xpath("namespace-uri()")),
                            str(el.xpath("local-name()")),
                        )
                        if isinstance(el.tag, str)
                        else None
                    ),
                ]
            )
        docs = [
            etree.tostring(r, encoding="UTF-8", standalone=True).decode("utf-8")
            for r in self.roots
        ]
        return [self.log, docs, handles]


def scripts(seed=None, count=None):
    rng = random.Random(SEED if seed is None else seed)
    for n in range(SCRIPTS if count is None else count):
        xml = DOCS[n % len(DOCS)]
        run = Run(rng, xml)
        for _ in range(OPS_PER_SCRIPT):
            run.step()
        yield n, xml, run


def first_difference(expected, got):
    if not len(expected) == len(got) == 3:
        return f"lxml answered {len(expected)} sections, native {len(got)}"
    for key, e, g in zip(("log", "docs", "handles"), expected, got):
        for i, (a, b) in enumerate(zip(e, g)):
            if a != b:
                return f"{key}[{i}]: lxml {a!r} != native {b!r}"
        if len(e) != len(g):
            return f"{key}: lxml has {len(e)} entries, native {len(g)}"
    return None


def lxml_prefixes_are_pristine():
    """False once something (openpyxl, on import) registered prefixes with lxml for good."""
    return etree.tostring(etree.Element(f"{{{A}}}p")).startswith(b"<ns0:")


@pytest.mark.parametrize("seed", SEEDS if NIGHTLY else SEEDS[:FAST_SEEDS])
def test_random_edit_scripts_match_lxml(seed, request):
    if not lxml_prefixes_are_pristine():
        # python-pptx never registers prefixes, so the reference is lxml as it starts
        assert CLEAN_RERUN not in os.environ, (
            "lxml prefixes registered in a clean interpreter"
        )
        node = f"{__file__}::{request.node.name}"
        argv = [
            sys.executable,
            "-m",
            "pytest",
            "--lane",
            "hooks",
            "-q",
            "-p",
            "no:cacheprovider",
            node,
        ]
        env = {**os.environ, CLEAN_RERUN: "1"}
        run = subprocess.run(argv, check=False, capture_output=True, text=True, env=env)
        assert run.returncode == 0, run.stdout[-4000:]
        return
    failures = []
    for n, xml, run in scripts(seed, SCRIPTS if NIGHTLY else FAST_SCRIPTS):
        expected = run.observe()
        got = json.loads(_native._xml_edit_script(xml.encode(), json.dumps(run.ops)))
        if got != expected:
            failures.append((n, first_difference(expected, got), run.ops))
            if len(failures) >= 5:
                break
    assert not failures, "\n\n".join(
        f"script {n}: {d}\nops: {json.dumps(o)}" for n, d, o in failures
    )


@pytest.mark.parametrize(
    "xml, ops",
    [
        ("<r><a/>t<b/></r>", [["append", 0, 1]]),
        ("<r><a/></r>", [["create", 0, "z", None], ["addnext", 0, 2]]),
        ("<r><a><b/></a></r>", [["append", 2, 1]]),
        ('<r xmlns="u"><a/></r>', [["remove", 0, 1]]),
        (
            DOCS[1],
            [
                ["set", 5, "{u}k", "--"],
                ["addnext", 6, 7],
                ["append", 2, 5],
                ["delitem", 0, 0],
                ["insert", 0, 2, 4],
                ["addnext", 4, 2],
            ],
        ),
        (
            DOCS[1],
            [
                ["delitem", 7, 3],
                ["remove", 4, 5],
                ["parse", '<b:m xmlns:b="u"/>'],
                ["addnext", 4, 6],
                ["insert", 2, -100, 2],
                ["unset", 7, "k"],
                ["text", 6, "\n\t"],
                ["remove", 7, 5],
                ["addnext", 2, 3],
                ["reclaim"],
                ["parse", '<other xmlns="v"><kid/></other>'],
                ["remove", 7, 1],
                ["deepcopy", 3],
                ["comment", 0, ""],
                ["delitem", 6, 0],
                ["addnext", 9, 9],
                ["deepcopy", 0],
                ["set", 6, "{v}m", ""],
                ["addnext", 6, 3],
                ["set", 4, "{u}k", "a&b<c>"],
                ["comment", 0, "a&b<c>"],
                ["append", 3, 7],
                ["addprevious", 13, 1],
                ["delitem", 11, -2],
                ["addprevious", 9, 9],
                ["setitem", 2, 100, 11],
                ["append", 0, 13],
                ["insert", 8, -2, 12],
                ["addprevious", 7, 13],
                ["reclaim"],
                ["delslice", 13, 0, -1, 3],
                ["text", 5, None],
                ["insert", 9, 1, 12],
            ],
        ),
    ],
)
def test_probed_lxml_facts(xml, ops):
    """The probes recorded in the T10 report, replayed through the hook. The last two are the
    ns-cache keying cases from fix round 1: a miss cached under the declaration it found, and a
    stripped declaration distinct from one later built with the same prefix."""
    run = Run(random.Random(0), xml)
    for op in ops:
        run.apply(op)
    got = json.loads(_native._xml_edit_script(xml.encode(), json.dumps(run.ops)))
    assert got == run.observe()


def native(xml, ops):
    return json.loads(_native._xml_edit_script(xml.encode(), json.dumps(ops)))


@pytest.mark.parametrize(
    "edit",
    [
        ["replace", 0, 1, 4],
        ["setitem", 0, -2, 4],
        ["setslice", 0, 0, 1, None, [4]],
        ["insert_in_sequence", 0, 4, ["missing", "b"]],
    ],
    ids=lambda edit: edit[0],
)
def test_cross_arena_edits_reach_native_comparison(edit):
    xml = "<r><a/>old<b/></r>"
    run = Run(random.Random(0), xml)
    for op in (
        ["parse", "<s/>"],
        ["create", 1, "moved", None],
        ["append", 3, 4],
        ["tail", 4, "tail"],
    ):
        run.apply(op)
    assert run.valid(edit), edit
    run.apply(edit)
    assert run.log[-1] == "ok"
    assert run.arena[4] == 0
    assert native(xml, run.ops) == run.observe()


@pytest.mark.parametrize(
    ("source_xml", "target_xml", "oracle_result", "slice_result"),
    [
        (
            '<source xmlns:a="src"><a:move/></source>',
            '<target xmlns:a="dst"><old/></target>',
            ("{src}move", "ns0", "ns1"),
            ("{src}move", "a", "ns0"),
        ),
        (
            '<source xmlns="same"><move/></source>',
            '<target xmlns="same"><old/></target>',
            ("{same}move", None, "ns0"),
            ("{same}move", None, "ns1"),
        ),
    ],
    ids=["prefix-conflict", "shared-default"],
)
def test_divergence_cross_arena_slice_namespace(
    source_xml, target_xml, oracle_result, slice_result
):
    from pptx.oxml import parse_xml as oracle_parse_xml
    from rusty_pptx.oxml import parse_xml

    def observe(parse):
        source, dest = parse(source_xml), parse(target_xml)
        child = source[0]
        dest[:] = [child]
        assert dest[0] is child and len(source) == 0
        dest.set("{later}value", "1")
        generated = next(p for p, uri in dest.nsmap.items() if uri == "later")
        return child.tag, child.prefix, generated

    assert observe(oracle_parse_xml) == oracle_result
    assert observe(parse_xml) == slice_result


def test_slice_generator_excludes_inherited_namespace_cases():
    xml = '<source xmlns:x="urn:x"><plain/><inherited x:att="v"/><x:local xmlns:x="urn:x"/></source>'
    run = Run(random.Random(0), xml)
    run.apply(["parse", "<target/>"])
    for handle, eligible in [(1, True), (2, False), (3, True)]:
        for operation, args in (
            ("setslice", [None, None, None, [handle]]),
            ("setitem", [0, handle]),
        ):
            assert run.valid([operation, 4, *args]) is (
                operation == "setitem" or eligible
            )


def test_divergence_slice_assignment_of_ancestor():
    """DIV-011: lxml removes the slice, then raises; native raises first."""
    xml = "<r><a><b/><c/></a></r>"
    ops = [["setslice", 1, 1, None, None, [0]]]
    run = Run(random.Random(0), xml)
    run.apply(ops[0])
    log, docs, _ = run.observe()
    assert log == ["ValueError: cannot append parent to itself"]
    assert docs[0].endswith("<r><a><b/></a></r>")
    log, docs, _ = native(xml, ops)
    assert log == ["ValueError: cannot append parent to itself"]
    assert docs[0].endswith("<r><a><b/><c/></a></r>")


def test_divergence_item_assignment_of_ancestor_or_self():
    """DIV-012: native refuses an ancestor; self-assignment only drops the tail."""
    xml = "<r><a><b/>t</a></r>"
    log, docs, _ = native(xml, [["setitem", 1, 0, 0], ["setitem", 1, 0, 2]])
    assert log == ["ValueError: cannot append parent to itself", "ok"]
    assert docs[0].endswith("<r><a><b/></a></r>")


def test_divergence_root_moved_to_another_document():
    """DIV-013: lxml moves a parsed root into another document; native refuses."""
    xml = "<r><a/></r>"
    ops = [["parse", "<o/>"], ["append", 2, 0]]
    run = Run(random.Random(0), xml)
    for op in ops:
        run.apply(op)
    assert run.observe()[0] == ["ok", "ok"]
    log, docs, _ = native(xml, ops)
    assert log == [
        "ok",
        "ValueError: cannot move a document's root element into another document",
    ]
    assert docs[1].endswith("<o/>")


def test_divergence_entity_reference_moved_to_another_document():
    """DIV-014: lxml would leave the reference pointing into the old DTD; native refuses."""
    xml = '<!DOCTYPE r [<!ENTITY e "v">]><r><a>&e;</a><b k="&e;"/></r>'
    ops = [["parse", "<o/>"], ["append", 4, 1], ["append", 4, 3]]
    log, docs, _ = native(xml, ops)
    msg = "ValueError: cannot move entity references into another document"
    assert log == ["ok", msg, msg]
    assert docs[1].endswith("<o/>")
