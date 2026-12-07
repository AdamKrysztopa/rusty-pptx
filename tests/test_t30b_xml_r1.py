"""Regressions for the independent review of the xml-core group (XA-nn findings).

Expected values are pasted from probes of python-pptx 1.0.2 / lxml 6.1.3 on CPython 3.13.18
(the probe of each case is the call written in the test).
"""

from __future__ import annotations

import sys

import pytest
from rusty_pptx.oxml import ns as oxml_ns
from rusty_pptx.oxml import parse_xml
from rusty_pptx.oxml.xmlchemy import OxmlElement

A = "http://schemas.openxmlformats.org/drawingml/2006/main"


def test_xa_02_a_registered_wrapper_is_no_larger_than_feats():
    """feat: 120 bytes for every element; this tree measured 128 before the fix."""
    root = parse_xml(f"<a:p xmlns:a='{A}'><a:r/><x/></a:p>")
    assert [sys.getsizeof(e) for e in (root, root[0], root[1])] == [120, 120, 120]


def test_xa_28_a_held_element_answers_every_tag_read_with_one_object():
    """python-pptx: `e.tag is e.tag` for a held p:sp and for an unqualified element."""
    root = parse_xml(f"<a:p xmlns:a='{A}'><a:r/><x/></a:p>")
    held = [root, root[0], root[1]]
    for element in held:
        assert element.tag is element.tag


def test_xa_18_a_failed_comment_assignment_keeps_the_old_text():
    """Probe: comment `.text = 5` and `.text = "\\ud800"` raise and leave 'old'; `None` gives ''."""
    comment = parse_xml("<r><!--old--></r>")[0]
    with pytest.raises(TypeError):
        comment.text = 5
    assert comment.text == "old"
    with pytest.raises(UnicodeEncodeError):
        comment.text = "\ud800"
    assert comment.text == "old"
    comment.text = None
    assert comment.text == ""


def test_xa_19_none_default_namespace_means_no_default_namespace():
    """Probe: `find("x", {None: None})` selects the first, unqualified child."""
    root = parse_xml("<r><x/><x xmlns='None'/></r>")
    assert root.find("x", {None: None}) is root[0]


def test_xa_20_nsmap_values_are_checked_in_order_and_through_items():
    with pytest.raises(
        TypeError, match="Argument must be bytes or unicode, got 'NoneType'"
    ):
        OxmlElement("p:sld", nsmap={"p": None})
    with pytest.raises(ValueError, match="Invalid namespace URI 'urn:a b'"):
        OxmlElement("p:sld", nsmap={"p": "urn:a b", "z": 123})

    class Items(dict):
        def items(self):
            return [("q", "urn:q")]

    made = OxmlElement("p:sld", nsmap=Items({"p": "urn:p"}))
    assert made.nsmap["q"] == "urn:q"
    assert "p" not in made.nsmap or made.nsmap["p"] != "urn:p"


def test_xa_21_the_reserved_xml_prefix_is_never_serialized():
    made = OxmlElement("a:p", nsmap={"xml": "about:blank"})
    assert "xmlns:xml" not in made.xml
    assert parse_xml(made.xml).tag == f"{{{A}}}p"


def test_xa_22_an_empty_element_answers_before_its_arguments_are_read():
    empty = parse_xml("<r/>")
    assert list(empty.iterchildren(None, None)) == []
    assert list(empty.iterchildren("")) == []
    assert empty["x":] == []
    empty["x":] = [parse_xml("<c/>")]
    assert len(empty) == 1

    class Bad:
        def __index__(self):
            raise ZeroDivisionError("idx")

    with pytest.raises(ZeroDivisionError, match="idx"):
        parse_xml("<r><a/></r>")[Bad() :]


def test_xa_23_xpath_takes_its_documented_keyword():
    paragraph = OxmlElement("a:p")
    assert paragraph.xpath(xpath_str="count(*)") == 0.0
    with pytest.raises(TypeError, match="got multiple values for argument 'xpath_str'"):
        paragraph.xpath("count(*)", xpath_str="x")


def test_xa_24_the_child_inserter_binds_before_it_converts():
    paragraph = OxmlElement("a:p")
    with pytest.raises(TypeError, match="Argument 'element' has incorrect type"):
        paragraph._insert_r(child=1)
    with pytest.raises(TypeError, match="got an unexpected keyword argument 'foo'"):
        paragraph._insert_r(1, 2, foo=3)


