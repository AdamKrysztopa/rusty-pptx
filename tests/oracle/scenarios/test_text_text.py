"""`pptx.text.text`: TextFrame, _Paragraph, _Run, Font and _Hyperlink, and the text accessors of Shape."""

import inspect
import pathlib

from tests.oracle.fit_kit import DEJAVU
from tests.oracle.harness import scenario
from tests.oracle.text_kit import (
    EMU,
    ODD_VALUES,
    Raises,
    StrSub,
    body,
    fresh,
    parse,
    xml,
)

LS = chr(0x2028)
PS = chr(0x2029)
NONCHAR_1 = chr(0xFFFE)
NONCHAR_2 = chr(0xFFFF)

ESCAPES = [
    "",
    "plain",
    "\x07",
    "\x0b",
    "\n",
    "\t",
    "\r",
    "\x00",
    "\x01\x08",
    "\x0c\x1f",
    "\x7f",
    "a\x0bb\nc",
    "\n\n",
    "\x0b\x0b",
    "a\n",
    "\na",
    "a\r\nb",
    "😀",
    "_x0041_",
    "_x0007_",
    "é" + LS + PS,
    NONCHAR_1,
    NONCHAR_2,
    " ",
    "  lead and trail  ",
    "\x0b\n\x0b",
    StrSub("sub\x07"),
    "x" * 2000,
]


def state(target):
    return xml(target.element)


@scenario
def scn_text_escaping(m, out):
    for n, value in enumerate(ESCAPES):
        label = f"{n} {type(value).__name__} {value[:12]!r}"
        _prs, _slide, box = fresh(m)
        frame = box.text_frame
        m.attempt(f"{label} frame set", setattr, frame, "text", value)
        m.record(f"{label} frame xml", state(box))
        m.attempt(f"{label} frame get", lambda f=frame: f.text)
        m.attempt(f"{label} shape get", lambda b=box: b.text)
        m.attempt(f"{label} paragraphs", lambda f=frame: [p.text for p in f.paragraphs])
        _prs, _slide, box = fresh(m)
        para = box.text_frame.paragraphs[0]
        m.attempt(f"{label} paragraph set", setattr, para, "text", value)
        m.record(f"{label} paragraph xml", state(box))
        m.attempt(f"{label} paragraph get", lambda p=para: p.text)
        _prs, _slide, box = fresh(m)
        run = box.text_frame.paragraphs[0].add_run()
        m.attempt(f"{label} run set", setattr, run, "text", value)
        m.record(f"{label} run xml", state(box))
        m.attempt(f"{label} run get", lambda r=run: r.text)
        _prs, _slide, box = fresh(m)
        m.attempt(f"{label} shape set", setattr, box, "text", value)
        m.record(f"{label} shape xml", state(box))
    for n, value in enumerate(ODD_VALUES + [Raises()]):
        label = f"odd {n} {type(value).__name__}"
        for what in ("frame", "paragraph", "run", "shape"):
            prs, _slide, box = fresh(m)
            box.text_frame.text = "keep\nme"
            target = {
                "frame": box.text_frame,
                "paragraph": box.text_frame.paragraphs[0],
                "run": box.text_frame.paragraphs[0].add_run(),
                "shape": box,
            }[what]
            m.attempt(f"{label} {what} set", setattr, target, "text", value)
            m.record(f"{label} {what} xml", state(box))
    prs, _slide, box = fresh(m)
    box.text_frame.text = "saved\x07\nand\x0bbroken _x0041_ 😀"
    prs.save(f"{out}/escaping.pptx")
    again = m.root.Presentation(f"{out}/escaping.pptx")
    shape = again.slides[0].shapes[0]
    m.record("reopened", [shape.text, shape.text_frame.paragraphs[1].text])


@scenario
def scn_text_getters_on_fixtures(m, out):
    prs = m.root.Presentation(m.fixture("txt-text.pptx"))
    for si, slide in enumerate(prs.slides):
        for shape in slide.shapes:
            if not shape.has_text_frame:
                m.record(f"{si} {shape.name} has_text_frame", shape.has_text_frame)
                continue
            frame = shape.text_frame
            m.record(f"{si} {shape.name} text", [shape.text, frame.text])
            for pi, para in enumerate(frame.paragraphs):
                m.record(
                    f"{si} {shape.name} para {pi}",
                    [para.text, [r.text for r in para.runs]],
                )
    prs2 = m.root.Presentation(m.fixture("txt-text-frame.pptx"))
    for si, slide in enumerate(prs2.slides):
        for shape in slide.shapes:
            frame = shape.text_frame
            m.record(
                f"frame {si} {shape.name}",
                [
                    frame.text,
                    frame.auto_size,
                    frame.word_wrap,
                    frame.vertical_anchor,
                    frame.margin_left,
                    frame.margin_top,
                    frame.margin_right,
                    frame.margin_bottom,
                    len(frame.paragraphs),
                ],
            )
            m.record(f"frame {si} {shape.name} xml", xml(shape.element))


