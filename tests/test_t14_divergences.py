"""The divergence register entries DIV-070 to DIV-074: what rusty_pptx does differently for the
element and part bindings, each shown beside python-pptx."""

from __future__ import annotations

import pytest
import rusty_pptx
from pptx.opc.package import OpcPackage as UpstreamPackage
from pptx.opc.package import Part as UpstreamPart
from pptx.opc.packuri import PackURI as UpstreamURI
from pptx.oxml import parse_xml as upstream_parse
from rusty_pptx.opc.package import OpcPackage, Part, PartFactory
from rusty_pptx.opc.packuri import PackURI
from rusty_pptx.oxml import parse_xml
from rusty_pptx.oxml.ns import nsdecls

SLIDE = (
    f"<p:sld {nsdecls('p', 'a')}><p:cSld name='s'><p:spTree>"
    "<p:sp><p:nvSpPr><p:cNvPr id='2' name='a'/></p:nvSpPr></p:sp>"
    "</p:spTree></p:cSld></p:sld>"
)


def test_div_070_what_remains_of_smart_strings_and_xml_strings():
    native, upstream = parse_xml(SLIDE), upstream_parse(SLIDE)
    assert type(native.xml).__name__ == type(upstream.xml).__name__ == "XmlString"
    assert type(native._nsptag).__name__ == "NamespacePrefixedTag"
    assert native.xml == str(upstream.xml)
    assert type(native.xml)('<a y="2" x="1"/>') == '<a x="1" y="2"/>'
    tag = native._nsptag
    assert (tag.nspfx, tag.local_part, tag.nsuri) == (
        "p",
        "sld",
        "http://schemas.openxmlformats.org/presentationml/2006/main",
    )
    assert tag.clark_name == f"{{{tag.nsuri}}}sld"
    assert tag.nsmap == {"p": tag.nsuri}
    smart, theirs = native.xpath("//@id")[0], upstream.xpath("//@id")[0]
    assert type(smart).__name__ == type(theirs).__name__ == "_ElementUnicodeResult"
    assert type(smart).__module__ == type(theirs).__module__ == "lxml.etree"
    assert "_parent" not in dir(smart) and "_parent" not in dir(theirs)
    assert type(smart) is not type(theirs)
    with pytest.raises(AttributeError) as ours:
        smart._parent = None
    with pytest.raises(AttributeError) as theirs_error:
        theirs._parent = None
    assert str(ours.value) == str(theirs_error.value)
    assert "'_parent'" in str(ours.value)


def test_div_071_a_renamed_element_answers_as_the_class_of_its_new_tag():
    # Probe, python-pptx 1.0.2: after `sp.tag = qn("p:cxnSp")` the proxy is still a CT_Shape and
    # `sp.nvSpPr` is found, also after a rename to an unregistered tag and through a method
    # bound before the rename; rusty_pptx does alike.
    xml = f"<p:sp {nsdecls('p')}><p:nvSpPr/><p:txBody/><p:spPr/></p:sp>"
    for lib, parse, qn in (
        ("pptx", upstream_parse, __import__("pptx.oxml.ns", fromlist=["qn"]).qn),
        ("rusty", parse_xml, __import__("rusty_pptx.oxml.ns", fromlist=["qn"]).qn),
    ):
        upstream_like = lib == "pptx"
        el = parse(xml)
        bound = el.get_or_add_txBody
        el.tag = qn("p:cxnSp")
        assert type(el).__name__ == "CT_Shape"
        assert el.tag == qn("p:cxnSp")
        assert hasattr(el, "nvSpPr")
        assert hasattr(el, "txBody")
        try:
            bound()
            works = True
        except AttributeError:
            works = False
        assert works
        other = parse(xml)
        other.tag = "q"
        assert hasattr(other, "nvSpPr")
        assert hasattr(other, "txBody")
        plain = parse("<x/>")
        plain.tag = qn("p:sldId")
        assert not hasattr(plain, "id")
        assert type(plain).__name__ == "_Element"

        class Tag(str):
            pass

        el2 = parse(xml)
        tag = Tag("q")
        el2.tag = tag
        assert (el2.tag is tag) == upstream_like


