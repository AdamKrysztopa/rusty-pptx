"""Text setter parity controls and the remaining DIV-097 text and introspection differences."""

from __future__ import annotations

import subprocess
import sys
from importlib import import_module
from types import SimpleNamespace

import pptx
import pytest
import rusty_pptx

BAD = chr(0xD800)
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
SPACING_CHILDREN = '<a:spcPct val="125000"/><a:spcPts val="1000"/>'


def textbox(lib):
    slide = lib.Presentation().slides.add_slide(lib.Presentation().slide_layouts[6])
    return slide.shapes.add_textbox(0, 0, 914400, 914400)


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_missing_text_length_raises_before_reading_any_margin(monkeypatch, library):
    module = import_module(f"{library.__name__}.text.text")
    frame = textbox(library).text_frame
    reads = []
    monkeypatch.setattr(
        module.TextFrame, "margin_left", property(lambda self: reads.append("margin"))
    )
    monkeypatch.delattr(module, "Length")
    with pytest.raises(NameError, match="name 'Length' is not defined"):
        _ = frame._extents
    assert reads == []


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
@pytest.mark.parametrize("member", ["size", "language_id"])
def test_font_setters_evaluate_the_value_before_reading_run_properties(
    monkeypatch, library, member
):
    module = import_module(f"{library.__name__}.text.text")
    reads = []

    class Font(module.Font):
        def __getattribute__(self, name):
            if name == "_rPr":
                reads.append("properties")
            return super().__getattribute__(name)

    class Language:
        def __eq__(self, other):
            reads.append("convert")
            return other is module.MSO_LANGUAGE_ID.NONE

    def emu(value):
        assert value == 25400
        reads.append("convert")
        return SimpleNamespace(centipoints=200)

    monkeypatch.setattr(module, "Emu", emu)
    rpr = SimpleNamespace(sz=None, lang="en-US")
    font = Font(rpr)
    setattr(font, member, 25400 if member == "size" else Language())
    assert reads == ["convert", "properties"]
    assert (rpr.sz, rpr.lang) == ((200, "en-US") if member == "size" else (None, None))


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_hyperlink_resolves_the_target_method_before_reading_the_relationship(library):
    module = import_module(f"{library.__name__}.text.text")
    reads = []

    class Part:
        @property
        def target_ref(self):
            reads.append("lookup")
            return lambda rid: f"https://example.com/{rid}"

    class Link(module._Hyperlink):
        @property
        def _hlinkClick(self):
            reads.append("link")
            return SimpleNamespace(rId="rId3")

    link = Link(None, SimpleNamespace(part=Part()))
    assert link.address == "https://example.com/rId3"
    assert reads == ["link", "lookup", "link"]


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_text_frame_clear_reads_the_body_for_each_removal_and_calls_paragraph_clear(
    library,
):
    module = import_module(f"{library.__name__}.text.text")
    reads = []

    class Frame(module.TextFrame):
        def __getattribute__(self, name):
            if name == "_txBody":
                reads.append("body")
            return super().__getattribute__(name)

        @property
        def paragraphs(self):
            reads.append("paragraphs")
            return [SimpleNamespace(clear=lambda: reads.append("clear"))]

    body = SimpleNamespace(p_lst=[1, 2, 3], remove=reads.append)
    Frame(body, None).clear()
    assert reads == ["body", "body", 2, "body", 3, "paragraphs", "clear"]


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_paragraph_text_replacement_calls_the_overridden_clear(library):
    module = import_module(f"{library.__name__}.text.text")
    calls = []

    class Paragraph(module._Paragraph):
        def clear(self):
            calls.append("clear")

    element = SimpleNamespace(content_children=[], append_text=calls.append)
    paragraph = Paragraph(element, None)
    paragraph.text = "replacement"
    assert calls == ["clear", "replacement"]


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_paragraph_clear_reads_the_element_for_each_removal(library):
    module = import_module(f"{library.__name__}.text.text")
    reads = []

    class Paragraph(module._Paragraph):
        def __getattribute__(self, name):
            if name == "_element":
                reads.append("element")
            return super().__getattribute__(name)

    element = SimpleNamespace(content_children=[1, 2], remove=reads.append)
    paragraph = Paragraph(element, None)
    assert paragraph.clear() is paragraph
    assert reads == ["element", "element", 1, "element", 2]


class Counted:
    str_calls = 0
    repr_calls = 0

    def __repr__(self):
        Counted.repr_calls += 1
        return "Counted()"

    def __str__(self):
        Counted.str_calls += 1
        return "Counted"


