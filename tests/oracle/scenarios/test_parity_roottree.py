"""`getroottree` on elements and what its tree answers."""

import warnings

from tests.oracle.harness import scenario
from tests.oracle.parity_kit import outcome, said

NS = {"p": "http://schemas.openxmlformats.org/presentationml/2006/main"}


ODD = (
    '<a:x xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:b="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns="urn:d">'
    "<!--c--><y/><y/><a:p/><!--d--><?pi a?><?pj b?><?pi c?>"
    '<z xmlns="urn:e"/><b:p/><a:q/><a:p/><n xmlns=""/><n xmlns=""><n/></n>'
    "<y><!--e--><y/></y></a:x>"
)


def paths(m, root):
    found = root.getroottree()
    return [
        found.getpath(e)
        for e in root.xpath("descendant-or-self::node()[not(self::text())]")
    ]


@scenario(owner="T30")
def scn_getroottree_getpath(m, out):
    parse_xml = m.imp("oxml").parse_xml
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    m.record("slide", paths(m, slide._element))
    odd = parse_xml(ODD)
    m.record("odd", paths(m, odd))
    child = slide.shapes[1]._element
    found = child.getroottree()
    m.record(
        "identity",
        [
            found.getroot() is slide._element,
            found.getroot() is child.getroottree().getroot(),
            found is child.getroottree(),
            found == child.getroottree(),
            bool(found),
        ],
    )
    removed = child[0]
    child.remove(removed)
    m.record(
        "removed",
        [
            removed.getroottree().getroot() is slide._element,
            removed.getroottree().getpath(removed),
            found.getpath(removed[0]),
        ],
    )
    made = m.imp("oxml.xmlchemy").OxmlElement("a:p")
    inner = m.imp("oxml.xmlchemy").OxmlElement("a:r")
    m.record(
        "new", [made.getroottree().getroot() is made, made.getroottree().getpath(made)]
    )
    made.append(inner)
    m.record(
        "adopted",
        [inner.getroottree().getroot() is made, inner.getroottree().getpath(inner)],
    )
    slide._element.cSld.spTree.append(made)
    m.record(
        "moved",
        [
            inner.getroottree().getroot() is slide._element,
            inner.getroottree().getpath(inner),
        ],
    )
    other = parse_xml(ODD)
    for label, argument in (("elsewhere", other), ("int", 1), ("none", None)):
        m.record(label, said(m, lambda a=argument: found.getpath(a)))


@scenario(owner="T30")
def scn_getroottree_searches(m, out):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    found = slide.shapes[1]._element.getroottree()
    calls = {
        "find deep": lambda: found.find(".//{*}cNvPr"),
        "find rooted": lambda: found.find("/{*}cSld"),
        "find root tag": lambda: found.find(found.getroot().tag),
        "find prefixed": lambda: found.find("p:cSld", namespaces=NS),
        "findall": lambda: found.findall(".//{*}cNvPr"),
        "findall rooted": lambda: found.findall("/{*}cSld"),
        "findtext": lambda: found.findtext(".//{*}t", "none"),
        "findtext rooted": lambda: found.findtext("/{*}nope", default="none"),
        "iterfind": lambda: list(found.iterfind(".//{*}ph")),
        "iterfind rooted": lambda: list(found.iterfind("/{*}cSld")),
        "iter": lambda: list(found.iter("{*}cNvPr", "{*}ph")),
        "iter all": lambda: [e.tag for e in found.iter()],
        "xpath nodes": lambda: found.xpath("//p:sp", namespaces=NS),
        "xpath root": lambda: found.xpath("/p:sld", namespaces=NS),
        "xpath relative": lambda: found.xpath("p:cSld", namespaces=NS),
        # lxml's smart strings are plain `str` here (DIV-070).
        "xpath strings": lambda: [str(s) for s in found.xpath("//@id")],
        "xpath number": lambda: found.xpath("count(//*)"),
        "xpath error": lambda: found.xpath("//q:sp"),
    }
    for label, call in calls.items():
        with warnings.catch_warnings(record=True) as heard:
            warnings.simplefilter("always")
            value = outcome(m, call)
        m.record(label, [value, [[w.category.__name__, str(w.message)] for w in heard]])