def _edit_while_walking(package_cls, part_cls, uri_cls, walk):
    # Probe, python-pptx 1.0.2: relating b to c while the walk is at a gives a, b, c, and for
    # iter_rels the same three relationships; rusty_pptx stops at a, b.
    package = package_cls("unused")
    a, b, c = (part_cls(uri_cls(f"/{n}.bin"), "x/y", package, b"1") for n in "abc")
    package.relate_to(a, "t/a")
    a.relate_to(b, "t/b")
    seen = []
    for item in getattr(package, walk)():
        target = item if walk == "iter_parts" else item.target_part
        seen.append(str(target.partname))
        if target is a:
            b.relate_to(c, "t/c")
    return seen


@pytest.mark.parametrize("walk", ["iter_parts", "iter_rels"])
def test_package_walks_see_a_relationship_added_during_the_walk(walk):
    upstream = _edit_while_walking(UpstreamPackage, UpstreamPart, UpstreamURI, walk)
    native = _edit_while_walking(OpcPackage, Part, PackURI, walk)
    assert upstream == native == ["/a.bin", "/b.bin", "/c.bin"]


def test_div_072_a_chain_of_parts_deeper_than_the_recursion_limit():
    # Probe, python-pptx 1.0.2: walk_rels nests one generator per part of a chain, so 2000 parts
    # in a row raise RecursionError at the default limit; rusty_pptx walks with a stack of its own.
    for walk in ("iter_parts", "iter_rels"):
        outcome = {}
        for name, package_cls, part_cls, uri_cls in (
            ("upstream", UpstreamPackage, UpstreamPart, UpstreamURI),
            ("native", OpcPackage, Part, PackURI),
        ):
            package = package_cls("unused")
            prev = package
            for i in range(2000):
                part = part_cls(uri_cls(f"/p{i}.bin"), "x/y", package, b"1")
                prev.relate_to(part, "t/c")
                prev = part
            last = None
            try:
                items = list(getattr(package, walk)())
                last = items[-1] if walk == "iter_parts" else items[-1].target_part
                outcome[name] = (len(items), str(last.partname))
            except RecursionError:
                outcome[name] = "RecursionError"
        assert outcome == {"upstream": "RecursionError", "native": (2000, "/p1999.bin")}


def test_element_iterators_are_live():
    native, upstream = parse_xml(SLIDE), upstream_parse(SLIDE)
    for tree, make in ((upstream, upstream_parse), (native, parse_xml)):
        seen = []
        for el in tree.iter():
            seen.append(el.tag)
            if el.tag.endswith("}cSld"):
                el.getparent().append(make(f"<p:extra {nsdecls('p')}/>"))
        assert any(t.endswith("}extra") for t in seen)


def test_div_073_one_class_and_the_generated_allowlist():
    # Probe, python-pptx 1.0.2: an unregistered tag is an lxml.etree._Element without the helpers.
    for lib in (upstream_parse, parse_xml):
        ext = lib("<a:ext xmlns:a='u'/>")
        assert type(ext).__name__ == "_Element"
        assert type(ext).__module__ == "lxml.etree"
        assert not hasattr(ext, "insert_element_before")
        assert not hasattr(ext, "xml")
    xml = f"<p:sldId {nsdecls('p', 'r')} id='256' r:id='rId2'/>"
    id_list, theirs = parse_xml(xml), upstream_parse(xml)
    assert (id_list.rId, id_list.id) == (theirs.rId, theirs.id) == ("rId2", 256)
    assert [c.__name__ for c in type(parse_xml(SLIDE)).__mro__[:4]] == [
        c.__name__ for c in type(upstream_parse(SLIDE)).__mro__[:4]
    ]