SETTERS = {
    "bold": lambda tb: setattr(tb.text_frame.paragraphs[0].font, "bold", Counted()),
    "underline": lambda tb: setattr(
        tb.text_frame.paragraphs[0].font, "underline", Counted()
    ),
    "name": lambda tb: setattr(tb.text_frame.paragraphs[0].font, "name", Counted()),
    "language_id": lambda tb: setattr(
        tb.text_frame.paragraphs[0].font, "language_id", Counted()
    ),
    "alignment": lambda tb: setattr(
        tb.text_frame.paragraphs[0], "alignment", Counted()
    ),
    "level": lambda tb: setattr(tb.text_frame.paragraphs[0], "level", Counted()),
    "line_spacing": lambda tb: setattr(
        tb.text_frame.paragraphs[0], "line_spacing", Counted()
    ),
    "margin_left": lambda tb: setattr(tb.text_frame, "margin_left", Counted()),
    "vertical_anchor": lambda tb: setattr(tb.text_frame, "vertical_anchor", Counted()),
}


def counts(lib, setter):
    Counted.str_calls = Counted.repr_calls = 0
    try:
        setter(textbox(lib))
    except (TypeError, ValueError):
        pass
    else:
        raise AssertionError("the value was accepted")
    return Counted.str_calls, Counted.repr_calls


def test_a_rejected_text_setter_value_has_its_str_and_repr_taken_where_upstream_takes_them():
    for name, setter in SETTERS.items():
        assert counts(rusty_pptx, setter) == counts(pptx, setter), name


def frame_split(lib, case):
    frame = textbox(lib).text_frame
    frame.text = "old\nold2"
    events = []
    sentinel = RuntimeError(f"{case} raised")

    def record(event):
        events.append((event, tuple(p.text for p in frame.paragraphs)))

    class SplitsItsOwnWay(str):
        def split(self, sep):
            record(sep)
            return ["X", "Y"]

    class SplitLookup:
        @property
        def split(self):
            record("lookup")
            raise sentinel

    class Lines:
        def __init__(self, iterator):
            self.iterator = iterator

        def __iter__(self):
            return self.iterator

        def __del__(self):
            record("iterable freed")

    class Duck:
        def split(self, sep):
            record(sep)
            if case == "split-error":
                frame.add_paragraph().text = "added by split"
                raise sentinel
            if case == "iterable-lifetime":
                return Lines(self.lines())
            return self.lines()

        def lines(self):
            record("first next")
            yield "first\vline"
            record("second next")
            if case == "iterator-error":
                raise sentinel
            yield "second\nline"

    if case == "subclass":
        frame.text = SplitsItsOwnWay("ignored\nvalue")
    elif case in ("duck", "iterable-lifetime"):
        frame.text = Duck()
    else:
        with pytest.raises(RuntimeError) as error:
            frame.text = SplitLookup() if case == "lookup-error" else Duck()
        assert error.value is sentinel
    return events, frame._txBody.xml


def assert_frame_split_parity(case):
    upstream = frame_split(pptx, case)
    # Old paragraphs are gone before split lookup or call.
    assert upstream[0][0][1] == ()
    if case in ("duck", "iterator-error"):
        assert upstream[0] == [
            ("\n", ()),
            ("first next", ()),
            ("second next", ("first\vline",)),
        ]
    if case == "iterable-lifetime":
        assert upstream[0][1:3] == [("iterable freed", ()), ("first next", ())]
    assert frame_split(rusty_pptx, case) == upstream


@pytest.mark.parametrize(
    "case",
    [
        "subclass",
        "duck",
        "lookup-error",
        "split-error",
        "iterator-error",
        "iterable-lifetime",
    ],
)
def test_text_frame_split_dispatches_and_keeps_incremental_xml(case):
    # The callbacks reenter the same document. Bound a lock regression.
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from tests.test_t21_divergences import assert_frame_split_parity; "
                "import sys; assert_frame_split_parity(sys.argv[1])"
            ),
            case,
        ],
        check=True,
        timeout=15,
    )


def frame_split_reentry(lib, callback, limit):
    frame = textbox(lib).text_frame
    visits = 0
    max_visits = 24 if limit is None else 64

    def reenter(value):
        nonlocal visits
        visits += 1
        if visits < max_visits:
            frame.text = value

    class Text:
        def split(self, sep):
            if callback == "split":
                reenter(self)
                return ()
            return self

        def __iter__(self):
            if callback == "iter":
                reenter(self)
                return iter(())
            return self

        def __next__(self):
            reenter(self)
            raise StopIteration

    original_limit = sys.getrecursionlimit()
    if limit is not None:
        sys.setrecursionlimit(limit)
    try:
        frame.text = Text()
    except RecursionError:
        outcome = "RecursionError"
    else:
        outcome = "returned"
    finally:
        sys.setrecursionlimit(original_limit)
    return outcome, visits