@scenario
def scn_text_frame_properties(m, out):
    util = m.imp("util")
    MSO_AUTO_SIZE = m.imp("enum.text").MSO_AUTO_SIZE
    MSO_VERTICAL_ANCHOR = m.imp("enum.text").MSO_VERTICAL_ANCHOR
    auto_values = list(MSO_AUTO_SIZE) + ODD_VALUES + [3, -2, 0.0]
    for n, value in enumerate(auto_values):
        for start in ("none", "norm", "sp", "no"):
            prs, _slide, box = fresh(m)
            frame = box.text_frame
            if start != "none":
                frame.auto_size = {
                    "norm": MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE,
                    "sp": MSO_AUTO_SIZE.SHAPE_TO_FIT_TEXT,
                    "no": MSO_AUTO_SIZE.NONE,
                }[start]
            label = f"auto {n} {start} {type(value).__name__}"
            m.attempt(label, setattr, frame, "auto_size", value)
            m.attempt(f"{label} get", lambda f=frame: f.auto_size)
            m.record(f"{label} xml", state(box))
    wrap_values = [
        True,
        False,
        None,
        1,
        0,
        1.0,
        0.0,
        "x",
        "",
        [],
        (),
        (True,),
        2,
        object(),
    ]
    for n, value in enumerate(wrap_values):
        for start in (None, True, False):
            prs, _slide, box = fresh(m)
            frame = box.text_frame
            frame.word_wrap = start
            label = f"wrap {n} {start} {type(value).__name__}"
            m.attempt(label, setattr, frame, "word_wrap", value)
            m.attempt(f"{label} get", lambda f=frame: f.word_wrap)
            m.record(f"{label} xml", state(box))
    prs, _slide, box = fresh(m)
    frame = box.text_frame
    for what in ("margin_left", "margin_top", "margin_right", "margin_bottom"):
        m.record(
            f"{what} default",
            [getattr(frame, what), type(getattr(frame, what)).__name__],
        )
        for n, value in enumerate(
            [
                0,
                1,
                -1,
                91440,
                45720,
                util.Pt(3),
                util.Emu(7),
                util.Inches(1),
                2147483647,
                2147483648,
                -2147483648,
                -2147483649,
                1.5,
                True,
                None,
                "1",
                [1],
                10**30,
            ]
        ):
            _prs, _slide, box2 = fresh(m)
            label = f"{what} {n} {type(value).__name__}"
            m.attempt(label, setattr, box2.text_frame, what, value)
            m.attempt(
                f"{label} get",
                lambda f=box2.text_frame, w=what: [
                    getattr(f, w),
                    type(getattr(f, w)).__name__,
                ],
            )
            m.record(f"{label} xml", state(box2))
    anchors = list(MSO_VERTICAL_ANCHOR) + [None, 0, 1, "x", 1.5, True]
    for n, value in enumerate(anchors):
        _prs, _slide, box2 = fresh(m)
        label = f"anchor {n} {type(value).__name__}"
        m.attempt(label, setattr, box2.text_frame, "vertical_anchor", value)
        m.attempt(f"{label} get", lambda f=box2.text_frame: f.vertical_anchor)
        m.record(f"{label} xml", state(box2))
    prs.save(f"{out}/frame-properties.pptx")


@scenario
def scn_text_frame_structure(m, out):
    prs, _slide, box = fresh(m)
    frame = box.text_frame
    m.record("fresh", [frame.text, len(frame.paragraphs), type(frame).__name__])
    m.record(
        "identity",
        [box.text_frame is box.text_frame, frame.paragraphs[0] is frame.paragraphs[0]],
    )
    p2 = frame.add_paragraph()
    p2.text = "second"
    p3 = frame.add_paragraph()
    p3.add_run().text = "third"
    p3.add_line_break()
    p3.add_run().text = "tail"
    m.record("three", [frame.text, [p.text for p in frame.paragraphs], state(box)])
    m.attempt("add_paragraph arg", frame.add_paragraph, 1)
    m.attempt("clear arg", frame.clear, 1)
    m.record("clear", frame.clear())
    m.record("cleared", [frame.text, len(frame.paragraphs), state(box)])
    frame.text = "a\nb\n\nc"
    m.record("split", [frame.text, [p.text for p in frame.paragraphs]])
    tx = body(box)
    tx.clear_content()
    m.record("no paragraphs", [frame.text, frame.paragraphs])
    m.attempt("clear on empty", frame.clear)
    m.record("after empty clear", state(box))
    tx.unclear_content()
    m.record("unclear", [frame.text, len(frame.paragraphs)])
    text_text = m.imp("text.text")
    m.attempt("init none", text_text.TextFrame)
    m.attempt("init one", text_text.TextFrame, tx)
    m.attempt("init three", text_text.TextFrame, tx, box, 1)
    m.attempt(
        "init keyword",
        lambda: type(text_text.TextFrame(txBody=tx, parent=box)).__name__,
    )
    m.attempt("init bad keyword", text_text.TextFrame, txbody=tx, parent=box)
    bare = text_text.TextFrame(tx, None)
    m.attempt("bare part", lambda: bare.part)
    m.attempt("bare text", lambda: bare.text)
    m.record("repr", repr(bare).split(" at ")[0])
    for cls in ("TextFrame", "Font", "_Paragraph", "_Run", "_Hyperlink"):
        c = getattr(text_text, cls)
        m.record(f"signature {cls}", list(inspect.signature(c).parameters))
        m.record(f"mro {cls}", [k.__name__ for k in c.__mro__])
    p = frame.paragraphs[0]
    m.attempt("paragraph part", lambda: p.part is prs.slides[0].part)
    m.attempt("paragraph add_run arg", p.add_run, 1)
    m.attempt("paragraph clear arg", p.clear, 1)
    m.attempt("paragraph add_line_break arg", p.add_line_break, 1)
    prs.save(f"{out}/structure.pptx")


@scenario
def scn_shape_text_frame_access(m, out):
    prs = m.root.Presentation(m.fixture("shp-common-props.pptx"))
    for si, slide in enumerate(prs.slides):
        for idx, shape in enumerate(slide.shapes):
            label = f"{si} {idx} {type(shape).__name__}"
            m.record(f"{label} has_text_frame", shape.has_text_frame)
            m.attempt(
                f"{label} text_frame", lambda s=shape: type(s.text_frame).__name__
            )
            m.attempt(f"{label} text", lambda s=shape: s.text)
            m.attempt(f"{label} set text", setattr, shape, "text", "set\nhere")
            m.record(f"{label} xml", xml(shape.element))
    new = m.root.Presentation()
    slide = new.slides.add_slide(new.slide_layouts[1])
    for ph in [s for s in slide.shapes if s.is_placeholder]:
        m.record(
            f"placeholder {ph.placeholder_format.idx}",
            [ph.has_text_frame, ph.text_frame.text, xml(ph.element)],
        )
        ph.text = "ph text"
    rect = slide.shapes.add_shape(1, 0, 0, EMU, EMU)
    m.record("autoshape", [rect.has_text_frame, rect.text, xml(rect.element)])
    rect.text = "inside"
    m.record("autoshape set", [rect.text, xml(rect.element)])
    group = slide.shapes.add_group_shape()
    m.attempt("group text_frame", lambda: group.text_frame)
    m.attempt("group text", lambda: group.text)
    m.attempt("shape text delete", lambda: delattr(rect, "text"))
    m.attempt("shape set text_frame", setattr, rect, "text_frame", 1)
    new.save(f"{out}/shape-text.pptx")


