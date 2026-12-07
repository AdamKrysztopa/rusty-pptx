# ruff: noqa: B023
"""The oxml helpers and the element proxy: `qn`, `nsdecls`, `parse_xml`, `OxmlElement` and the
lxml-subset methods of `BaseOxmlElement`, driven through scripted edit sequences."""

import copy
import gc
import random

from tests.oracle.harness import scenario

NSDECLS = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)
SLIDE = (
    f'<p:sld {NSDECLS}><p:cSld name="s"><p:spTree>'
    '<p:nvGrpSpPr><p:cNvPr id="1" name="g"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    '<p:sp><p:nvSpPr><p:cNvPr id="2" name="a"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="1" y="2"/><a:ext cx="3" cy="4"/></a:xfrm></p:spPr></p:sp>'
    '<p:sp><p:nvSpPr><p:cNvPr id="3" name="b"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
    "<p:spPr/></p:sp>"
    "<!--note-->"
    "</p:spTree></p:cSld></p:sld>"
)
TAGS = ("a:ext", "a:off", "p:cNvPr", "p:nvPr", "p:spPr", "p:sp", "p:nvSpPr", "a:xfrm")


def summary(value):
    """A primitive stand-in for an element result, so both libraries encode alike."""
    if isinstance(value, str):
        return str(value)
    if isinstance(value, (bytes, int, float, bool, type(None))):
        return value
    if isinstance(value, (list, tuple)):
        return [summary(v) for v in value]
    if isinstance(value, dict):
        return {k: summary(v) for k, v in value.items()}
    if hasattr(value, "tag") and hasattr(value, "attrib"):
        tag = (
            value.tag
            if isinstance(value.tag, str)
            else getattr(value.tag, "__name__", "?")
        )
        return ["el", tag, dict(value.attrib), value.text, value.tail, len(value)]
    return f"<{type(value).__name__}>"


def tagname(el):
    return el.tag if isinstance(el.tag, str) else "<factory>"


def nodes(root):
    return list(root.iter())


def ancestors(el):
    found = []
    parent = el.getparent()
    while parent is not None:
        found.append(parent)
        parent = parent.getparent()
    return found


def pick(rng, items):
    return items[rng.randrange(len(items))] if items else None


# Clark names no attribute can have, beside ones that only look odd.
ATTRIBUTE_NAMES = (
    "mc:Ignorable", "a:b", ":", "a:", "bad name", "1x", "a}", "{u}a:b", "{u}a}b",
    "{u}bad name", "{u}1", "{}a b", "", "{}", "{u}", "{u", "x\x00", "{u\x00}a",
    "{bad uri}a", b"a:b", b"ok", 1, None,
)  # fmt: skip


@scenario(owner="T14")
def scn_attribute_names(m, out):
    oxml = m.imp("oxml")
    for name in ATTRIBUTE_NAMES:
        el = oxml.parse_xml(f'<a:off {NSDECLS} x="1"/>')
        calls = {
            "get": lambda: el.get(name),
            "get default": lambda: el.get(name, "d"),
            "attrib.get": lambda: el.attrib.get(name, "d"),
            "in": lambda: name in el.attrib,
            "getitem": lambda: el.attrib[name],
            "pop": lambda: el.attrib.pop(name),
            "pop default": lambda: el.attrib.pop(name, "d"),
            "delitem": lambda: el.attrib.__delitem__(name),
            "set": lambda: el.set(name, "v"),
            "set a number": lambda: el.set(name, 5),
            "set a null": lambda: el.set(name, "\x00"),
            "setitem": lambda: el.attrib.__setitem__(name, "v"),
            "update": lambda: el.attrib.update({name: "u"}),
            "get after": lambda: el.get(name),
        }
        for call, fn in calls.items():
            m.attempt(f"{name!r} {call}", fn)
        m.record(f"{name!r} attributes", dict(el.attrib))


@scenario(owner="T14")
def scn_empty_strings_in_xml(m, out):
    """lxml keeps a text node for `""`, which switches the indentation off where it stands."""
    oxml = m.imp("oxml")
    inner = '<a:xfrm><a:off x="1" y="2"/><a:ext cx="3" cy="4"/></a:xfrm><a:ln/>'
    parsed = {
        "plain": f"<p:spPr {NSDECLS}>{inner}</p:spPr>",
        "empty cdata first": f"<p:spPr {NSDECLS}><![CDATA[]]>{inner}</p:spPr>",
        "empty cdata last": f"<p:spPr {NSDECLS}>{inner}<![CDATA[]]></p:spPr>",
        "empty pair": f"<p:spPr {NSDECLS}><a:ln></a:ln>{inner}</p:spPr>",
    }
    for name, source in parsed.items():
        root = oxml.parse_xml(source)
        m.record(name, [str(root.xml), [(e.text, e.tail) for e in root.iter()]])
    paths = {"root": (), "child": (0,), "leaf": (0, 0), "last": (1,)}
    for field in ("text", "tail"):
        for where, path in paths.items():
            root = oxml.parse_xml(parsed["plain"])
            target = root
            for index in path:
                target = target[index]
            for value in ("", None, "", "x", ""):
                setattr(target, field, value)
                m.record(
                    f"{field} of {where} = {value!r}",
                    [str(root.xml), str(target.xml), getattr(target, field)],
                )
            moved = oxml.parse_xml(parsed["plain"])
            moved.append(target) if path else None
            m.record(f"{field} of {where} moved", [str(root.xml), str(moved.xml)])