@pytest.mark.parametrize("limit", [None, 64, 65, 66])
@pytest.mark.parametrize("callback", ["split", "iter", "next"])
def test_text_frame_split_callback_recursion_matches_upstream(callback, limit):
    program = (
        "import sys; from importlib import import_module; "
        "from tests.test_t21_divergences import frame_split_reentry; "
        "limit = None if sys.argv[3] == 'None' else int(sys.argv[3]); "
        "outcome, visits = frame_split_reentry(import_module(sys.argv[1]), sys.argv[2], limit); "
        "print(outcome, visits)"
    )
    results = []
    for library in ("pptx", "rusty_pptx"):
        process = subprocess.run(
            [sys.executable, "-c", program, library, callback, str(limit)],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        results.append(process.stdout.split())
    upstream, candidate = results
    if limit is None:
        assert upstream == ["returned", "24"]
    else:
        assert upstream[0] == "RecursionError"
        assert 0 < int(upstream[1]) < 64
    assert candidate == upstream


def surrogate_assignment(lib, target, value):
    box = textbox(lib)
    box.text = "old\nold2"
    frame = box.text_frame
    paragraph = frame.paragraphs[0]
    proxy = {
        "paragraph": paragraph,
        "frame": frame,
        "shape": box,
        "run": paragraph.runs[0],
    }[target]
    with pytest.raises(UnicodeEncodeError) as raised:
        proxy.text = value
    error = raised.value
    state = [(p.text, [r.text for r in p.runs]) for p in frame.paragraphs]
    return (error.encoding, error.object, error.start, error.end, error.reason), state


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
@pytest.mark.parametrize(
    ("value", "state"),
    [(BAD, ("", [""])), ("ok\n" + BAD, ("ok\v", ["ok", ""]))],
)
def test_div_097_a_lone_surrogate_leaves_no_empty_run_behind(library, value, state):
    assert surrogate_assignment(library, "paragraph", value) == (
        ("utf-8", BAD, 0, 1, "surrogates not allowed"),
        [state, ("old2", ["old2"])],
    )


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
@pytest.mark.parametrize("target", ["frame", "shape"])
@pytest.mark.parametrize(
    ("value", "state"),
    [(BAD, [("", [""])]), ("ok\n" + BAD, [("ok", ["ok"]), ("", [""])])],
)
def test_div_097_a_lone_surrogate_leaves_the_frame_untouched(
    library, target, value, state
):
    assert surrogate_assignment(library, target, value) == (
        ("utf-8", BAD, 0, 1, "surrogates not allowed"),
        state,
    )


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_run_escape_precedes_encoding_and_clears_the_old_text(library):
    assert surrogate_assignment(library, "run", "\x07" + BAD) == (
        ("utf-8", "_x0007_" + BAD, 7, 8, "surrogates not allowed"),
        [("", [""]), ("old2", ["old2"])],
    )


def instance_fields(lib):
    box = textbox(lib)
    box.text_frame.text = "a"
    frame = box.text_frame
    paragraph = frame.paragraphs[0]
    run = paragraph.runs[0]
    run_fields = sorted(vars(run))
    link = run.hyperlink
    return {
        "TextFrame": sorted(vars(frame)),
        "_Paragraph": sorted(vars(paragraph)),
        "_Run": run_fields,
        "Font": sorted(vars(run.font)),
        "_Hyperlink": sorted(vars(link)),
    }


def test_div_097_vars_lacks_the_native_fields():
    assert instance_fields(pptx) == {
        "TextFrame": ["_element", "_parent", "_txBody"],
        "_Paragraph": ["_element", "_p", "_parent"],
        "_Run": ["_parent", "_r"],
        "Font": ["_element", "_rPr"],
        "_Hyperlink": ["_parent", "_rPr"],
    }
    assert instance_fields(rusty_pptx) == {
        "TextFrame": ["_element", "_txBody"],
        "_Paragraph": [],
        "_Run": [],
        "Font": ["_element", "_rPr"],
        "_Hyperlink": ["_rPr"],
    }


def attempted_spacing(lib, operation, children):
    if operation == "line_spacing":
        element = textbox(lib).text_frame.paragraphs[0]
        element.line_spacing = 1.5
        node = element._p
    else:
        oxml = import_module(f"{lib.__name__}.oxml")
        node = oxml.parse_xml(f'<a:lnSpc xmlns:a="{A_NS}">{children}</a:lnSpc>')
        element = node
    Counted.str_calls = Counted.repr_calls = 0
    with pytest.raises(TypeError) as error:
        if operation == "line_spacing":
            element.line_spacing = Counted()
        else:
            getattr(element, operation)(Counted())
    return Counted.str_calls, Counted.repr_calls, str(error.value), node.xml


@pytest.mark.parametrize(
    ("operation", "children"),
    [
        ("line_spacing", ""),
        ("set_spcPct", SPACING_CHILDREN),
        ("set_spcPts", SPACING_CHILDREN),
        ("set_spcPct", ""),
        ("set_spcPts", ""),
    ],
    ids=["public", "pct-existing", "pts-existing", "pct-empty", "pts-empty"],
)
def test_rejected_spacing_matches_python_pptx_without_repr_or_str(operation, children):
    expected = attempted_spacing(pptx, operation, children)
    assert expected[:2] == (0, 0)
    assert attempted_spacing(rusty_pptx, operation, children) == expected
    if not children and operation != "line_spacing":
        assert f"<a:{operation.removeprefix('set_')}/>" in expected[3]


def spacing_range_callback(lib, operation, raises):
    parse_xml = import_module(f"{lib.__name__}.oxml").parse_xml
    if operation == "line_spacing":
        paragraph = textbox(lib).text_frame.paragraphs[0]
        paragraph.line_spacing = 1.5
        props = paragraph._p.pPr
        node = props
    else:
        node = parse_xml(f'<a:lnSpc xmlns:a="{A_NS}">{SPACING_CHILDREN}</a:lnSpc>')
    events = []
    sentinel = RuntimeError("spacing formatter raised")

    class RangeNumber(int):
        def __repr__(self):
            events.append(("repr",))
            return "custom-repr"

        def __str__(self):
            spacing = props.lnSpc if operation == "line_spacing" else node
            events.append(("str", [(child.tag, child.get("val")) for child in spacing]))
            # A repeated removal would delete this child. Accessing and mutating
            # this same tree also exercises releasing the document write lock.
            spacing.append(parse_xml(f'<a:spcPts xmlns:a="{A_NS}" val="600"/>'))
            if raises:
                raise sentinel
            return "custom-spacing"

    with pytest.raises(RuntimeError if raises else ValueError) as error:
        if operation == "line_spacing":
            paragraph.line_spacing = RangeNumber(133)
        else:
            node.set_spcPct(RangeNumber(133))
    if raises:
        assert error.value is sentinel
    return events, str(error.value), node.xml


def assert_spacing_range_callback_parity():
    for operation in ("line_spacing", "set_spcPct"):
        old_val = None if operation == "line_spacing" else "125000"
        for raises in (False, True):
            upstream = spacing_range_callback(pptx, operation, raises)
            assert upstream[0] == [("str", [(f"{{{A_NS}}}spcPct", old_val)])]
            assert '<a:spcPts val="600"/>' in upstream[2]
            assert spacing_range_callback(rusty_pptx, operation, raises) == upstream


def test_spacing_range_formats_once_after_mutation_outside_document_lock():
    # Bound a lock-order regression so the test cannot hold the suite indefinitely.
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from tests.test_t21_divergences import assert_spacing_range_callback_parity; "
                "assert_spacing_range_callback_parity()"
            ),
        ],
        check=True,
        timeout=15,
    )


