"""Round 1 of the live element iterators (DIV-072): what review found in `iter`, `itertext` and
`iterfind`, each case run on lxml (through python-pptx's `parse_xml`) and on rusty_pptx."""

# ruff: noqa: BLE001
from __future__ import annotations

import subprocess
import sys

import pytest
from lxml import etree
from pptx.oxml import etree as pptx_etree
from pptx.oxml import parse_xml as upstream_parse
from rusty_pptx.oxml import parse_xml as native_parse

MIXED = "<r id='r'><!--c--><?p x?><a id='a'/><b id='b'/>t<c id='c'/></r>"


def _tag(item):
    return item.tag if isinstance(item.tag, str) else item.tag.__name__


def _walk(parse, method, make):
    root = parse(MIXED)
    try:
        out = getattr(root, method)(*make())
        return [
            x if isinstance(x, str) else (_tag(x), x.get("id") or x.text) for x in out
        ]
    except Exception as exc:
        return ("raised", type(exc).__name__, str(exc))


def _nested(depth):
    leaf = "a"
    for _ in range(depth):
        leaf = [leaf]
    return leaf


FILTERS = {
    "lxml-comment": lambda: (etree.Comment,),
    "lxml-pi": lambda: (etree.ProcessingInstruction,),
    "lxml-entity": lambda: (etree.Entity,),
    "lxml-element": lambda: (etree.Element,),
    "pptx-oxml-comment": lambda: (pptx_etree.Comment,),
    "pptx-oxml-pi-and-tag": lambda: (pptx_etree.ProcessingInstruction, "a"),
    "lxml-list": lambda: ([etree.Comment, "b"],),
    "lxml-nested": lambda: (("a", [etree.ProcessingInstruction, [etree.Element]]),),
    "qname": lambda: (etree.QName("a"),),
    "qname-with-namespace": lambda: (etree.QName("{u}a"),),
    "qname-in-list": lambda: ([etree.QName("b"), "c"],),
    "bytes": lambda: (b"a",),
    "bytes-star": lambda: (b"*",),
    "bytes-and-str": lambda: (b"a", "c"),
    "bytes-not-ascii": lambda: (b"\xc3\xa9",),
    "empty-name": lambda: ("",),
    "none": lambda: (None,),
    "none-then-tag": lambda: (None, "c"),
    "tag-then-none": lambda: ("a", None),
    "none-twice": lambda: (None, None),
    "none-in-list": lambda: (["a", None],),
    "only-none-in-list": lambda: ([None],),
    "empty-list": lambda: ([],),
    "empty-tuple-of-tags": lambda: ((),),
    "tag-then-empty-list": lambda: ("a", []),
    "set": lambda: ({"a"},),
    "generator": lambda: ((x for x in ["a", "b"]),),
    "dict": lambda: ({"a": 1},),
    "int": lambda: (5,),
    "tag-then-int": lambda: ("a", 5),
}


@pytest.mark.parametrize("name", FILTERS)
@pytest.mark.parametrize("method", ["iter", "itertext"])
def test_filters_are_the_ones_lxml_accepts(name, method):
    want = _walk(upstream_parse, method, FILTERS[name])
    got = _walk(native_parse, method, FILTERS[name])
    assert got == want


def test_pptx_oxml_exposes_lxml_factories():
    assert pptx_etree.Comment is etree.Comment


@pytest.mark.parametrize("depth", [10, 1000, 2000])
@pytest.mark.parametrize("method", ["iter", "itertext"])
def test_nested_filters_are_flattened_like_lxml(depth, method):
    want = _walk(upstream_parse, method, lambda: (_nested(depth),))
    got = _walk(native_parse, method, lambda: (_nested(depth),))
    assert got == want


DEEP_FILTER = """
import sys, threading
from rusty_pptx.oxml import parse_xml
threading.stack_size(512 * 1024)
root = parse_xml("<r><a/></r>")
leaf = "a"
for _ in range(300_000):
    leaf = [leaf]
loop = []
loop.append(loop)
seen = []
def run():
    for method in ("iter", "itertext"):
        for filt in (leaf, loop):
            try:
                list(getattr(root, method)(filt))
                seen.append("accepted")
            except RecursionError:
                seen.append("RecursionError")
t = threading.Thread(target=run)
t.start()
t.join()
print(seen)
"""