@scenario
def scn_oxml_helpers(m, out):
    ns = m.imp("oxml.ns")
    oxml = m.imp("oxml")
    xmlchemy = m.imp("oxml.xmlchemy")
    for tag in (
        "a:t",
        "p:sld",
        "r:id",
        "w:body",
        "xsi:type",
        "zz:t",
        "t",
        "",
        ":t",
        "a:",
        "a:b:c",
    ):
        m.attempt(f"qn({tag!r})", ns.qn, tag)
    m.attempt("qn(5)", ns.qn, 5)
    m.attempt("qn(None)", ns.qn, None)
    for prefixes in ((), ("a",), ("a", "p"), ("p", "r", "a"), ("zz",), ("a", "zz")):
        m.attempt(f"nsdecls{prefixes}", ns.nsdecls, *prefixes)
    m.attempt("nsdecls(5)", ns.nsdecls, 5)
    for pfx in ("a", "p", "zz", ""):
        m.attempt(f"nsuri({pfx!r})", ns.nsuri, pfx)
    m.attempt("namespaces", ns.namespaces, "a", "p")
    m.attempt("namespaces zz", ns.namespaces, "zz")
    m.record("nsmap is namespaces", ns.nsmap is ns.namespaces)

    for label, xml in (
        ("str", SLIDE),
        ("bytes", SLIDE.encode()),
        ("bytearray", bytearray(SLIDE.encode())),
        ("declared bytes", b'<?xml version="1.0" encoding="UTF-8"?><a/>'),
        ("declared str", '<?xml version="1.0" encoding="UTF-8"?><a/>'),
        ("declared str no encoding", '<?xml version="1.0"?><a/>'),
        ("empty", ""),
        ("unclosed", b"<a"),
        ("text only", "hello"),
        ("int", 5),
        ("None", None),
        ("prefixed", '<q:x xmlns:q="u"/>'),
        ("blank text kept", '<a:t xmlns:a="u"> </a:t>'),
    ):
        el = m.attempt(f"parse_xml {label}", lambda x=xml: summary(oxml.parse_xml(x)))
        if el is not None and label in ("str", "bytes", "bytearray"):
            m.attempt(
                f"parse_xml {label} xml", lambda x=xml: str(oxml.parse_xml(x).xml)
            )
    root = oxml.parse_xml(SLIDE)
    m.record("root xml", str(root.xml))
    m.record("nsmap", root.nsmap)
    m.record("_nsptag", str(root._nsptag))
    m.record("repr class prefix", repr(root).split(" ")[0] != "")

    for tag in ("a:t", "p:sp", "a:ext", "zz:t", "t", 5):
        el = m.attempt(
            f"OxmlElement({tag!r})", lambda t=tag: summary(xmlchemy.OxmlElement(t))
        )
        if el is not None:
            made = xmlchemy.OxmlElement(tag)
            m.attempt(f"OxmlElement({tag!r}) nsmap", lambda e=made: e.nsmap)
            m.attempt(f"OxmlElement({tag!r}) parent", lambda e=made: e.getparent())
    m.attempt(
        "OxmlElement nsmap kw",
        lambda: xmlchemy.OxmlElement("a:t", nsmap={"a": "u"}).nsmap,
    )
    m.attempt("OxmlElement attrs kw", xmlchemy.OxmlElement, "a:t", attrs={"x": "1"})


