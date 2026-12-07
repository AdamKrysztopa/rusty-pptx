"""`pptx.action`: ActionSetting and Hyperlink on a shape's click action, the slide jumps and their
bounds, and `CT_Hyperlink.action_verb` / `action_fields` as the action reads them."""

import inspect
import types

from tests.oracle.harness import scenario

PPTM = "act-props.pptm"
SHAPES = "shp-shapes.pptx"
GROUP = "shp-groupshape.pptx"
SLIDES = "sld-slides.pptx"
KINDS = (
    "none",
    "first slide",
    "last slide",
    "previous slide",
    "next slide",
    "last slide viewed",
    "named slide",
    "end show",
    "hyperlink",
    "other presentation",
    "open file",
    "custom slide show",
    "OLE action",
    "run macro",
    "run program",
    "play media",
)
A_NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
R_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def plain_signature(callable_):
    """Parameter names, kinds and defaults; annotations are the part of a signature this port
    does not copy."""
    return [
        [p.name, str(p.kind), repr(p.default)]
        for p in inspect.signature(callable_).parameters.values()
    ]


def slide_facts(slide):
    if slide is None:
        return None
    return [type(slide).__name__, slide.slide_id, str(slide.part.partname)]


def rels(part):
    return sorted(
        (
            rid,
            rel.reltype.rsplit("/", 1)[-1],
            rel.is_external,
            rel.target_ref if rel.is_external else str(rel.target_part.partname),
        )
        for rid, rel in part.rels.items()
    )


R_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def c_nv_pr(shape):
    return shape._element.xpath("./*[1]/p:cNvPr")[0]


def set_action(m, shape, url, tag="hlinkClick"):
    """Replace the shape's action element with one carrying `url`, as PowerPoint writes it."""
    cnv = c_nv_pr(shape)
    for old in cnv.xpath(f"./a:{tag}"):
        cnv.remove(old)
    cnv.insert(0, m.imp("oxml").parse_xml(f'<a:{tag} {A_NS} action="{url}"/>'))


def xml_of(shape):
    return str(c_nv_pr(shape).xml)


def hlink_facts(hlink):
    if hlink is None:
        return None
    return [
        hlink.tag.rsplit("}", 1)[-1],
        hlink.get(R_ID),
        hlink.get("action"),
        hlink.action_verb,
    ]


@scenario
def scn_click_action_each_kind_pptm(m, out):
    prs = m.root.Presentation(m.fixture(PPTM))
    slides = prs.slides
    shapes = slides[2].shapes
    for idx, kind in enumerate(KINDS):
        shape = shapes[idx]
        click = shape.click_action
        label = f"{idx} {kind}"
        m.record(
            f"{label} object",
            [
                type(click).__name__,
                click is shape.click_action,
                click.part is shape.part,
                click._hover,
                click._parent is shape,
                click._element is c_nv_pr(shape),
            ],
        )
        m.attempt(f"{label} action", lambda c=click: c.action)
        link = click.hyperlink
        m.record(
            f"{label} hyperlink",
            [type(link).__name__, link is click.hyperlink, link.address, link._hover],
        )
        m.attempt(f"{label} target_slide", lambda c=click: slide_facts(c.target_slide))
        m.record(f"{label} hlink", hlink_facts(click._hlink))
        m.attempt(f"{label} fields", lambda c=click: dict(c._hlink.action_fields))
        m.record(f"{label} xml", xml_of(shape))
    m.record("slide rels", rels(slides[2].part))
    for s_idx, slide in enumerate(slides):
        for sh_idx, shape in enumerate(slide.shapes):
            m.attempt(
                f"slide {s_idx} shape {sh_idx} action",
                lambda s=shape: [
                    type(s).__name__,
                    s.click_action.action,
                    s.click_action.hyperlink.address,
                ],
            )
    prs.save(f"{out}/each-kind.pptm")