def test_div_074_part_edges():
    import pptx
    from pptx.opc.package import Part as UpstreamPart

    deck = "tests/upstream_unit/src/test_files/test.pptx"
    sides = (
        (pptx, UpstreamPart, UpstreamURI),
        (rusty_pptx, Part, PackURI),
    )
    seen = []
    for lib, part_cls, uri in sides:
        package = lib.Presentation(deck).part.package
        assigned = bytes(bytearray(b"payload"))
        member = part_cls(uri("/a.bin"), "x/y", package, assigned)
        loaded = next(
            p for p in package.iter_parts() if str(p.partname).endswith("jpeg")
        )
        ba, mv = bytearray(b"x"), memoryview(b"y")
        kept = []
        for value in (ba, mv, "text", None):
            member.blob = value
            kept.append(member.blob is value or member.blob == b"" and value is None)
        member.blob = assigned
        bare = part_cls(uri("/b.bin"), "x/y", None, assigned)
        probe = part_cls(uri("/c.bin"), "x/y", None, b"")
        with pytest.raises((AttributeError, TypeError)) as wrong:
            part_cls.blob.fget(1)
        seen.append(
            {
                "kept": kept,
                "bare": bare.blob is assigned,
                "same": member.blob is assigned,
                "twice": loaded.blob is loaded.blob,
                "equal": member.blob == assigned,
                "vars": sorted(vars(probe)),
                "private": (probe._blob, str(probe._partname)),
                "wrong": type(wrong.value).__name__,
                "repr": repr(part_cls),
            }
        )
    theirs, ours = seen
    assert theirs["kept"] == ours["kept"] == [True, True, True, True]
    assert theirs["bare"] and ours["bare"]
    assert theirs["same"] and theirs["twice"] and ours["same"] and ours["equal"]
    assert not ours["twice"]
    assert theirs["vars"] == ["_blob", "_content_type", "_package", "_partname"]
    assert ours["vars"] == []
    assert theirs["private"] == ours["private"]
    assert (theirs["wrong"], ours["wrong"]) == ("AttributeError", "TypeError")
    assert "pptx.opc.package.Part" in theirs["repr"]
    assert "rusty_pptx.opc.package.Part" in ours["repr"]


def test_registered_part_classes_match_upstream():
    import pptx
    from pptx.opc.package import PartFactory as UpstreamFactory

    for ours, theirs in (
        (
            rusty_pptx.content_type_to_part_class_map,
            pptx.content_type_to_part_class_map,
        ),
        (PartFactory.part_type_for, UpstreamFactory.part_type_for),
    ):
        assert {ct: cls.__name__ for ct, cls in ours.items()} == {
            ct: cls.__name__ for ct, cls in theirs.items()
        }


def test_div_074_load_results_and_falsy_blobs():
    import pptx.opc.package as upstream

    deck = "tests/upstream_unit/src/test_files/test.pptx"

    calls = []

    class Duck:
        def load_rels_from_xml(self, rels, parts):
            calls.append(len(parts))

    class MakesDuck:
        @classmethod
        def load(cls, *args):
            return Duck()

    seen = []
    for module in (upstream, rusty_pptx.opc.package):
        registry = module.PartFactory.part_type_for
        registry["image/jpeg"] = MakesDuck
        calls.clear()
        try:
            module.OpcPackage.open(deck)
            seen.append(("opened", list(calls)))
        except AttributeError as error:
            seen.append(("refused", str(error)))
        finally:
            del registry["image/jpeg"]
    assert seen[0] == ("opened", [seen[0][1][0]]) and seen[0][1][0] > 1
    assert seen[1] == ("refused", "'Duck' object has no attribute 'load_rels_from_xml'")

    for module, uri in ((upstream, UpstreamURI), (rusty_pptx.opc.package, PackURI)):
        package = module.OpcPackage(deck)._load()
        part = module.Part(uri("/a.bin"), "x/y", package, [])
        assert part.blob == b""