@scenario
def scn_oxml_base_element_members(m, out):
    oxml = m.imp("oxml")
    xmlchemy = m.imp("oxml.xmlchemy")
    ns = m.imp("oxml.ns")
    qn = ns.qn
    root = oxml.parse_xml(SLIDE)
    tree = root.find(".//" + qn("p:spTree"))
    m.record(
        "first_child_found_in",
        summary(tree.first_child_found_in("p:sp", "p:nvGrpSpPr")),
    )
    m.record("first_child_found_in none", tree.first_child_found_in("a:ext", "a:off"))
    m.attempt("first_child_found_in bad prefix", tree.first_child_found_in, "zz:x")
    m.record("first_child_found_in no args", tree.first_child_found_in())
    new = xmlchemy.OxmlElement("p:sp")
    m.record(
        "insert_element_before returns", new is tree.insert_element_before(new, "p:sp")
    )
    m.record("after insert before", [tagname(c) for c in tree])
    last = xmlchemy.OxmlElement("p:sp")
    tree.insert_element_before(last, "a:ext")
    m.record("after insert appended", [tagname(c) for c in tree][-3:])
    tree.remove_all("p:sp")
    m.record("after remove_all", [tagname(c) for c in tree])
    m.attempt("remove_all bad", tree.remove_all, "zz:x")
    m.record("xml of spTree", str(tree.xml))
    m.record("root xpath", [str(x) for x in root.xpath("//p:cNvPr/@id")])
    m.record("root xpath count", root.xpath("count(//p:cNvPr)"))
    m.record("xpath elements", summary(root.xpath("//p:cNvPr")))
    m.record("xpath string()", str(root.xpath("string(//p:cNvPr/@name)")))
    m.record("xpath bool", root.xpath("boolean(//p:sp)"))
    m.attempt("xpath namespaces kw", root.xpath, "//p:sp", namespaces={"p": "u"})
    m.attempt("xpath no args", root.xpath)
    m.attempt("xpath two args", root.xpath, "//p:sp", {})
    m.attempt("xpath bad expr", root.xpath, "//p:sp[")
    m.attempt("xpath unknown prefix", root.xpath, "//zz:sp")
    m.attempt("xpath non-str", root.xpath, 5)
    for label, call in (
        ("find", lambda: summary(root.find(".//" + qn("a:ext")))),
        ("find missing", lambda: root.find(".//" + qn("a:nope"))),
        ("findall", lambda: [e.get("id") for e in root.findall(".//" + qn("p:cNvPr"))]),
        ("findall pred", lambda: len(root.findall(".//" + qn("p:sp") + "[1]"))),
        ("findtext", lambda: root.findtext(".//" + qn("a:off"), "d")),
        ("findtext missing", lambda: root.findtext(".//" + qn("a:nope"), "d")),
        ("findtext none", lambda: root.findtext(".//" + qn("a:nope"))),
        ("iterfind", lambda: [e.tag for e in root.iterfind(".//" + qn("p:cNvPr"))]),
        ("find non-str", lambda: root.find(5)),
        ("find bad", lambda: root.find("[")),
        (
            "iter",
            lambda: [e.tag if isinstance(e.tag, str) else "?" for e in root.iter()],
        ),
        ("iter tag", lambda: [e.get("id") for e in root.iter(qn("p:cNvPr"))]),
        ("iter tags", lambda: len(list(root.iter(qn("p:sp"), qn("a:ext"))))),
        ("iter *", lambda: len(list(root.iter("*")))),
        ("iter {*}", lambda: len(list(root.iter("{*}ext")))),
        ("iterchildren", lambda: [tagname(e) for e in tree.iterchildren()]),
        (
            "iterchildren reversed",
            lambda: [tagname(e) for e in tree.iterchildren(reversed=True)],
        ),
        ("iterchildren tag", lambda: len(list(tree.iterchildren(qn("p:sp"))))),
        ("itertext", lambda: list(root.itertext())),
        ("reversed", lambda: [tagname(e) for e in reversed(tree)]),
        ("len", lambda: len(tree)),
        ("contains", lambda: (tree[0] in tree, root in tree, "x" in tree)),
        ("getitem neg", lambda: summary(tree[-1])),
        ("getitem slice", lambda: summary(tree[1:3])),
        ("getitem step", lambda: summary(tree[::-2])),
        ("getitem oob", lambda: tree[99]),
        ("getitem str", lambda: tree["a"]),
        ("getitem float", lambda: tree[1.5]),
        ("index", lambda: tree.index(tree[1])),
        ("index start", lambda: tree.index(tree[1], 2)),
        ("index foreign", lambda: tree.index(root)),
        ("index non-el", lambda: tree.index("x")),
        ("prefix", lambda: (root.prefix, tree[0].prefix)),
        ("bool", lambda: bool(root)),
    ):
        m.attempt(label, call)