@scenario
def scn_paragraph_props_all_values(m, out):
    util = m.imp("util")
    PP = m.imp("enum.text").PP_PARAGRAPH_ALIGNMENT
    prs = m.root.Presentation(m.fixture("txt-paragraph-spacing.pptx"))
    for si, slide in enumerate(prs.slides):
        for shape in slide.shapes:
            for pi, para in enumerate(shape.text_frame.paragraphs):
                m.record(
                    f"fixture {si} {pi}",
                    [
                        para.alignment,
                        para.level,
                        para.line_spacing,
                        para.space_before,
                        para.space_after,
                    ],
                )
                m.record(f"fixture {si} {pi} xml", xml(para._element))
    for n, value in enumerate(list(PP) + [None, 0, 1, 2, "x", 1.5, True, [], 10**30]):
        _prs, _slide, box = fresh(m)
        para = box.text_frame.paragraphs[0]
        label = f"alignment {n} {type(value).__name__}"
        m.attempt(label, setattr, para, "alignment", value)
        m.attempt(f"{label} get", lambda p=para: p.alignment)
        m.record(f"{label} xml", state(box))
    for n, value in enumerate(
        [0, 1, 4, 8, 9, -1, 100, 1.0, 1.5, True, False, None, "1", "x", [], 10**30]
    ):
        _prs, _slide, box = fresh(m)
        para = box.text_frame.paragraphs[0]
        label = f"level {n} {type(value).__name__}"
        m.record(f"{label} default", para.level)
        m.attempt(label, setattr, para, "level", value)
        m.attempt(f"{label} get", lambda p=para: [p.level, type(p.level).__name__])
        m.record(f"{label} xml", state(box))
    for what in ("space_before", "space_after"):
        for n, value in enumerate(
            [
                None,
                0,
                1,
                100,
                600,
                -1,
                util.Pt(6),
                util.Emu(100),
                util.Inches(1),
                util.Pt(0),
                1.5,
                True,
                "6",
                [],
                10**30,
                2147483647,
                2147483648,
            ]
        ):
            _prs, _slide, box = fresh(m)
            para = box.text_frame.paragraphs[0]
            label = f"{what} {n} {type(value).__name__}"
            m.record(f"{label} default", [getattr(para, what), state(box)])
            m.attempt(label, setattr, para, what, value)
            m.attempt(
                f"{label} get",
                lambda p=para, w=what: [getattr(p, w), type(getattr(p, w)).__name__],
            )
            m.record(f"{label} xml", state(box))
    _prs, _slide, box = fresh(m)
    para = box.text_frame.paragraphs[0]
    para.alignment = PP.CENTER
    para.level = 3
    para.space_after = util.Pt(4)
    para.line_spacing = 2
    para.font.bold = True
    para.add_run().text = "x"
    m.record("combined", state(box))
    para.clear()
    m.record("cleared keeps pPr", [para.text, state(box), para.clear() is para])
    prs2 = m.root.Presentation()
    s = prs2.slides.add_slide(prs2.slide_layouts[6])
    t = s.shapes.add_textbox(0, 0, EMU, EMU)
    t.text_frame.paragraphs[0].alignment = PP.RIGHT
    t.text_frame.paragraphs[0].text = "saved"
    prs2.save(f"{out}/paragraph-props.pptx")
    again = m.root.Presentation(f"{out}/paragraph-props.pptx")
    m.record("reopened", again.slides[0].shapes[0].text_frame.paragraphs[0].alignment)


@scenario
def scn_line_spacing_lines_vs_length(m, out):
    util = m.imp("util")
    values = [
        None,
        1,
        2,
        1.5,
        0,
        0.0,
        0.5,
        -1,
        10,
        100,
        1000.5,
        True,
        False,
        util.Pt(12),
        util.Pt(20),
        util.Emu(0),
        util.Emu(254000),
        util.Inches(1),
        util.Length(12700),
        util.Centipoints(1000),
        util.Cm(1),
        util.Mm(2),
        10**30,
        2147483647,
        float("nan"),
        float("inf"),
        "1.5",
        "x",
        b"1",
        [1],
        (1,),
        object(),
        1j,
    ]
    for n, value in enumerate(values):
        for start in (None, 1.5, util.Pt(20)):
            _prs, _slide, box = fresh(m)
            para = box.text_frame.paragraphs[0]
            if start is not None:
                para.line_spacing = start
            label = f"ls {n} {type(value).__name__} from {type(start).__name__}"
            m.attempt(label, setattr, para, "line_spacing", value)
            m.attempt(
                f"{label} get",
                lambda p=para: [p.line_spacing, type(p.line_spacing).__name__],
            )
            m.record(f"{label} xml", state(box))
    prs = m.root.Presentation(m.fixture("txt-paragraph-spacing.pptx"))
    paras = prs.slides[2].shapes[0].text_frame.paragraphs
    m.record(
        "fixture",
        [[p.line_spacing, type(p.line_spacing).__name__] for p in paras],
    )
    for si in (0, 1):
        for p in prs.slides[si].shapes[0].text_frame.paragraphs:
            m.record(
                f"spacing {si}",
                [p.space_before, p.space_after, type(p.space_before).__name__],
            )
    prs.save(f"{out}/line-spacing.pptx")