@scenario
def scn_click_action_on_every_shape_kind(m, out):
    for name in (SHAPES, GROUP, "shp-picture.pptx", "shp-connector-props.pptx"):
        prs = m.root.Presentation(m.fixture(name))
        for s_idx, slide in enumerate(prs.slides):
            for sh_idx, shape in enumerate(slide.shapes):
                label = f"{name} {s_idx}.{sh_idx} {type(shape).__name__}"
                m.attempt(
                    f"{label} click_action",
                    lambda s=shape: [
                        type(s.click_action).__name__,
                        s.click_action is s.click_action,
                        s.click_action.action,
                        s.click_action.hyperlink.address,
                        s.click_action.target_slide,
                    ],
                )
                if type(shape).__name__ == "GroupShape":
                    for _ in range(2):
                        m.attempt(f"{label} again", getattr, shape, "click_action")
                    for child in shape.shapes:
                        m.attempt(
                            f"{label} child {type(child).__name__}",
                            lambda c=child: c.click_action.action,
                        )
        prs.save(f"{out}/{name}")


@scenario
def scn_target_slide_set_and_bounds(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    slides = prs.slides
    for slide in slides:
        slide.shapes.add_textbox(0, 0, 914400, 914400)
        slide.shapes.add_textbox(0, 0, 914400, 914400)
    target = slides[1]
    box = slides[0].shapes[0]
    click = box.click_action
    m.record("before", [click.action, click.target_slide, rels(slides[0].part)])
    click.target_slide = target
    m.record(
        "set",
        [
            click.action,
            slide_facts(click.target_slide),
            click.hyperlink.address,
            rels(slides[0].part),
            xml_of(box),
        ],
    )
    click.target_slide = target
    m.record("set twice", [rels(slides[0].part), xml_of(box)])
    click.target_slide = slides[2]
    m.record(
        "changed",
        [slide_facts(click.target_slide), rels(slides[0].part), xml_of(box)],
    )
    click.target_slide = None
    m.record("cleared", [click.action, click.target_slide, rels(slides[0].part)])
    click.target_slide = None
    m.record("cleared twice", xml_of(box))

    other = slides[0].shapes[-1].click_action
    other.target_slide = target
    click.target_slide = target
    m.record("shared rel", rels(slides[0].part))
    click.target_slide = None
    m.record("shared rel kept", [rels(slides[0].part), slide_facts(other.target_slide)])

    for value in (5, "slide", object(), [], types.SimpleNamespace()):
        click.target_slide = target
        m.attempt(
            f"assign {type(value).__name__}", setattr, click, "target_slide", value
        )
        m.record(
            f"after {type(value).__name__}",
            [click.action, xml_of(box), rels(slides[0].part)],
        )
    click.target_slide = target
    m.attempt(
        "assign object with part",
        setattr,
        click,
        "target_slide",
        types.SimpleNamespace(part=slides[2].part),
    )
    m.record("after object with part", [click.action, rels(slides[0].part)])

    last = len(slides) - 1
    for idx in (0, last):
        slide = slides[idx]
        shape = slide.shapes[0]
        action = shape.click_action
        for verb in ("nextslide", "previousslide", "firstslide", "lastslide"):
            set_action(m, shape, f"ppaction://hlinkshowjump?jump={verb}")
            m.attempt(
                f"slide {idx} {verb}",
                lambda a=action: [a.action, slide_facts(a.target_slide)],
            )
    prs.save(f"{out}/target-slide.pptx")


@scenario
def scn_target_slide_reads_on_the_named_slide_fixture(m, out):
    prs = m.root.Presentation(m.fixture(PPTM))
    slides = prs.slides
    shapes = slides[2].shapes
    named = shapes[6].click_action
    m.record("named", [slide_facts(named.target_slide), named.hyperlink.address])
    m.record("slides cache", [named._slides is named._slides, named._slide_index])
    for idx in (1, 2, 3, 4, 5):
        click = shapes[idx].click_action
        m.attempt(f"{idx} target", lambda c=click: slide_facts(c.target_slide))
        m.attempt(f"{idx} index", lambda c=click: c._slide_index)
    other = slides[0].shapes[0].click_action
    for value in slides:
        other.target_slide = value
        m.record(
            f"to {value.slide_id}",
            [
                slide_facts(other.target_slide),
                other.action,
                other.hyperlink.address,
                rels(slides[0].part),
            ],
        )
    prs.save(f"{out}/named-slide.pptm")


@scenario
def scn_hyperlink_address_assignment(m, out):
    prs = m.root.Presentation(m.fixture(SHAPES))
    slide = prs.slides[0]
    shapes = list(slide.shapes)
    first, second = shapes[0], shapes[1]
    link1, link2 = first.click_action.hyperlink, second.click_action.hyperlink
    m.record("before", [link1.address, link2.address, rels(slide.part)])
    link1.address = "https://example.com/a"
    m.record(
        "set",
        [link1.address, first.click_action.action, rels(slide.part), xml_of(first)],
    )
    link2.address = "https://example.com/a"
    m.record("shared", [link2.address, rels(slide.part)])
    link1.address = "mailto:someone@example.com"
    m.record("changed", [link1.address, link2.address, rels(slide.part)])
    link1.address = None
    m.record("cleared", [link1.address, link2.address, rels(slide.part), xml_of(first)])
    link2.address = ""
    m.record("emptied", [link2.address, rels(slide.part), xml_of(second)])
    link2.address = ""
    link1.address = None
    m.record("clear twice", [rels(slide.part), xml_of(first)])
    for value in (
        "file:///tmp/x.pptx",
        "http://",
        "h",
        " ",
        0,
        1,
        [],
        ["x"],
        b"b",
        types.SimpleNamespace(),
    ):
        m.attempt(f"assign {value!r}", setattr, link1, "address", value)
        m.attempt(f"after {value!r}", lambda: [rels(slide.part), xml_of(first)])
        m.attempt(f"reset after {value!r}", setattr, link1, "address", None)
        m.attempt(f"reset state {value!r}", lambda: [rels(slide.part), xml_of(first)])
    m.record("link identity", [first.click_action is first.click_action])
    second.click_action.target_slide = prs.slides[0]
    m.record(
        "jump then address",
        [second.click_action.action, second.click_action.hyperlink.address],
    )
    second.click_action.hyperlink.address = None
    m.record("jump cleared by address", [second.click_action.action, rels(slide.part)])
    prs.save(f"{out}/hyperlink-address.pptx")


@scenario
def scn_hyperlink_clears_other_action_kinds(m, out):
    prs = m.root.Presentation(m.fixture(PPTM))
    slide = prs.slides[2]
    shapes = slide.shapes
    for idx, kind in enumerate(KINDS):
        click = shapes[idx].click_action
        before = [click.action, click.hyperlink.address]
        click.hyperlink.address = None
        m.record(
            f"{idx} {kind}",
            [before, click.action, click.hyperlink.address, xml_of(shapes[idx])],
        )
    m.record("rels after", rels(slide.part))
    for idx, kind in enumerate(KINDS):
        click = shapes[idx].click_action
        click.hyperlink.address = f"https://example.com/{idx}"
        m.record(f"{idx} set", [click.action, click.hyperlink.address])
    m.record("rels set", rels(slide.part))
    prs.save(f"{out}/clear-kinds.pptm")


@scenario
def scn_hover_actions(m, out):
    prs = m.root.Presentation(m.fixture(SHAPES))
    slide = prs.slides[0]
    shape = slide.shapes[0]
    action = m.imp("action")
    cnv = c_nv_pr(shape)
    hover = action.ActionSetting(cnv, shape, hover=True)
    m.attempt("hover action", lambda: hover.action)
    m.attempt("hover target_slide", lambda: hover.target_slide)
    m.attempt("hover _hlink", lambda: hover._hlink)
    m.attempt("hover set target_slide", setattr, hover, "target_slide", prs.slides[0])
    m.attempt("hover clear target_slide", setattr, hover, "target_slide", None)
    m.record("xml after refused target", [xml_of(shape), rels(slide.part)])
    link = hover.hyperlink
    m.record(
        "hover object",
        [
            hover._hover,
            link._hover,
            type(link).__name__,
            link.address,
            link is hover.hyperlink,
        ],
    )
    link.address = "https://example.com/hover"
    m.record(
        "hover set",
        [
            link.address,
            link._hlink.tag.rsplit("}", 1)[-1],
            rels(slide.part),
            xml_of(shape),
        ],
    )
    m.record(
        "click untouched",
        [shape.click_action.action, shape.click_action.hyperlink.address],
    )
    set_action(m, shape, "ppaction://hlinkshowjump?jump=nextslide", tag="hlinkHover")
    m.record("hover element", [hlink_facts(link._hlink), link.address, xml_of(shape)])
    link.address = "https://example.com/second"
    link.address = None
    m.record("hover cleared", [xml_of(shape), rels(slide.part)])
    plain = action.ActionSetting(cnv, shape)
    m.record("default hover", plain._hover)
    for hover_value in (None, 0, 1, "x", [], object()):
        built = action.Hyperlink(cnv, shape, hover_value)
        m.record(
            f"hover={type(hover_value).__name__}",
            [built._hover is hover_value, built.address],
        )
        m.attempt(
            f"hover={type(hover_value).__name__} action",
            lambda v=hover_value: action.ActionSetting(cnv, shape, v).action,
        )
    box = slide.shapes.add_textbox(0, 0, 100, 100)
    run = box.text_frame.paragraphs[0].add_run()
    r_pr = run.font._rPr
    on_run = action.ActionSetting(r_pr, run, hover=True)
    m.attempt("run hover action", lambda: on_run.action)
    run_click = action.ActionSetting(r_pr, run)
    m.record("run click", [run_click.action, run_click.hyperlink.address])
    run_click.hyperlink.address = "https://example.com/run"
    m.record(
        "run click set",
        [run_click.action, run_click.hyperlink.address, str(r_pr.xml)],
    )
    on_run_link = action.Hyperlink(r_pr, run, True)
    m.attempt("run hover link", lambda: on_run_link.address)
    m.attempt(
        "run hover link set", setattr, on_run_link, "address", "https://x.example/"
    )
    m.record("run xml after", [str(r_pr.xml), rels(slide.part)])
    prs.save(f"{out}/hover.pptx")


@scenario
def scn_action_classes_and_construction(m, out):
    action = m.imp("action")
    prs = m.root.Presentation(m.fixture(SHAPES))
    shape = prs.slides[0].shapes[0]
    cnv = c_nv_pr(shape)
    for cls in (action.ActionSetting, action.Hyperlink):
        name = cls.__name__
        m.record(
            f"{name} class",
            [
                [k.__name__ for k in cls.__mro__],
                cls.__module__.split(".", 1)[1],
                plain_signature(cls),
                plain_signature(cls.__init__),
                cls.__doc__ is not None,
            ],
        )
        m.record(
            f"{name} members",
            [
                [
                    n
                    for n in (
                        "__init__",
                        "part",
                        "address",
                        "action",
                        "hyperlink",
                        "target_slide",
                    )
                    if hasattr(cls, n)
                ],
                type(getattr(cls, "address", None)).__name__,
                type(getattr(cls, "hyperlink", None)).__name__,
                type(getattr(cls, "action", None)).__name__,
                type(getattr(cls, "target_slide", None)).__name__,
            ],
        )
        m.attempt(f"{name} no args", cls)
        m.attempt(f"{name} one arg", cls, cnv)
        m.attempt(f"{name} too many", cls, cnv, shape, False, 1)
        m.attempt(f"{name} unknown kw", cls, cnv, shape, hovr=True)
        m.attempt(f"{name} dup kw", cls, cnv, shape, xPr=cnv)
        kw_built = None
        try:
            kw_built = cls(xPr=cnv, parent=shape)
        except Exception as exc:  # noqa: BLE001
            m.record(f"{name} kw only", type(exc).__name__)
        if kw_built is not None:
            m.record(
                f"{name} kw only",
                [kw_built._element is cnv, kw_built._hover, kw_built._parent is shape],
            )
        built = cls(cnv, shape)
        m.record(
            f"{name} built",
            [
                built._element is cnv,
                built._hover,
                built._parent is shape,
                built.part is shape.part,
            ],
        )
        m.attempt(f"{name} hash", lambda b=built: hash(b) == hash(b))
        m.attempt(f"{name} eq", lambda b=built, c=cls: b == c(cnv, shape))
        m.attempt(f"{name} no parent part", lambda c=cls: c(cnv, object()).part)
        m.attempt(
            f"{name} xPr None",
            lambda c=cls: (
                c(None, shape).address
                if c is action.Hyperlink
                else c(None, shape).action
            ),
        )
        m.record(f"{name} attr write", [setattr(built, "extra", 1), built.extra])
    sub = type("Sub", (action.ActionSetting,), {})
    m.record(
        "subclass",
        [sub(cnv, shape).action, type(sub(cnv, shape).hyperlink).__name__],
    )


@scenario
def scn_hlink_element_members(m, out):
    oxml = m.imp("oxml")
    urls = [
        None,
        "",
        "ppaction://hlinkshowjump?jump=nextslide",
        "ppaction://hlinkshowjump?jump=firstslide&x=1",
        "ppaction://customshow?id=0&return=true",
        "ppaction://hlinksldjump",
        "ppaction://macro?name=Module1.Hi",
        "ppaction://program",
        "ppaction://",
        "ppaction:/",
        "short",
        "x?",
        "x?a",
        "x?a=b=c",
        "x?a=b&c",
        "x?=",
        "x?&",
        "x?a=1?b=2",
        "ppaction://hlinkshowjump?jump=",
        "ppaction://hlinkshowjump?jump=a=b",
        "ppaction://" + chr(380) + "?" + chr(380) + "=" + chr(243),
        "http://example.com/a?b=c",
        "ppaction://hlinkfile",
        "a" * 11,
        "a" * 12,
        chr(233) * 12,
        "ppaction://x?a=1&a=2",
    ]
    for tag in ("hlinkClick", "hlinkHover"):
        for url in urls:
            attr = "" if url is None else f' action="{url.replace("&", "&amp;")}"'
            el = oxml.parse_xml(f"<a:{tag} {A_NS} {R_NS} r:id='rId9'{attr}/>")
            label = f"{tag} {url!r}"
            m.attempt(f"{label} verb", lambda e=el: e.action_verb)
            m.attempt(f"{label} fields", lambda e=el: e.action_fields)
            m.attempt(
                f"{label} fields type", lambda e=el: type(e.action_fields).__name__
            )
            m.record(f"{label} attrs", [el.get(R_ID), el.get("action")])
    el = oxml.parse_xml(f"<a:hlinkClick {A_NS}/>")
    m.record("bare", [el.action_verb, el.action_fields, el.get(R_ID), el.get("action")])
    m.attempt("assign verb", setattr, el, "action_verb", "x")
    m.attempt("assign fields", setattr, el, "action_fields", {})
    m.attempt("call verb", lambda: el.action_verb())
    el.set("action", "ppaction://hlinksldjump")
    el.set(R_ID, "rId3")
    m.record("assigned", [el.action_verb, el.action_fields, str(el.xml)])
    el.set("action", "ppaction://hlinkshowjump?jump=lastslide")
    m.record("changed", [el.action_verb, el.action_fields])
    m.record("class", [el.tag.rsplit("}", 1)[-1]])