@scenario
def scn_element_ops_differential(m, out):
    oxml = m.imp("oxml")
    xmlchemy = m.imp("oxml.xmlchemy")
    qn = m.imp("oxml.ns").qn
    for seed in (11, 23, 47):
        rng = random.Random(seed)
        root = oxml.parse_xml(SLIDE)
        held = []
        for step in range(220):
            els = nodes(root)
            target = pick(rng, els)
            other = pick(rng, els)
            op = rng.choice(
                (
                    "append",
                    "insert",
                    "addnext",
                    "addprevious",
                    "remove",
                    "set",
                    "unset",
                    "text",
                    "tail",
                    "delitem",
                    "setitem",
                    "delslice",
                    "setslice",
                    "deepcopy",
                    "new",
                    "hold",
                    "heldappend",
                    "replace",
                    "clear",
                    "extend",
                    "getters",
                    "xpath",
                    "findall",
                    "attribset",
                    "attribdel",
                    "index",
                    "moveheld",
                )
            )
            if len(els) > 60:
                op = "delitem" if rng.random() < 0.5 else "remove"
            if op == "deepcopy" and target is root:
                op = "hold"
            if op in ("setitem", "setslice") and (
                other is target or other in ancestors(target)
            ):
                op = "getters"
            label = f"{seed}:{step}:{op}"
            tag = rng.choice(TAGS)
            if op == "append":
                m.attempt(label, lambda: target.append(other))
            elif op == "insert":
                m.attempt(label, lambda: target.insert(rng.randrange(-3, 5), other))
            elif op == "addnext":
                m.attempt(label, lambda: target.addnext(other))
            elif op == "addprevious":
                m.attempt(label, lambda: target.addprevious(other))
            elif op == "remove":
                parent = target.getparent()
                if parent is not None and rng.random() < 0.8:
                    m.attempt(label, lambda: parent.remove(target))
                else:
                    m.attempt(label, lambda: target.remove(other))
            elif op == "set":
                m.attempt(
                    label,
                    lambda: target.set(rng.choice(("a", qn("r:id"), "x")), str(step)),
                )
            elif op == "unset":
                m.attempt(
                    label,
                    lambda: target.attrib.pop(
                        rng.choice(("a", "id", "x", qn("r:id"))), None
                    ),
                )
            elif op == "text":
                m.attempt(
                    label,
                    lambda: setattr(target, "text", rng.choice((None, "", "t", " "))),
                )
            elif op == "tail":
                m.attempt(
                    label,
                    lambda: setattr(target, "tail", rng.choice((None, "", "u", " "))),
                )
            elif op == "delitem":
                m.attempt(label, lambda: target.__delitem__(rng.randrange(-2, 3)))
            elif op == "setitem":
                m.attempt(
                    label, lambda: target.__setitem__(rng.randrange(-2, 3), other)
                )
            elif op == "delslice":
                a, b = rng.randrange(-3, 4), rng.randrange(-3, 4)
                m.attempt(
                    label,
                    lambda: target.__delitem__(
                        slice(a, b, rng.choice((None, 1, 2, -1)))
                    ),
                )
            elif op == "setslice":
                a, b = rng.randrange(-3, 4), rng.randrange(-3, 4)
                m.attempt(label, lambda: target.__setitem__(slice(a, b), [other]))
            elif op == "deepcopy":
                held.append(copy.deepcopy(target))
            elif op == "new":
                held.append(xmlchemy.OxmlElement(tag))
            elif op == "hold":
                held.append(target)
            elif op == "heldappend":
                clone = pick(rng, held)
                if clone is not None:
                    m.attempt(label, lambda: target.append(clone))
            elif op == "moveheld":
                clone = pick(rng, held)
                if clone is not None:
                    m.attempt(label, lambda: target.addprevious(clone))
            elif op == "replace":
                clone = pick(rng, held)
                if clone is not None:
                    m.attempt(label, lambda: target.replace(other, clone))
            elif op == "clear":
                m.attempt(label, lambda: target.clear(keep_tail=rng.random() < 0.5))
            elif op == "extend":
                m.attempt(
                    label,
                    lambda: target.extend([other] if rng.random() < 0.5 else held[-2:]),
                )
            elif op == "getters":
                m.attempt(
                    label,
                    lambda: summary(
                        [
                            target.getparent(),
                            target.getnext(),
                            target.getprevious(),
                            list(target.keys()),
                            list(target.values()),
                            target.items(),
                            target.get("id"),
                            target.get("x", "dflt"),
                            target.prefix,
                            target.nsmap,
                        ]
                    ),
                )
            elif op == "xpath":
                m.attempt(
                    label,
                    lambda: summary(
                        root.xpath(
                            rng.choice(
                                (
                                    "//p:sp",
                                    "//@id",
                                    "count(//*)",
                                    "//a:ext/..",
                                    "string(//p:cNvPr[1]/@name)",
                                )
                            )
                        )
                    ),
                )
            elif op == "findall":
                m.attempt(
                    label, lambda: summary(target.findall(".//" + qn(rng.choice(TAGS))))
                )
            elif op == "attribset":
                m.attempt(
                    label,
                    lambda: target.attrib.__setitem__("k" + str(step % 3), str(step)),
                )
            elif op == "attribdel":
                m.attempt(label, lambda: target.attrib.__delitem__("k" + str(step % 3)))
            elif op == "index":
                m.attempt(label, lambda: target.index(other))
            if step % 10 == 0 or step == 219:
                m.record(f"{seed}:{step} xml", str(root.xml))
                m.record(
                    f"{seed}:{step} held",
                    summary([h for h in held if h.getparent() is None][:6]),
                )
        m.record(
            f"{seed} final doc order",
            [e.tag for e in root.iter() if isinstance(e.tag, str)],
        )