def test_a_filter_nested_without_bound_is_refused_not_a_crash():
    done = subprocess.run(
        [sys.executable, "-I", "-c", DEEP_FILTER],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert (done.returncode, done.stdout.strip()) == (0, str(["RecursionError"] * 4)), (
        done.stderr
    )


LONG_PATH = """
import sys, threading
from {module} import parse_xml
if {small}:
    threading.stack_size(256 * 1024)
out = {{}}
def run():
    root = parse_xml("<r/>")
    dots = list(root.iterfind("/".join(["."] * 100_000)))
    out["dots"] = [e.tag for e in dots]
    kids = list(root.iterfind("/".join(["a"] * 20_001)))
    out["kids"] = [e.tag for e in kids]
    deep = parse_xml("<r><a><a><a/></a></a></r>")
    out["some"] = [e.tag for e in deep.iterfind("/".join(["a"] * 3))]
t = threading.Thread(target=run)
t.start()
t.join()
print(out)
"""


def _long_path(module, small):
    code = LONG_PATH.format(module=module, small=small)
    return subprocess.run(
        [sys.executable, "-I", "-c", code],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_a_path_of_a_hundred_thousand_steps_does_not_overflow_the_native_stack():
    want = _long_path("pptx.oxml", small=False)
    got = _long_path("rusty_pptx.oxml", small=True)
    assert want.returncode == 0, want.stderr
    assert (got.returncode, got.stdout) == (0, want.stdout), got.stderr


def _across_documents(parse, with_tail, mover, at):
    root = parse("<r><a><p>P</p><b>B</b><c>C</c></a><d>D</d></r>")
    other = parse("<o/>")
    nodes = {
        "p": root[0][0],
        "b": root[0][1],
        "c": root[0][2],
        "a": root[0],
        "d": root[1],
    }
    seen = []
    for text in root.itertext(with_tail=with_tail):
        seen.append(text)
        if text == at:
            other.append(nodes[mover])
    return seen, [e.tag for e in root.iter()], [e.tag for e in other.iter()]


@pytest.mark.parametrize("with_tail", [False, True])
@pytest.mark.parametrize(
    "mover,at", [("b", "B"), ("p", "P"), ("c", "C"), ("a", "P"), ("a", "B")]
)
def test_moving_the_current_node_to_another_document_keeps_the_ascent(
    with_tail, mover, at
):
    want = _across_documents(upstream_parse, with_tail, mover, at)
    got = _across_documents(native_parse, with_tail, mover, at)
    assert got == want


def test_moving_a_leaf_to_another_document_does_not_repeat_text():
    got, _, _ = _across_documents(native_parse, False, "b", "B")
    assert got == ["P", "B", "D"]


RUN_TEXT = (
    "<a:txBody xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main'>"
    "<a:p><a:r><a:t>one</a:t></a:r></a:p><a:p><a:r><a:t>two</a:t></a:r></a:p>"
    "<a:p><a:r><a:t>three</a:t></a:r></a:p></a:txBody>"
)


def _reenter(parse, patch):
    root = parse(RUN_TEXT)
    it = root.itertext()
    seen, inner = [], []
    hand = patch(lambda self: inner.append(_step(it)))
    try:
        seen.extend(it)
    finally:
        hand()
    return seen, inner


def _step(it):
    try:
        return next(it)
    except BaseException as exc:
        return type(exc).__name__


def _patch_upstream(callback):
    from pptx.oxml.text import CT_TextParagraph

    original = CT_TextParagraph.__dict__["text"]
    calls = []

    def text(self):
        if not calls:
            calls.append(1)
            callback(self)
        return original.fget(self)

    CT_TextParagraph.text = property(text)
    return lambda: setattr(CT_TextParagraph, "text", original)


def _patch_native(callback):
    from rusty_pptx.oxml.text import CT_TextParagraph

    original = CT_TextParagraph.__dict__["text"]
    calls = []

    def text(self):
        if not calls:
            calls.append(1)
            callback(self)
        return original.__get__(self)

    CT_TextParagraph.text = property(text)
    return lambda: setattr(CT_TextParagraph, "text", original)


def test_a_text_callback_that_steps_the_iterator_behaves_as_in_lxml():
    want = _reenter(upstream_parse, _patch_upstream)
    got = _reenter(native_parse, _patch_native)
    assert got == want
    assert "ValueError" not in got[1]


NAMESPACED = (
    "<r xmlns:x='u' xmlns:y='v'><x:a/><y:a/><a/><x:b>t</x:b>tail<x:a><y:a/></x:a></r>"
)


@pytest.mark.parametrize(
    "tag", ["{u}a", "{v}a", "{*}a", "{u}*", "{}a", "{}*", "{*}*", "*", "a"]
)
@pytest.mark.parametrize("tag_error", ["{u}", "{u", "{", "{}", "a\x00"])
@pytest.mark.parametrize("method", ["iter", "itertext"])
def test_namespaced_filters_and_their_errors_match_lxml(method, tag, tag_error):
    def go(parse, name):
        try:
            found = getattr(parse(NAMESPACED), method)(name)
            return [x if isinstance(x, str) else x.tag for x in found]
        except Exception as exc:
            return ("raised", type(exc).__name__, str(exc))

    assert go(native_parse, tag) == go(upstream_parse, tag)
    assert go(native_parse, tag_error) == go(upstream_parse, tag_error)


BYTES_NS = b"<r>R<x:a xmlns:x='u'>A</x:a>a<a>B</a>b<x:b xmlns:x='u'/><b/></r>"


@pytest.mark.parametrize(
    "tag", [b"*", b"{}*", b"{*}*", b"{u}*", b"{*}a", b"{}a", b"{u}a", b"a", "*"]
)
@pytest.mark.parametrize("method", ["iter", "itertext"])
def test_bytes_filters_keep_lxmls_wildcard_rules(method, tag):
    def go(parse):
        found = getattr(parse(BYTES_NS), method)(tag)
        return [x if isinstance(x, str) else x.tag for x in found]

    assert go(native_parse) == go(upstream_parse)


@pytest.mark.parametrize(
    "tags",
    [
        ("", None),
        ("{", ""),
        ("{", None),
        (None, ""),
        ("a", ""),
        ("{", "{u"),
        (5, ""),
        ("", 5),
        ("", ["{"]),
        (["{"], ""),
        (b"{", b""),
        ("a", None),
    ],
)
@pytest.mark.parametrize("method", ["iter", "itertext"])
def test_the_first_invalid_argument_is_the_one_lxml_reports(method, tags):
    def go(parse):
        try:
            return list(getattr(parse(NAMESPACED), method)(*tags))
        except Exception as exc:
            return ("raised", type(exc).__name__, str(exc))

    assert go(native_parse) == go(upstream_parse)