def test_xa_25_deleting_an_inherited_text_raises_not_implemented():
    slide = parse_xml(
        "<p:sld xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main'/>"
    )
    with pytest.raises(NotImplementedError, match="__del__"):
        del slide.text


def test_xa_26_non_string_paths_report_the_first_failing_step():
    root = parse_xml("<r><x/></r>")
    for call in (root.find, root.findall):
        with pytest.raises(TypeError, match="unhashable type: 'bytearray'"):
            call(bytearray(b"x"))
    with pytest.raises(
        TypeError, match="expected string or bytes-like object, got 'tuple'"
    ):
        root.find((1,))


def test_xa_27_namespace_helpers_read_the_live_mapping():
    oxml_ns._nsmap["vendor"] = "urn:custom"
    try:
        assert oxml_ns.nsdecls("vendor") == 'xmlns:vendor="urn:custom"'
        assert oxml_ns.namespaces("vendor") == {"vendor": "urn:custom"}
    finally:
        del oxml_ns._nsmap["vendor"]
    with pytest.raises(KeyError) as raised:
        oxml_ns.nsdecls("\ud800")
    assert raised.value.args == ("\ud800",)


def test_xa_15_a_namespace_node_and_another_node_keep_the_unions_order():
    """Probe, lxml 6.1.3 on the child c of `<r xmlns:p a><c xmlns:q b>t<d/>u</c><e/></r>`: 37 of
    225 `X | Y` pairs differed before the fix; each case below is one of them."""
    root = parse_xml(
        "<r xmlns:p='urn:p' a='1'><c xmlns:q='urn:q' b='2'>t<d/>u</c><e/></r>"
    )
    c = root[0]
    q = ("q", "urn:q")
    assert c.xpath("namespace::q | ..") == [q, root]
    assert c.xpath(".. | namespace::q") == [root, q]
    assert c.xpath("namespace::q | .") == [q, c]
    assert c.xpath("d | namespace::q") == [c[0], q]
    assert c.xpath("name(namespace::xml | ..)") == "xml"
    assert c.xpath("name(.. | namespace::xml)") == "r"


def test_xa_14_resolving_a_retained_childs_parent_does_not_walk_every_wrapper():
    """Measured per call: 0.139 / 0.762 / 4.874 / 48.478 us with 0 / 100 / 1,000 / 10,000 unrelated
    live wrappers before the fix; python-pptx 0.01 us throughout."""
    import time

    from rusty_pptx.oxml.slide import CT_Slide

    def per_call(unrelated):
        keep = [OxmlElement("a:p") for _ in range(unrelated)]
        parent = CT_Slide("before", parse_xml(b"<child/>"))
        child = parent[0]
        parent.__init__("after")
        best = float("inf")
        for _ in range(7):
            started = time.perf_counter()
            for _ in range(2000):
                child.getparent()
            best = min(best, (time.perf_counter() - started) / 2000)
        assert child.getparent() is parent
        del keep
        return best

    assert per_call(10_000) < 20 * per_call(0) + 2e-6


def test_xa_17_a_copied_smart_string_is_detached_and_its_origin_is_read_only():
    """Probe: `copy.copy`, `copy.deepcopy` and a pickle round trip of an XPath text result give the
    text with no parent and no flags; `type(value)("abc").getparent()` is None; assigning
    `is_text` raises 'attribute ... is not writable'."""
    import copy
    import pickle

    root = parse_xml(f"<a:p xmlns:a='{A}'><a:r><a:t>x</a:t></a:r></a:p>")
    value = root.xpath("//a:t/text()")[0]
    assert value.is_text and value.getparent() is not None
    for clone in (
        copy.copy(value),
        copy.deepcopy(value),
        pickle.loads(pickle.dumps(value)),
    ):
        assert (str(clone), clone.is_text, clone.is_attribute, clone.getparent()) == (
            "x",
            False,
            False,
            None,
        )
    assert type(value)("abc").getparent() is None
    with pytest.raises(AttributeError, match="attribute 'is_text'.*is not writable"):
        value.is_text = False
    refusal = (
        "no __dict__ for setting new attributes"
        if sys.version_info >= (3, 11)
        else "object has no attribute '_parent'"
    )
    with pytest.raises(AttributeError, match=refusal):
        value._parent = None