@scenario
def scn_element_identity_and_detached(m, out):
    oxml = m.imp("oxml")
    xmlchemy = m.imp("oxml.xmlchemy")
    qn = m.imp("oxml.ns").qn
    root = oxml.parse_xml(SLIDE)
    sp = root.findall(".//" + qn("p:sp"))[0]
    cnv = sp.find(".//" + qn("p:cNvPr"))
    m.record("same proxy via two paths", root[0][0][1] is sp)
    m.record("find twice", sp.find(".//" + qn("p:cNvPr")) is cnv)
    m.record("getparent identity", cnv.getparent().getparent() is sp)
    m.record(
        "iter identity",
        [
            e is c
            for e, c in zip(
                root.iter(qn("p:cNvPr")), root.findall(".//" + qn("p:cNvPr"))
            )
        ],
    )
    parent = sp.getparent()
    parent.remove(sp)
    m.record("detached name", cnv.get("name"))
    m.record("detached getparent", sp.getparent())
    m.record("detached child getparent is sp", cnv.getparent().getparent() is sp)
    m.record("detached xml", str(sp.xml))
    m.record("detached xpath", [str(x) for x in sp.xpath(".//p:cNvPr/@name")])
    m.record("remaining", [tagname(c) for c in parent])
    again = oxml.parse_xml(SLIDE)
    target = again[0][0]
    target.append(sp)
    m.record("adopted identity", sp.getparent() is target and sp[0][0] is cnv)
    m.record("adopted name", cnv.get("name"))
    m.record("adopted doc", str(again.xml))
    clone = copy.deepcopy(sp)
    m.record("deepcopy fresh", clone is not sp and clone.getparent() is None)
    target.append(clone)
    m.record("clone identity kept", clone.getparent() is target and target[-1] is clone)
    m.record("clone vs source", [str(clone.xml) == str(sp.xml), clone[0][0] is cnv])
    held = xmlchemy.OxmlElement("a:ext")
    held.set("cx", "1")
    target.append(held)
    m.record("loose appended", target[-1] is held and held.getparent() is target)
    fresh = oxml.parse_xml(f"<p:sp {NSDECLS}/>")
    m.attempt("append parsed root", target.append, fresh)
    m.record("parsed root moved", fresh.getparent() is target)
    m.record("final", str(again.xml))


@scenario
def scn_oxml_generated_members(m, out):
    """The generated members the recipe corpus reaches, served by the allowlisted table."""
    oxml = m.imp("oxml")
    qn = m.imp("oxml.ns").qn
    lst = oxml.parse_xml(
        f'<p:sldIdLst {NSDECLS}><p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId3"/></p:sldIdLst>'
    )
    first = lst[0]
    m.record("sldId.rId", first.rId)
    first.rId = "rId9"
    m.record("sldId.rId set", [first.rId, first.get(qn("r:id"))])
    m.attempt("sldId.rId bad type", setattr, first, "rId", 5)
    m.attempt("sldIdLst.rId", getattr, lst, "rId")
    m.attempt("sldId unknown attr", getattr, first, "nope")
    m.attempt("sldId set unknown attr", setattr, first, "nope", 1)

    sp_pr = oxml.parse_xml(f"<p:spPr {NSDECLS}/>")
    m.record("spPr.solidFill none", sp_pr.solidFill)
    sp_pr.append(
        oxml.parse_xml(
            f'<a:solidFill {NSDECLS}><a:srgbClr val="FF0000"/></a:solidFill>'
        )
    )
    m.record("spPr.solidFill", summary(sp_pr.solidFill))
    fill = sp_pr.solidFill
    m.record("fill.get_or_change_to_srgbClr", summary(fill.get_or_change_to_srgbClr()))
    fill.remove(fill[0])
    created = fill.get_or_change_to_srgbClr()
    m.record("created srgbClr", [created.tag, str(fill.xml)])
    m.attempt("spPr.get_or_add_tcPr", getattr, sp_pr, "get_or_add_tcPr")

    tc = oxml.parse_xml(
        f"<a:tc {NSDECLS}><a:txBody><a:bodyPr/><a:p/></a:txBody></a:tc>"
    )
    tcpr = tc.get_or_add_tcPr()
    m.record("tcPr added", [tcpr.tag, str(tc.xml)])
    m.record("tcPr again", tc.get_or_add_tcPr() is tcpr)
    sf = tcpr.get_or_change_to_solidFill()
    m.record("tcPr solidFill", [sf.tag, str(tc.xml)])
    m.record("tcPr solidFill again", tcpr.get_or_change_to_solidFill() is sf)
    m.attempt("get_or_add_tcPr args", tc.get_or_add_tcPr, 1)
    m.record("method repr type", callable(tc.get_or_add_tcPr))
    m.attempt("tcPr.get_or_add_tcPr", getattr, tcpr, "get_or_add_tcPr")
    m.record("dir has insert_element_before", hasattr(tc, "insert_element_before"))