@scenario
def scn_font_props_tristate(m, out):
    util = m.imp("util")
    MSO_UNDERLINE = m.imp("enum.text").MSO_UNDERLINE
    LANG = m.imp("enum.lang").MSO_LANGUAGE_ID
    prs = m.root.Presentation(m.fixture("txt-font-props.pptx"))
    for si, slide in enumerate(prs.slides):
        for shape in slide.shapes:
            for pi, para in enumerate(shape.text_frame.paragraphs):
                for ri, run in enumerate(para.runs):
                    f = run.font
                    m.record(
                        f"fixture {si} {shape.name} {pi} {ri}",
                        [
                            run.text,
                            f.bold,
                            f.italic,
                            f.underline,
                            f.size,
                            f.name,
                            f.language_id,
                        ],
                    )
                m.record(f"fixture {si} {shape.name} {pi} xml", xml(para._element))
    values = [True, False, None, 1, 0, "x", [], 1.5, object()]
    for what in ("bold", "italic"):
        for n, value in enumerate(values + [StrSub("x")]):
            for start in (None, True, False):
                _prs, _slide, box = fresh(m)
                font = box.text_frame.paragraphs[0].add_run().font
                setattr(font, what, start)
                label = f"{what} {n} {start} {type(value).__name__}"
                m.attempt(label, setattr, font, what, value)
                m.attempt(f"{label} get", lambda f=font, w=what: getattr(f, w))
                m.record(f"{label} xml", state(box))
    underlines = list(MSO_UNDERLINE) + values + [-1, 3, 100]
    for n, value in enumerate(underlines):
        _prs, _slide, box = fresh(m)
        font = box.text_frame.paragraphs[0].add_run().font
        label = f"underline {n} {type(value).__name__}"
        m.attempt(label, setattr, font, "underline", value)
        m.attempt(f"{label} get", lambda f=font: f.underline)
        m.record(f"{label} xml", state(box))
    sizes = [
        None,
        0,
        100,
        1200,
        util.Pt(12),
        util.Pt(0),
        util.Pt(400),
        util.Emu(1),
        util.Emu(12700),
        util.Emu(-1),
        1.5,
        12700.5,
        True,
        "12",
        [],
        10**30,
        2147483647 * 100,
        util.Pt(1000),
        util.Pt(1),
    ]
    for n, value in enumerate(sizes):
        _prs, _slide, box = fresh(m)
        font = box.text_frame.paragraphs[0].add_run().font
        label = f"size {n} {type(value).__name__}"
        m.record(f"{label} default", font.size)
        m.attempt(label, setattr, font, "size", value)
        m.attempt(
            f"{label} get",
            lambda f=font: [f.size, type(f.size).__name__, getattr(f.size, "pt", None)],
        )
        m.record(f"{label} xml", state(box))
    names = [None, "Arial", "", " ", "x" * 300, "é😀", 1, True, [], b"x", StrSub("sub")]
    for n, value in enumerate(names):
        for start in (None, "Calibri"):
            _prs, _slide, box = fresh(m)
            font = box.text_frame.paragraphs[0].add_run().font
            if start:
                font.name = start
            label = f"name {n} {start} {type(value).__name__}"
            m.attempt(label, setattr, font, "name", value)
            m.attempt(f"{label} get", lambda f=font: f.name)
            m.record(f"{label} xml", state(box))
    langs = list(LANG)[:6] + [None, LANG.NONE, 0, 1033, "en-US", 1.5, True, [], 12345]
    for n, value in enumerate(langs):
        for start in (None, LANG.FRENCH):
            _prs, _slide, box = fresh(m)
            font = box.text_frame.paragraphs[0].add_run().font
            if start:
                font.language_id = start
            label = f"lang {n} {start} {type(value).__name__}"
            m.attempt(label, setattr, font, "language_id", value)
            m.attempt(f"{label} get", lambda f=font: f.language_id)
            m.record(f"{label} xml", state(box))
    _prs, _slide, box = fresh(m)
    run = box.text_frame.paragraphs[0].add_run()
    run.text = "styled"
    f = run.font
    f.bold = True
    f.size = util.Pt(18)
    f.name = "Verdana"
    f.underline = MSO_UNDERLINE.WAVY_LINE
    f.language_id = LANG.POLISH
    m.record("combined", [state(box), f.size.pt, f.underline])
    m.record(
        "font identity",
        [
            run.font is run.font,
            type(run.font).__name__,
            run.font._rPr is run.font._rPr,
            run.font._element is run.font._rPr,
        ],
    )
    _prs.save(f"{out}/font-props.pptx")


@scenario
def scn_font_color_and_fill(m, out):
    dml = m.imp("enum.dml")
    prs = m.root.Presentation(m.fixture("font-color.pptx"))
    for slide in prs.slides:
        for shape in slide.shapes:
            for run in shape.text_frame.paragraphs[0].runs:
                f = run.font
                m.record(
                    f"fixture {shape.name}",
                    [run.text, f.fill.type, f.fill is f.fill, f.color is f.color],
                )
                m.attempt(
                    f"fixture {shape.name} color",
                    lambda f=f: [
                        f.color.type,
                        str(f.color.rgb)
                        if f.color.type == dml.MSO_COLOR_TYPE.RGB
                        else None,
                    ],
                )
                m.record(f"fixture {shape.name} xml", xml(run._r))
    _prs, _slide, box = fresh(m)
    run = box.text_frame.paragraphs[0].add_run()
    f = run.font
    m.record("fill before", [f.fill.type, state(box)])
    f.fill.solid()
    f.fill.fore_color.rgb = m.imp("dml.color").RGBColor(1, 2, 3)
    m.record("solid", [f.fill.type == dml.MSO_FILL.SOLID, state(box)])
    p = box.text_frame.paragraphs[0]
    pf = p.font
    m.record("paragraph font", [pf.color.type, state(box)])
    pf.color.theme_color = dml.MSO_THEME_COLOR.ACCENT_1
    m.record("paragraph font theme", state(box))
    f2 = box.text_frame.paragraphs[0].add_run().font
    f2.fill.background()
    m.record("no fill", [f2.fill.type, state(box)])
    m.attempt("color after no fill", lambda: f2.color.type)
    m.record("after color", state(box))
    _prs.save(f"{out}/font-color.pptx")


