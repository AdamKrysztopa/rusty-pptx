"""The element proxy against lxml itself, beyond what the oracle scenarios record: identity,
live attributes, errors, detached subtrees and the side-by-side import."""

from __future__ import annotations

import gc
import subprocess
import sys
import weakref

import pytest
from lxml import etree
from rusty_pptx.oxml import parse_xml
from rusty_pptx.oxml.ns import nsdecls, qn
from rusty_pptx.oxml.xmlchemy import OxmlElement

SLIDE = (
    f"<p:sld {nsdecls('p', 'a', 'r')}><p:cSld><p:spTree>"
    '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/></p:nvSpPr></p:sp>'
    '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body 2"/></p:nvSpPr></p:sp>'
    "</p:spTree></p:cSld></p:sld>"
)


def test_wrapper_identity_follows_the_node():
    root = parse_xml(SLIDE)
    tree = root[0][0]
    assert root.find(".//" + qn("p:spTree")) is tree
    assert tree[0].getparent() is tree
    assert [e for e in tree] == [tree[0], tree[1]]
    assert tree[0] is tree[0]


def test_unreferenced_wrappers_are_collected_without_gc():
    root = parse_xml(SLIDE)
    gc.disable()
    try:
        ref = weakref.ref(root[0][0])
        assert ref() is None
    finally:
        gc.enable()


def test_attrib_is_a_live_mapping():
    el = OxmlElement("p:cNvPr")
    attrib = el.attrib
    attrib["id"] = "7"
    assert el.get("id") == "7"
    el.set("name", "x")
    assert dict(attrib) == {"id": "7", "name": "x"} and len(attrib) == 2
    assert attrib == {"id": "7", "name": "x"}
    assert attrib.pop("id") == "7" and "id" not in attrib
    attrib.update({"a": "1"}, b="2")
    assert sorted(attrib) == ["a", "b", "name"]
    attrib.clear()
    assert not attrib and el.keys() == []
    with pytest.raises(KeyError):
        attrib["nope"]


def test_detached_element_proxy():
    """Remove a shape's element, read its name, ask for its parent: the same as lxml."""
    root = parse_xml(SLIDE)
    sp = root[0][0][0]
    cnv = sp[0][0]
    tree = sp.getparent()
    tree.remove(sp)
    assert cnv.get("name") == "Title 1"
    assert sp.getparent() is None
    assert cnv.getparent().getparent() is sp
    assert sp.xpath(".//p:cNvPr/@name") == ["Title 1"]
    assert len(tree) == 1
    ref = weakref.ref(cnv)
    del cnv
    gc.collect()
    assert ref() is None
    assert sp[0][0].get("name") == "Title 1", (
        "the detached subtree outlives its proxies"
    )

    expected = etree.fromstring(SLIDE.encode())
    e_sp = expected[0][0][0]
    e_tree = e_sp.getparent()
    e_tree.remove(e_sp)
    assert e_sp.getparent() is None


def test_appended_elements_keep_their_identity_across_documents():
    first, second = parse_xml(SLIDE), parse_xml(SLIDE)
    sp = first[0][0][0]
    cnv = sp[0][0]
    second[0][0].append(sp)
    assert sp.getparent() is second[0][0]
    assert second[0][0][-1] is sp and sp[0][0] is cnv
    assert len(first[0][0]) == 1
    clone = __import__("copy").deepcopy(sp)
    second[0][0].append(clone)
    assert second[0][0][-1] is clone and clone is not sp
    assert clone[0][0] is not cnv


def test_parsed_root_can_move_into_another_tree():
    tree = parse_xml(SLIDE)[0][0]
    loose = parse_xml(f"<p:sp {nsdecls('p')} id='9'/>")
    tree.append(loose)
    assert loose.getparent() is tree and tree[-1] is loose


@pytest.mark.parametrize("order", ["pptx rusty_pptx", "rusty_pptx pptx"])
def test_side_by_side_import_both_orders(order):
    """Both libraries import in one interpreter, either first, and neither sees the other's
    classes, registrations or parsed documents."""
    code = f"""
import {order.replace(" ", ", ")}
from pptx.oxml import parse_xml as upstream_parse
from pptx.opc.package import PartFactory as UpstreamFactory
from rusty_pptx.oxml import parse_xml as native_parse
from rusty_pptx.opc.package import PartFactory as NativeFactory
xml = {SLIDE!r}
a, b = upstream_parse(xml), native_parse(xml)
assert type(a).__module__.startswith('pptx') and type(b).__module__.startswith('rusty_pptx')
assert str(a.xml) == str(b.xml)
assert UpstreamFactory is not NativeFactory
assert UpstreamFactory.part_type_for is not NativeFactory.part_type_for
UpstreamFactory.part_type_for['x/y'] = object
assert 'x/y' not in NativeFactory.part_type_for
b[0][0].append(native_parse('<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'))
a[0][0].append(upstream_parse('<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'))
assert str(a.xml) == str(b.xml)
print('ok')
"""
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr


def test_attribute_prefixed_into_the_empty_namespace_is_listed_like_lxml():
    """T09: a DTD default `xmlns:q=''` keeps `q:b` in the tree; lxml lists it as `{}b` and
    finds it by neither `get('b')` nor `get('{}b')`."""
    from pptx.oxml import parse_xml as upstream_parse

    xml = b"<!DOCTYPE a [<!ATTLIST a xmlns:q CDATA ''>]><a q:b='1' c='2'/>"

    def observe(parse):
        el = parse(xml)
        seen = [el.keys(), el.items(), list(el.attrib), el.get("b"), el.get("{}b")]
        with pytest.raises(KeyError):
            dict(el.attrib)
        el.set("{}b", "9")
        return [*seen, el.items()]

    assert observe(parse_xml) == observe(upstream_parse)


def test_cross_document_replacement_and_membership_errors():
    from pptx.oxml import parse_xml as upstream_parse

    def observe(parse):
        out = []
        for op in ("assignment", "slice", "remove", "index", "contains", "replace"):
            a, b = parse("<r><a/><b/></r>"), parse("<c/>")
            try:
                if op == "assignment":
                    a[0] = b
                    out.append((op, [c.tag for c in a], a[0] is b, b.getparent() is a))
                elif op == "slice":
                    a[:1] = [b]
                    out.append((op, [c.tag for c in a], a[0] is b))
                elif op == "remove":
                    a.remove(b)
                elif op == "index":
                    a.index(b)
                elif op == "contains":
                    out.append((op, b in a))
                else:
                    a.replace(a[0], b)
                    out.append((op, [c.tag for c in a], a[0] is b))
            except Exception as exc:  # noqa: BLE001
                out.append((op, type(exc).__name__, str(exc)))
        return out

    assert observe(parse_xml) == observe(upstream_parse)


def test_itertext_filter_excludes_unmatched_tails():
    from pptx.oxml import parse_xml as upstream_parse

    xml = "<r>R<a>A</a>t<b>B</b>u<c>C</c>v</r>"
    for tag in ("a", "b", None):
        args = () if tag is None else (tag,)
        for with_tail in (True, False):
            assert list(parse_xml(xml).itertext(*args, with_tail=with_tail)) == list(
                upstream_parse(xml).itertext(*args, with_tail=with_tail)
            )
    nested = "<r>R<a>A<b>B</b>x</a>t<a>A2</a>u</r>"
    for args in (("a",), ("b",), ("a", "b")):
        assert list(parse_xml(nested).itertext(*args)) == list(
            upstream_parse(nested).itertext(*args)
        )