@scenario
def scn_namespace_prefixed_tag_and_blank_text(m, out):
    ns = m.imp("oxml.ns")
    tag = ns.NamespacePrefixedTag("a:foobar")
    m.record(
        "tag",
        [
            f"- {tag} -",
            tag == "a:foobar",
            tag.clark_name,
            tag.local_part,
            tag.nsmap,
            tag.nspfx,
            tag.nsuri,
        ],
    )
    m.record("from clark", str(ns.NamespacePrefixedTag.from_clark_name(tag.clark_name)))
    for bad in ("foobar", "a:b:c", "zz:t", 5):
        m.attempt(f"tag {bad!r}", lambda b=bad: str(ns.NamespacePrefixedTag(b)))
    m.record("namespaces", ns.namespaces("a", "p"))
    indented = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f"<a:p {ns.nsdecls('a')}>\n  <a:r>\n    <a:t>foobar</a:t>\n  </a:r>\n"
        "  <a:r><a:t> </a:t></a:r>\n</a:p>\n"
    )
    parsed = m.imp("oxml").parse_xml(indented.encode())
    m.record("blank text between elements removed", str(parsed.xml))
    m.record(
        "texts and tails",
        [[e.text, e.tail] for e in [parsed, *parsed, parsed[0][0], parsed[1][0]]],
    )


HELPERS = (
    "xml",
    "_nsptag",
    "first_child_found_in",
    "insert_element_before",
    "remove_all",
)
PLAIN_XML = (
    f'<p:sld {NSDECLS}><p:cSld><p:spTree><a:zzz uri="x"><a:k/></a:zzz>'
    '<x:odd xmlns:x="urn:odd"><x:inner/></x:odd><p:grpSp><p:foo/></p:grpSp>'
    "<!--c--><?pi d?></p:spTree></p:cSld></p:sld>"
)


def describe_class(m, el):
    cls = type(el)
    return {
        "name": cls.__name__,
        "module": cls.__module__.replace(m.name, "pptx"),
        "mro": [c.__name__ for c in cls.__mro__],
        "helpers": {name: hasattr(el, name) for name in HELPERS},
        "in class": {name: name in dir(cls) for name in HELPERS},
    }


def helper(el, name):
    value = getattr(el, name)
    return str(value) if name in ("xml", "_nsptag") else callable(value)


@scenario(owner="T30")
def scn_unregistered_tags_are_plain_elements(m, out):
    oxml = m.imp("oxml")
    xmlchemy = m.imp("oxml.xmlchemy")
    root = oxml.parse_xml(PLAIN_XML)
    seen = {}
    for el in root.iter():
        if isinstance(el.tag, str):
            seen.setdefault(el.tag, el)
    for tag, el in seen.items():
        m.record(f"class of {tag}", describe_class(m, el))
        for name in HELPERS:
            m.attempt(f"{tag}.{name}", helper, el, name)
        m.attempt(f"{tag}.xpath('.')", el.xpath, ".")
        m.attempt(f"{tag}.xpath(p:)", el.xpath, "//p:sp")
        m.attempt(
            f"{tag}.xpath(namespaces)",
            el.xpath,
            "//q:k",
            namespaces={"q": "http://schemas.openxmlformats.org/drawingml/2006/main"},
        )
        m.attempt(f"{tag}.xpath(smart_strings)", el.xpath, "@uri", smart_strings=False)
        m.attempt(
            f"{tag}.xpath(_path=)", lambda: [str(v) for v in el.xpath(_path="@uri")]
        )
        m.attempt(f"{tag}.xpath(xpath_str=)", el.xpath, xpath_str="@uri")
        m.attempt(f"{tag}.xpath()", el.xpath)
        m.attempt(f"{tag}.xpath(1, 2)", el.xpath, ".", 2)
        m.attempt(f"{tag} set new attribute", setattr, el, "freshly_added", 1)
        m.attempt(f"{tag} del missing attribute", delattr, el, "freshly_added")
        m.record(f"{tag} repr", repr(el).split(" at 0x")[0])
    odd = seen["{urn:odd}odd"]
    for label, el in (
        ("copy", copy.deepcopy(odd)),
        ("child of plain", odd[0]),
        ("made", xmlchemy.OxmlElement("a:zzz")),
    ):
        m.record(
            f"{label} class",
            [type(el).__name__, type(el).__module__.replace(m.name, "pptx")],
        )
        m.attempt(f"{label}.xml", helper, el, "xml")
    child = xmlchemy.OxmlElement("p:sp")
    odd.append(child)
    m.record("type after append", [type(c).__name__ for c in odd])
    m.record("registered child's parent", type(child.getparent()).__name__)
    m.attempt("BaseOxmlElement()", xmlchemy.BaseOxmlElement)
    m.record(
        "BaseOxmlElement base",
        [c.__name__ for c in xmlchemy.BaseOxmlElement.__mro__],
    )