@scenario
def scn_run_hyperlink_create_change_clear_shared_rel(m, out):
    _prs, slide, box = fresh(m)
    para = box.text_frame.paragraphs[0]
    r1 = para.add_run()
    r1.text = "one"
    r2 = para.add_run()
    r2.text = "two"
    r3 = para.add_run()
    r3.text = "three"

    def rels():
        return sorted(
            (
                rid,
                rel.reltype.rsplit("/", 1)[-1],
                rel.is_external,
                rel.target_ref if rel.is_external else None,
            )
            for rid, rel in slide.part.rels.items()
        )

    m.record(
        "before",
        [
            r1.hyperlink.address,
            r1.hyperlink is r1.hyperlink,
            type(r1.hyperlink).__name__,
            rels(),
        ],
    )
    m.record("xml before", state(box))
    r1.hyperlink.address = "https://example.com/a"
    m.record("created", [r1.hyperlink.address, rels(), state(box)])
    r2.hyperlink.address = "https://example.com/a"
    m.record("shared", [r2.hyperlink.address, rels(), state(box)])
    r3.hyperlink.address = "mailto:someone@example.com"
    m.record("third", [r3.hyperlink.address, rels()])
    r1.hyperlink.address = "https://example.com/b"
    m.record(
        "changed", [r1.hyperlink.address, r2.hyperlink.address, rels(), state(box)]
    )
    r2.hyperlink.address = None
    m.record("cleared one of two", [r2.hyperlink.address, rels(), state(box)])
    r1.hyperlink.address = ""
    m.record("cleared with empty", [r1.hyperlink.address, rels(), state(box)])
    r1.hyperlink.address = None
    m.record("clear again", [r1.hyperlink.address, rels()])
    r1.hyperlink.address = "https://example.com/a"
    r1.hyperlink.address = "https://example.com/a"
    m.record("set twice", [rels(), state(box)])
    for n, value in enumerate(
        [
            None,
            "",
            0,
            1,
            True,
            [],
            "x",
            "file:///tmp/a b.txt",
            "https://e.com/é?x=1&y=2",
            b"x",
            object(),
            1.5,
            "a" * 3000,
        ]
    ):
        _prs, sl, bx = fresh(m)
        run = bx.text_frame.paragraphs[0].add_run()
        label = f"address {n} {type(value).__name__}"
        m.attempt(label, setattr, run.hyperlink, "address", value)
        m.attempt(f"{label} get", lambda r=run: r.hyperlink.address)
        m.record(f"{label} xml", state(bx))
        m.record(
            f"{label} rels",
            sorted((k, v.is_external) for k, v in sl.part.rels.items()),
        )
    fixture = m.root.Presentation(m.fixture("txt-font-props.pptx"))
    for si, sl in enumerate(fixture.slides):
        for shape in sl.shapes:
            for run in shape.text_frame.paragraphs[0].runs:
                m.record(
                    f"fixture {si} {shape.name}", [run.text, run.hyperlink.address]
                )
    ext = m.root.Presentation(m.fixture("ext-rels.pptx"))
    for si, sl in enumerate(ext.slides):
        for shape in sl.shapes:
            if shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    for run in p.runs:
                        m.attempt(
                            f"ext {si} {shape.name} {run.text!r}",
                            lambda r=run: r.hyperlink.address,
                        )
    shared = m.root.Presentation()
    s = shared.slides.add_slide(shared.slide_layouts[6])
    tb = s.shapes.add_textbox(0, 0, EMU, EMU)
    runs = []
    for i in range(3):
        r = tb.text_frame.paragraphs[0].add_run()
        r.text = f"link{i}"
        r.hyperlink.address = "https://example.com/shared"
        runs.append(r)
    runs[0].hyperlink.address = None
    shared.save(f"{out}/hyperlinks.pptx")
    again = m.root.Presentation(f"{out}/hyperlinks.pptx")
    sl = again.slides[0]
    m.record(
        "reopened",
        [
            [r.hyperlink.address for r in sl.shapes[0].text_frame.paragraphs[0].runs],
            sorted(
                (k, v.is_external, v.target_ref)
                for k, v in sl.part.rels.items()
                if v.is_external
            ),
        ],
    )
    hl = m.imp("text.text")._Hyperlink
    rpr = runs[1].font._rPr
    link = hl(rpr, runs[1])
    m.record("direct", [link.address, link._hlinkClick is None])
    m.attempt("init arg", hl, 1)
    m.attempt("init no parent", hl, rpr)
    m.attempt(
        "remove none",
        lambda: hl(runs[0].font._rPr, runs[0])._remove_hlinkClick(),
    )
    bare = hl(rpr, None)
    m.attempt("bare address", lambda: bare.address)
    m.attempt("bare set", setattr, bare, "address", "https://x.example")
    _prs, _slide, box = fresh(m)
    run = box.text_frame.paragraphs[0].add_run()
    m.record(
        "run members",
        [
            hasattr(run, "_r"),
            run._r is run._r,
            type(run._r).__name__ if False else None,
        ],
    )
    m.attempt("run hyperlink set", setattr, run, "hyperlink", 1)
    m.attempt("run init", m.imp("text.text")._Run, 1)