@pytest.mark.parametrize("operation", ["set_spcPct", "set_spcPts"])
def test_spacing_method_checks_the_current_element_class(operation):
    from rusty_pptx.oxml import parse_xml

    spacing = parse_xml(f'<a:lnSpc xmlns:a="{A_NS}">{SPACING_CHILDREN}</a:lnSpc>')
    spacing.tag = f"{{{A_NS}}}blip"
    before = spacing.xml
    Counted.str_calls = Counted.repr_calls = 0
    with pytest.raises(AttributeError, match=rf"has no attribute '{operation}'"):
        getattr(spacing, operation)(Counted())
    assert (Counted.str_calls, Counted.repr_calls) == (0, 0)
    assert spacing.xml == before


def line_spacing_class_lookup(lib):
    paragraph = textbox(lib).text_frame.paragraphs[0]
    paragraph.line_spacing = 1.5
    props = paragraph._p.pPr
    observed = []
    sentinel = RuntimeError("spacing type lookup raised")

    class RejectClass:
        @property
        def __class__(self):
            observed.append(props.lnSpc is None)
            raise sentinel

    with pytest.raises(RuntimeError) as error:
        paragraph.line_spacing = RejectClass()
    assert error.value is sentinel
    return observed, props.xml


def test_line_spacing_checks_value_class_before_creating_replacement_child():
    upstream = line_spacing_class_lookup(pptx)
    assert upstream[0] == [True]
    assert "<a:lnSpc" not in upstream[1]
    assert line_spacing_class_lookup(rusty_pptx) == upstream