SMART_XML = (
    f'<p:sld {NSDECLS} id="7">head<p:cSld name="s"><p:spTree>'
    '<a:zzz uri="x">in<a:k/>tail</a:zzz>text</p:spTree></p:cSld>end</p:sld>'
)
SMART_PATHS = (
    "/p:sld/@id",
    "//@uri",
    "//text()",
    "//a:zzz/text()",
    "//a:k/following-sibling::text()",
    "string(/p:sld)",
    "name(/p:sld)",
    "local-name(//a:k)",
    "concat('a', 'b')",
    "normalize-space(' x ')",
    "//a:zzz/@uri | //p:cSld/@name",
)
SMART_NAMES = (
    "attrname",
    "is_text",
    "is_tail",
    "is_attribute",
    "getparent",
    "upper",
    "foo",
    "_parent",
    "_state",
    "__class__",
    "__dict__",
    "__doc__",
    "__slots__",
    "__weakref__",
)


def smart_facts(m, r):
    cls = type(r)
    return {
        "class": [cls.__name__, cls.__module__, [c.__name__ for c in cls.__mro__]],
        "value": str(r),
        "flags": [r.is_attribute, r.is_text, r.is_tail, r.attrname],
        "parent": None if r.getparent() is None else str(r.getparent().tag),
        "private": sorted(n for n in dir(r) if n.startswith("_") and "__" not in n),
        "slots": hasattr(r, "__slots__"),
        "dict": hasattr(r, "__dict__"),
        "str ops": [
            type(r.upper()).__name__,
            type(r + "x").__name__,
            type(r[:1]).__name__,
        ],
        "eq": [r == str(r), hash(r) == hash(str(r)), r == "no"],
    }


@scenario(owner="T30")
def scn_xml_strings_and_smart_strings(m, out):
    import pickle

    oxml = m.imp("oxml")
    xmlchemy = m.imp("oxml.xmlchemy")
    root = oxml.parse_xml(SMART_XML)
    xml = root.xml
    m.record(
        "xml class", [type(xml).__name__, type(xml).__module__.replace(m.name, "pptx")]
    )
    m.record("xml text", str(xml))
    text = str(xml)
    lines = text.splitlines()
    swapped = text.replace(
        "<p:sld xmlns:a=", "<p:sld  xmlns:a="
    )  # whitespace between attributes
    reordered = lines[0].split(" ")
    reordered = " ".join([reordered[0], *reversed(reordered[1:])])
    reordered = "\n".join([reordered, *lines[1:]]) + "\n"
    for label, other in (
        ("same", text),
        ("reflowed", swapped),
        ("reordered", reordered),
        ("attrs swapped", text.replace('name="s"', 'name="s" ', 1)),
        ("different", str(xml).replace("a:k", "a:q")),
        ("fewer lines", " ".join(lines) + "\n"),
        ("not a string", 5),
        ("none", None),
        ("bytes", str(xml).encode()),
        ("plain", "x"),
    ):
        m.attempt(f"xml == {label}", lambda: xml == other)
        m.attempt(f"xml != {label}", lambda: xml != other)
        m.attempt(f"{label} == xml", lambda: other == xml)
    m.attempt("xml hash", lambda: hash(xml) == hash(str(xml)))
    m.attempt("xml len", len, xml)
    m.record("xml split", [type(x).__name__ for x in xml.splitlines()])
    for el in (root, root[0], root[0][0], root[0][0][0]):
        m.attempt("xml of an element", lambda: [type(el.xml).__name__, str(el.xml)])
        m.attempt("_nsptag", lambda: shown_tag(m, el))
    for label, tag in (
        ("unknown namespace", "{urn:q}q"),
        ("no namespace", "q"),
        ("empty namespace", "{}q"),
    ):
        retagged = oxml.parse_xml(SMART_XML)
        retagged.tag = tag
        m.attempt(f"_nsptag {label}", lambda: shown_tag(m, retagged))
    m.attempt(
        "_nsptag of a comment",
        lambda: shown_tag(m, oxml.parse_xml(SMART_XML + "<!--c-->")[0]),
    )
    for path in SMART_PATHS:
        found = root.xpath(path)
        found = found if isinstance(found, list) else [found]
        m.record(f"smart {path}", [smart_facts(m, r) for r in found])
        for r in found[:1]:
            m.record(
                f"smart {path} copies",
                [
                    smart_facts(m, copy_of)
                    for copy_of in (
                        __import__("copy").copy(r),
                        __import__("copy").deepcopy(r),
                        pickle.loads(pickle.dumps(r)),
                    )
                ],
            )
            m.attempt(f"smart {path} getparent()", lambda: r.getparent() is None)
            for name in SMART_NAMES:
                m.attempt(f"smart {path} set {name}", setattr, r, name, 1)
                m.attempt(f"smart {path} del {name}", delattr, r, name)
                m.attempt(
                    f"smart {path} get {name}", lambda: type(getattr(r, name)).__name__
                )
    cls = type(root.xpath("/p:sld/@id")[0])
    m.attempt("cls()", lambda: smart_facts(m, cls()))
    m.attempt("cls('x')", lambda: smart_facts(m, cls("x")))
    m.attempt("cls('x', 1)", cls, "x", 1)
    m.attempt("cls(b'x', 'ascii')", lambda: smart_facts(m, cls(b"x", "ascii")))
    m.attempt("cls(x=1)", cls, x=1)
    m.attempt("cls(5)", lambda: smart_facts(m, cls(5)))
    m.attempt(
        "xpath smart_strings=False",
        lambda: [type(x).__name__ for x in root.xpath("//@uri", smart_strings=False)],
    )
    m.record("class attributes", sorted(n for n in vars(cls) if not n.startswith("__")))
    m.attempt(
        "class is_text",
        lambda: (
            type(cls.is_text).__name__
            in ("property", "getset_descriptor", "member_descriptor")
        ),
    )
    m.record("XmlString", [xmlchemy.XmlString.__mro__[1].__name__])