@scenario
def scn_inherited_formatting_reads(m, out):
    prs = m.root.Presentation(m.fixture("ph-inherit-props.pptx"))
    for si, slide in enumerate(prs.slides):
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            label = f"{si} {shape.name}"
            before = xml(shape.element)
            frame = shape.text_frame
            m.record(
                f"{label} frame",
                [
                    frame.text,
                    frame.auto_size,
                    frame.word_wrap,
                    frame.vertical_anchor,
                    frame.margin_left,
                ],
            )
            for pi, p in enumerate(frame.paragraphs):
                m.record(
                    f"{label} para {pi}",
                    [
                        p.alignment,
                        p.level,
                        p.line_spacing,
                        p.space_before,
                        p.space_after,
                    ],
                )
                f = p.font
                m.record(
                    f"{label} para {pi} font",
                    [f.bold, f.italic, f.size, f.name, f.underline, f.language_id],
                )
                for ri, r in enumerate(p.runs):
                    rf = r.font
                    m.record(
                        f"{label} run {pi} {ri}",
                        [
                            r.text,
                            rf.bold,
                            rf.italic,
                            rf.size,
                            rf.name,
                            rf.underline,
                            rf.language_id,
                            r.hyperlink.address,
                        ],
                    )
            m.record(
                f"{label} xml changed",
                [before == xml(shape.element), xml(shape.element)],
            )
    prs2 = m.root.Presentation(m.fixture("txt-font-typeface.pptx"))
    for shape in prs2.slides[0].shapes:
        for p in shape.text_frame.paragraphs:
            m.record(
                f"typeface {shape.name}", [p.font.name, [r.font.name for r in p.runs]]
            )
            m.record(f"typeface {shape.name} xml", xml(p._element))
    prs3 = m.root.Presentation(m.fixture("ph-unpopulated-placeholders.pptx"))
    for shape in prs3.slides[0].shapes:
        if shape.has_text_frame:
            m.record(f"unpopulated {shape.name}", [shape.text, xml(shape.element)])
    prs3.save(f"{out}/inherit.pptx")


def _pair(m):
    prs = m.root.Presentation()
    slides = [prs.slides.add_slide(prs.slide_layouts[6]) for _ in range(2)]
    boxes = [s.shapes.add_textbox(0, 0, EMU, EMU) for s in slides]
    boxes[0].text_frame.text = "x\ny"
    boxes[1].text_frame.text = "z"
    return prs, boxes


def _texts(box):
    return [[r.text for r in p.runs] for p in box.text_frame.paragraphs]


@scenario
def scn_run_and_paragraph_follow_a_cross_part_move(m, out):
    import gc

    for keep in (True, False):
        tag = "kept" if keep else "dropped"
        # a run proxy that never asked for its element, then its a:r moves to another slide
        _prs, (src, dst) = _pair(m)
        lead = src.text_frame.paragraphs[0]
        run = lead.runs[0]
        r_el = src.element.xpath("p:txBody/a:p/a:r")[0]
        dst.element.xpath("p:txBody/a:p")[0].append(r_el)
        if not keep:
            del r_el
            gc.collect()
        m.attempt(f"{tag} run text", lambda r=run: r.text)
        m.attempt(f"{tag} run element text", lambda r=run: r._r.text)
        m.attempt(f"{tag} source runs", lambda p=lead: [r.text for r in p.runs])
        m.record(f"{tag} destination", _texts(dst))
        m.attempt(
            f"{tag} destination elements",
            lambda b=dst: [r._r.text for r in b.text_frame.paragraphs[0].runs],
        )
        m.attempt(f"{tag} run write", setattr, run, "text", "v")
        m.record(f"{tag} destination after write", [_texts(dst), xml(dst.element)])
        m.attempt(f"{tag} run font", lambda r=run: r.font.bold)
        # a paragraph proxy, its a:p moves to the other text body
        _prs, (src, dst) = _pair(m)
        para = src.text_frame.paragraphs[1]
        p_el = src.element.xpath("p:txBody/a:p")[1]
        dst.element.xpath("p:txBody")[0].append(p_el)
        if not keep:
            del p_el
            gc.collect()
        m.attempt(f"{tag} paragraph text", lambda p=para: p.text)
        m.attempt(f"{tag} paragraph runs", lambda p=para: [r.text for r in p.runs])
        m.attempt(
            f"{tag} paragraph element", lambda p=para: p._p.tag.rsplit("}", 1)[-1]
        )
        m.record(f"{tag} destination paragraphs", _texts(dst))
        m.attempt(f"{tag} paragraph write", setattr, para, "text", "w")
        m.record(f"{tag} destination after paragraph write", xml(dst.element))
        # a move into another presentation
        other = m.root.Presentation()
        slide = other.slides.add_slide(other.slide_layouts[6])
        foreign = slide.shapes.add_textbox(0, 0, EMU, EMU)
        _prs, (src, _dst) = _pair(m)
        run = src.text_frame.paragraphs[0].runs[0]
        r_el = src.element.xpath("p:txBody/a:p/a:r")[0]
        foreign.element.xpath("p:txBody/a:p")[0].append(r_el)
        if not keep:
            del r_el
            gc.collect()
        m.attempt(f"{tag} foreign run text", lambda r=run: r.text)
        m.attempt(f"{tag} foreign run element", lambda r=run: r._r.text)
        m.record(f"{tag} foreign destination", _texts(foreign))
        other.save(f"{out}/moved-{tag}.pptx")


@scenario
def scn_lean_proxies_survive_adoption_and_collection(m, out):
    import gc
    import itertools

    for kind, foreign, materialized, release, twice in itertools.product(
        ("run", "paragraph"), (False, True), (False, True), (False, True), (False, True)
    ):
        label = f"{kind} foreign={foreign} materialized={materialized} release={release} twice={twice}"
        prs, (src, _unused) = _pair(m)
        paragraph = src.text_frame.paragraphs[0]
        held = paragraph.runs[0] if kind == "run" else paragraph
        if materialized:
            _element = held._r if kind == "run" else held._p
            del _element
        moving = "p:txBody/a:p/a:r" if kind == "run" else "p:txBody/a:p"
        target = "p:txBody/a:p" if kind == "run" else "p:txBody"
        other = m.root.Presentation() if foreign else prs
        slide = other.slides.add_slide(other.slide_layouts[6])
        dst = slide.shapes.add_textbox(0, 0, EMU, EMU)
        dst.element.xpath(target)[0].append(src.element.xpath(moving)[0])
        if twice:
            last_prs = m.root.Presentation() if foreign else prs
            last = last_prs.slides.add_slide(
                last_prs.slide_layouts[6]
            ).shapes.add_textbox(0, 0, EMU, EMU)
            last.element.xpath(target)[0].append(dst.element.xpath(moving)[-1])
            del dst, other
            dst, other = last, last_prs
            del last, last_prs
        if release:
            del dst, other, slide
            gc.collect()
        m.attempt(f"{label} text", lambda h=held: h.text)
        m.attempt(
            f"{label} element",
            lambda h=held, k=kind: (h._r if k == "run" else h._p).tag.rsplit("}", 1)[
                -1
            ],
        )
        m.attempt(f"{label} write", setattr, held, "text", "updated")
        m.attempt(f"{label} text after", lambda h=held: h.text)
        if kind == "paragraph":
            m.attempt(f"{label} runs", lambda h=held: [r.text for r in h.runs])


LONG = "Hello brave new world of text fitting, with words"


def fit_box(m, text=LONG, width=2 * EMU, height=EMU):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide.shapes.add_textbox(0, 0, width, height)
    box.text_frame.text = text
    return prs, box


@scenario
def scn_fit_text_applies(m, out):
    util = m.imp("util")
    calls = [
        ("positional", ("DejaVu Sans", 20, False, False, DEJAVU), {}),
        ("keywords", (), {"font_file": DEJAVU, "bold": True, "italic": True}),
        ("defaults", (), {"font_file": DEJAVU}),
        ("no family", (None, 20, False, False, DEJAVU), {}),
        ("no italic", ("DejaVu Sans", 20, False, None, DEJAVU), {}),
        ("no bold", ("DejaVu Sans", 20, None, False, DEJAVU), {}),
        ("string size", ("A", "12", False, False, DEJAVU), {}),
        ("float size", ("A", 12.7, False, False, DEJAVU), {}),
        ("true size", ("A", True, False, False, DEJAVU), {}),
        ("string subclass", (StrSub("S"), 11, False, False, StrSub(DEJAVU)), {}),
        ("bytes path", ("A", 14, False, False, DEJAVU.encode()), {}),
        ("path", ("A", 96, False, False, pathlib.Path(DEJAVU)), {}),
    ]
    for label, args, kwargs in calls:
        prs, box = fit_box(m, "first paragraph\x0bbroken\nsecond " + LONG)
        frame = box.text_frame
        m.attempt(label, frame.fit_text, *args, **kwargs)
        m.record(
            f"{label} result",
            [
                frame.auto_size,
                frame.word_wrap,
                [[r.font.size, r.font.name] for p in frame.paragraphs for r in p.runs],
            ],
        )
        m.record(f"{label} xml", state(box))
        prs.save(f"{out}/fit-{label.replace(' ', '-')}.pptx")
    again = m.root.Presentation(f"{out}/fit-positional.pptx")
    m.record("reopened", xml(again.slides[0].shapes[0].element))
    for margin in (0, util.Inches(0.4), util.Inches(-0.2)):
        for side in ("left", "right", "top", "bottom"):
            prs, box = fit_box(m)
            setattr(box.text_frame, f"margin_{side}", margin)
            m.attempt(
                f"margin {side} {margin}",
                box.text_frame.fit_text,
                font_file=DEJAVU,
                max_size=60,
            )
            m.record(f"margin {side} {margin} xml", state(box))
    prs, box = fit_box(m)
    frame = box.text_frame
    frame.fit_text(font_file=DEJAVU)
    frame.fit_text(font_family="Again", max_size=9, font_file=DEJAVU)
    m.record("twice", state(box))
    prs.save(f"{out}/fit-twice.pptx")
    prs, box = fit_box(m)
    paragraph = box.text_frame.paragraphs[0]
    paragraph._p.append(
        parse(m, '<a:fld {ns} id="{B}" type="slidenum"><a:t>7</a:t></a:fld>')
    )
    paragraph.add_line_break()
    m.attempt("field", box.text_frame.fit_text, font_file=DEJAVU)
    m.record("field xml", state(box))
    prs.save(f"{out}/fit-field.pptx")


@scenario
def scn_fit_text_placeholder_extents(m, out):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    for n, shape in enumerate(slide.placeholders):
        shape.text_frame.text = LONG
        m.attempt(
            f"inherited {n}",
            shape.text_frame.fit_text,
            font_file=DEJAVU,
            max_size=60,
        )
        m.record(f"inherited {n} xml", xml(shape.element))
    prs.save(f"{out}/fit-placeholder.pptx")
    table = slide.shapes.add_table(1, 1, 0, 0, EMU, EMU).table
    cell = table.cell(0, 0)
    cell.text = LONG
    m.attempt("cell", cell.text_frame.fit_text, font_file=DEJAVU)
    m.record("cell xml", xml(cell._tc))


@scenario
def scn_fit_text_noop_empty(m, out):
    for label, args in (
        ("defaults", ()),
        ("nonsense", (["x"], None, "yes", 5, 12)),
    ):
        prs, box = fit_box(m, "")
        m.attempt(label, box.text_frame.fit_text, *args)
        m.record(f"{label} xml", state(box))
    prs, box = fit_box(m, "")
    box.text_frame.fit_text()
    prs.save(f"{out}/fit-empty.pptx")