def shown_tag(m, el):
    tag = el._nsptag
    return [
        type(tag).__name__,
        type(tag).__module__.replace(m.name, "pptx"),
        str(tag),
        tag.nspfx,
        tag.local_part,
        tag.nsuri,
        tag.clark_name,
        tag.nsmap,
    ]


RENAME_VALUES = (
    "q",
    b"renamed".decode(),
    bytearray(b"ba"),
    "{http://schemas.openxmlformats.org/drawingml/2006/main}q",
    "{http://schemas.openxmlformats.org/presentationml/2006/main}q",
    "{urn:new}q",
    "{}q",
    b"qq",
    b"{urn:new}qq",
    "a:q",
    "q r",
    "",
    "{urn:new}",
    "{urn:new",
    "1a",
    "q\x00",
    "ünï",
    None,
    5,
    ["q"],
)


@scenario(owner="T30")
def scn_tag_assignment(m, out):
    oxml = m.imp("oxml")
    for value in RENAME_VALUES:
        for path in (
            "//a:zzz",
            "//a:k",
            "//p:grpSp",
            "/p:sld",
            "//*[local-name()='odd']",
        ):
            root = oxml.parse_xml(PLAIN_XML)
            found = root.xpath(path)
            if not found:
                continue
            el = found[0]
            label = f"{path} = {value!r}"
            m.attempt(f"set {label}", setattr, el, "tag", value)
            m.record(
                f"after {label}",
                [
                    el.tag if isinstance(el.tag, (str, bytes)) else "?",
                    type(el.tag).__name__,
                    el.prefix,
                    sorted(el.nsmap.items(), key=lambda kv: kv[0] or ""),
                    type(el).__name__,
                    str(root.xml),
                ],
            )
            if isinstance(value, (str, bytes)):
                m.record(f"identity {label}", el.tag is value)
    root = oxml.parse_xml(PLAIN_XML)
    comment = root[0][0][3]
    pi = root[0][0][4]
    for label, node in (("comment", comment), ("pi", pi)):
        m.attempt(f"{label}.tag = 'q'", setattr, node, "tag", "q")
        m.record(f"{label} after the first", [node.text, str(root.xml)])
        m.attempt(f"{label}.tag = None", setattr, node, "tag", None)
        m.record(f"{label} after the second", [node.text, str(root.xml)])
        m.attempt(f"del {label}.tag", delattr, node, "tag")
        m.record(f"{label} after the delete", [node.text, str(root.xml)])
    el = root.xpath("//a:zzz")[0]
    m.attempt("del tag", delattr, el, "tag")
    m.record("after del tag", [el.tag, str(root.xml)])
    child = el[0]
    el.tag = "{urn:moved}renamed"
    m.record("child after", [child.tag, child.getparent().tag, str(root.xml)])
    m.record("find by new name", [e.tag for e in root.iter("{urn:moved}renamed")])
    m.record(
        "find by old name",
        [
            e.tag
            for e in root.iter(
                "{http://schemas.openxmlformats.org/drawingml/2006/main}zzz"
            )
        ],
    )
    sp = root.xpath("//p:grpSp")[0]
    sp.tag = "{http://schemas.openxmlformats.org/presentationml/2006/main}sp"
    m.record(
        "registered sibling lookups",
        [type(e).__name__ for e in root.xpath("//p:spTree/*")],
    )
    m.record("spTree sp_lst", len(root.xpath("//p:spTree")[0].xpath("p:sp")))
    m.record("live wrapper of the renamed element", type(sp).__name__)
    del sp
    gc.collect()
    m.record(
        "fresh wrapper of the renamed element",
        type(root.xpath("//p:spTree/p:sp")[0]).__name__,
    )