@scenario
def scn_fit_text_partial_state(m, out):
    util = m.imp("util")
    cases = [
        ("blank", "   ", {"font_file": DEJAVU}),
        ("line break only", "\x0b", {"font_file": DEJAVU}),
        ("missing family", LONG, {"font_family": "NoSuchFamilyXYZ"}),
        ("unhashable family", LONG, {"font_family": ["x"]}),
        ("size zero", LONG, {"max_size": 0, "font_file": DEJAVU}),
        ("size negative", LONG, {"max_size": -5, "font_file": DEJAVU}),
        ("size huge", LONG, {"max_size": 10**30, "font_file": DEJAVU}),
        ("size none", LONG, {"max_size": None, "font_file": DEJAVU}),
        (
            "too wide",
            " ".join(["incomprehensibilities" * 3] * 4),
            {"font_file": DEJAVU},
        ),
        ("missing file", LONG, {"font_file": "/nowhere/zz-no-such.ttf"}),
        ("bad file", LONG, {"font_file": object()}),
        (
            "bold yes",
            LONG,
            {
                "font_family": "DejaVu Sans",
                "max_size": 20,
                "bold": "yes",
                "font_file": DEJAVU,
            },
        ),
        ("italic yes", LONG, {"italic": "yes", "font_file": DEJAVU}),
        ("family int", LONG, {"font_family": 42, "max_size": 20, "font_file": DEJAVU}),
        ("size too large for sz", "a", {"max_size": 4001, "font_file": DEJAVU}),
    ]
    for label, text, kwargs in cases:
        _prs, box = fit_box(m, text + "\nsecond")
        if label == "blank":
            box.text_frame.text = text
        if label == "size too large for sz":
            box.width = box.height = util.Inches(1000)
        m.attempt(label, box.text_frame.fit_text, **kwargs)
        m.record(f"{label} xml", state(box))
    _prs, box = fit_box(m, height=10)
    m.attempt("no height", box.text_frame.fit_text, font_file=DEJAVU)
    m.record("no height xml", state(box))


@scenario
def scn_fit_text_signature_errors(m, out):
    frame_class = m.imp("text.text").TextFrame
    m.record("signature", str(inspect.signature(frame_class.fit_text)))
    m.record("doc", frame_class.fit_text.__doc__)
    _prs, box = fit_box(m)
    frame = box.text_frame
    m.attempt("too many", frame.fit_text, 1, 2, 3, 4, 5, 6)
    m.attempt("unknown", lambda: frame.fit_text(size=3))
    m.attempt("twice", lambda: frame.fit_text("a", font_family="b"))
    m.attempt("no instance", frame_class.fit_text)
    m.record("xml", state(box))


@scenario
def scn_fit_text_reads_through_python(m, out):
    """What `fit_text` looks up on the way: the module's names and the frame's members."""
    module = m.imp("text.text")
    log: list = []

    class Parent:
        def __init__(self, shape):
            self.shape = shape

        @property
        def width(self):
            log.append("width")
            return self.shape.width

        @property
        def height(self):
            log.append("height")
            return self.shape.height

        @property
        def part(self):
            return self.shape.part

    def logged(name):
        base = getattr(module.TextFrame, name)

        def get(self):
            log.append(f"get {name}")
            return base.__get__(self)

        def put(self, value):
            log.append(f"set {name} {value!r}")
            base.__set__(self, value)

        return property(get, put if base.fset else None)

    names = (
        "text",
        "margin_left",
        "margin_right",
        "margin_top",
        "margin_bottom",
        "auto_size",
        "word_wrap",
    )
    Logged = type("Logged", (module.TextFrame,), {n: logged(n) for n in names})
    _prs, box = fit_box(m)
    frame = Logged(box.text_frame._txBody, Parent(box))
    m.attempt("logged", frame.fit_text, font_file=DEJAVU)
    m.record("order", log)

    class Finder:
        @classmethod
        def find(cls, *args):
            log.append(["find", list(args)])
            return DEJAVU

    class Fitter:
        @classmethod
        def best_fit_font_size(cls, text, extents, max_size, font_file):
            log.append(
                ["fit", text, list(extents), type(extents[0]).__name__, max_size]
            )
            return 7

    for name, replacement, kwargs in (
        ("FontFiles", Finder, {}),
        ("FontFiles", Finder, {"font_family": "F", "bold": 1, "italic": 0}),
        ("FontFiles", Finder, {"font_file": ""}),
        ("TextFitter", Fitter, {"font_file": "unused", "max_size": "as given"}),
    ):
        log.clear()
        real = getattr(module, name)
        _prs, box = fit_box(m)
        setattr(module, name, replacement)
        try:
            m.attempt(f"{name} {kwargs}", box.text_frame.fit_text, **kwargs)
        finally:
            setattr(module, name, real)
        m.record(f"{name} {kwargs} saw", log)
        m.record(f"{name} {kwargs} xml", state(box))
    for label, parent in (
        ("no width", {"height": 1}),
        ("width none", {"width": None, "height": 1}),
        ("floats", {"width": 1.5e6, "height": 9e5}),
        ("height missing", {"width": 10**6}),
    ):
        _prs, box = fit_box(m)
        frame = box.text_frame
        frame._parent = type("Extents", (), parent)()
        m.attempt(label, frame.fit_text, font_file=DEJAVU)
        m.record(f"{label} xml", state(box))


@scenario
def scn_fit_text_replaced_element_methods(m, out):
    """A method assigned on an element object is the one `fit_text` calls."""
    log: list = []
    _prs, box = fit_box(m, "one\ntwo")
    paragraphs = [p._p for p in box.text_frame.paragraphs]
    runs = [box.text_frame.paragraphs[n].runs[0]._r for n in (0, 1)]

    stand_ins: list = []

    def replaced(label, element, name):
        def method():
            log.append(label)
            stand_ins.append(parse(m, "<a:rPr {ns}/>"))
            return stand_ins[-1]

        setattr(element, name, method)

    replaced("run 1", runs[0], "get_or_add_rPr")
    replaced("end 2", paragraphs[1], "get_or_add_endParaRPr")
    m.attempt("replaced", box.text_frame.fit_text, font_file=DEJAVU, max_size=12)
    m.record("called", log)
    m.record("stand-ins", [xml(element) for element in stand_ins])
    m.record("xml", state(box))
