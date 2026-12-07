"""T13i: text (T21) on the binding kit.

Characterization tests run the same call on python-pptx 1.0.2 and on rusty_pptx and are green before
and after the migration; structural tests check the kit form and are red before it.
"""

from __future__ import annotations

import importlib
import inspect
import pathlib
import re
import subprocess
import sys
import textwrap
from functools import partial

import pptx
import pytest
import rusty_pptx

ROOT = pathlib.Path(__file__).resolve().parent.parent
LIBS = ("pptx", "rusty_pptx")
CLASSES = ("TextFrame", "Font", "_Hyperlink", "_Paragraph", "_Run")
FUNCTIONS = (
    "_font_fill",
    "_font_color",
    "_run_hyperlink",
    "_ct_regular_text_run_escape_ctrl_chars",
    "_ct_text_body_new",
    "_ct_text_body_new_a_tx_body",
    "_ct_text_body_new_p_tx_body",
    "_ct_text_body_new_tx_pr",
    "_ct_text_body_a_tx_body_tmpl",
    "_ct_text_body_p_tx_body_tmpl",
    "_ct_text_body_tx_body_tmpl",
)
OWN_FILES = re.compile(
    r"^(?:crates/rusty-pptx-py/src/)?(?:text\.rs|oxml_text\.rs)(?::|$)"
    r"|^python/rusty_pptx/text/text\.py(?::|$)"
)


def textbox(lib_name):
    lib = importlib.import_module(lib_name)
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    return slide.shapes.add_textbox(0, 0, 914400, 914400)


def text_module(lib_name):
    return importlib.import_module(f"{lib_name}.text.text")


def shape_of(signature):
    return [
        (p.name, p.kind, p.default if p.default is not p.empty else "<none>")
        for p in signature.parameters.values()
    ]


def outcome(call):
    try:
        value = call()
    except BaseException as error:  # noqa: BLE001
        return ("raise", type(error).__name__, str(error))
    return ("ok", type(value).__name__)


def test_no_check_bindings_line_names_a_text_file():
    done = subprocess.run(
        [sys.executable, "scripts/check_bindings.py"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    lines = (done.stdout + done.stderr).splitlines()
    assert [ln for ln in lines if OWN_FILES.search(ln)] == []


def test_text_py_holds_declarations_only():
    text = (ROOT / "python" / "rusty_pptx" / "text" / "text.py").read_text()
    for banned in ("inspect", "property(", "setattr(", ".__init__ =", "._init"):
        if banned == "property(":
            text = text.replace("lazyproperty(", "")
        assert banned not in text, banned


@pytest.mark.parametrize("which", ["_Paragraph._element", "_Paragraph._p", "_Run._r"])
@pytest.mark.parametrize("materialised", [False, True])
def test_a_cycle_through_a_paragraph_or_run_cell_is_collected(which, materialised):
    code = textwrap.dedent(
        """
        import gc, sys, weakref
        sys.path.insert(0, sys.argv[1])
        from tests.test_t13i_kit import textbox

        class Box:
            pass

        which, materialised = sys.argv[2], sys.argv[3] == "True"
        shape = textbox("rusty_pptx")
        paragraph = shape.text_frame.paragraphs[0]
        run = paragraph.add_run()
        run.text = "x"
        obj = (paragraph if which.startswith("_Paragraph") else shape.text_frame.paragraphs[0].runs[0])
        attr = which.split(".")[1]
        if materialised:
            getattr(obj, attr)
        box = Box()
        setattr(obj, attr, box)
        box.back = obj
        ref = weakref.ref(box)
        del obj, box, paragraph, run
        gc.collect()
        print(ref() is None)
        """
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(ROOT), which, str(materialised)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=True,
    )
    assert done.stdout.splitlines()[-1] == "True"


@pytest.mark.parametrize("lib_name", LIBS)
def test_init_again_rebinds_a_lean_run_and_paragraph(lib_name):
    shape = textbox(lib_name)
    paragraph = shape.text_frame.paragraphs[0]
    run = paragraph.add_run()
    other = shape.text_frame.add_paragraph()
    other_r = other.add_run()._r
    other_p = other._p
    lean_run = paragraph.runs[0]
    lean_run.__init__(other_r, paragraph)
    assert lean_run._r is other_r
    lean_paragraph = shape.text_frame.paragraphs[0]
    lean_paragraph.__init__(other_p, shape.text_frame)
    assert lean_paragraph._p is other_p
    assert lean_paragraph._element is other_p
    assert run is not None


@pytest.mark.parametrize("lib_name", LIBS)
@pytest.mark.parametrize("cls_name", ["_Run", "_Paragraph"])
def test_a_replaced_module_class_is_what_the_text_objects_build(lib_name, cls_name):
    module = text_module(lib_name)
    original = getattr(module, cls_name)
    ran = []

    class Sub:
        def __init__(self, *args):
            ran.append(args)

    shape = textbox(lib_name)
    paragraph = shape.text_frame.paragraphs[0]
    paragraph.add_run()
    setattr(module, cls_name, Sub)
    try:
        built = (
            shape.text_frame.paragraphs[0].runs
            if cls_name == "_Run"
            else shape.text_frame.paragraphs
        )
        assert all(type(item) is Sub for item in built)
        assert ran and built
    finally:
        setattr(module, cls_name, original)


MEMBER_CALLS = {
    "TextFrame()": lambda m, ns: ns["TextFrame"](),
    "Font()": lambda m, ns: ns["Font"](),
    "Font(1,2)": lambda m, ns: ns["Font"](1, 2),
    "_Run(1)": lambda m, ns: ns["_Run"](1),
    "_Paragraph(p=1)": lambda m, ns: ns["_Paragraph"](p=1),
    "_Hyperlink(1,2,3)": lambda m, ns: ns["_Hyperlink"](1, 2, 3),
    "add_paragraph(1)": lambda m, ns: ns["tf"].add_paragraph(1),
    "add_run(x=1)": lambda m, ns: ns["p"].add_run(x=1),
    "clear(1)": lambda m, ns: ns["tf"].clear(1),
}


@pytest.mark.parametrize("name", MEMBER_CALLS)
def test_argument_errors_match_upstream(name):
    results = []
    for lib_name in LIBS:
        module = text_module(lib_name)
        shape = textbox(lib_name)
        ns = {
            "TextFrame": module.TextFrame,
            "Font": module.Font,
            "_Run": module._Run,
            "_Paragraph": module._Paragraph,
            "_Hyperlink": module._Hyperlink,
            "tf": shape.text_frame,
            "p": shape.text_frame.paragraphs[0],
        }
        results.append(outcome(partial(MEMBER_CALLS[name], module, ns)))
    assert results[0] == results[1]


def assignment_outcomes(lib_name):
    module = text_module(lib_name)
    shape = textbox(lib_name)
    tf = shape.text_frame
    p = tf.paragraphs[0]
    run = p.add_run()
    font = run.font

    def setter(obj, attr, value):
        def go():
            setattr(obj, attr, value)

        return go

    def deleter(obj, attr):
        def go():
            delattr(obj, attr)

        return go

    return {
        "run.text = 1": outcome(setter(run, "text", 1)),
        "run.text = b'x'": outcome(setter(run, "text", b"x")),
        "p.text = memoryview": outcome(setter(p, "text", memoryview(b"x"))),
        "tf.word_wrap = 2": outcome(setter(tf, "word_wrap", 2)),
        "font.size = 'x'": outcome(setter(font, "size", "x")),
        "del run.text": outcome(deleter(run, "text")),
        "tf.paragraphs = 1": outcome(setter(tf, "paragraphs", 1)),
        "del tf.paragraphs": outcome(deleter(tf, "paragraphs")),
        "del font.bold": outcome(deleter(font, "bold")),
        "module": module.__name__.split(".")[0],
    }


def test_assignment_and_deletion_errors_match_upstream():
    theirs, ours = assignment_outcomes("pptx"), assignment_outcomes("rusty_pptx")
    for key in theirs:
        if key == "module":
            continue
        assert ours[key] == theirs[key], key


def oxml_outcomes(lib_name):
    oxml = importlib.import_module(f"{lib_name}.oxml.text")
    return {
        "_escape_ctrl_chars()": outcome(
            lambda: oxml.CT_RegularTextRun._escape_ctrl_chars()
        ),
        "CT_TextBody.new(1)": outcome(lambda: oxml.CT_TextBody.new(1)),
        "new_txPr(x=1)": outcome(lambda: oxml.CT_TextBody.new_txPr(x=1)),
        "new_a_txBody(1)": outcome(lambda: oxml.CT_TextBody.new_a_txBody(1)),
        "_txBody_tmpl(1)": outcome(lambda: oxml.CT_TextBody._txBody_tmpl(1)),
        "signature new": shape_of(inspect.signature(oxml.CT_TextBody.new)),
        "signature _a_txBody_tmpl": shape_of(
            inspect.signature(oxml.CT_TextBody._a_txBody_tmpl)
        ),
        "signature _escape": shape_of(
            inspect.signature(oxml.CT_RegularTextRun._escape_ctrl_chars)
        ),
    }


def test_oxml_text_callable_errors_and_signatures_match_upstream():
    theirs, ours = oxml_outcomes("pptx"), oxml_outcomes("rusty_pptx")
    assert ours == theirs


@pytest.mark.parametrize("cls_name", CLASSES)
def test_class_signatures_match_upstream(cls_name):
    theirs = getattr(text_module("pptx"), cls_name)
    ours = getattr(text_module("rusty_pptx"), cls_name)
    assert shape_of(inspect.signature(ours)) == shape_of(inspect.signature(theirs))
    assert shape_of(inspect.signature(ours.__init__)) == shape_of(
        inspect.signature(theirs.__init__)
    )


def test_text_classes_are_the_native_ones():
    for name in CLASSES:
        assert getattr(text_module("rusty_pptx"), name) is getattr(
            rusty_pptx._native, name
        )
    assert pptx is not None


def huge_int_outcomes(lib_name):
    shape = textbox(lib_name)
    frame = shape.text_frame
    run = frame.paragraphs[0].add_run()
    big = 10**640
    limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(640)
    try:
        return {
            "word_wrap": outcome(partial(setattr, frame, "word_wrap", big)),
            "font_size": outcome(partial(setattr, run.font, "size", big)),
        }
    finally:
        sys.set_int_max_str_digits(limit)


@pytest.mark.parametrize("which", ["word_wrap", "font_size"])
def test_huge_int_messages_match(which):
    assert huge_int_outcomes("rusty_pptx")[which] == huge_int_outcomes("pptx")[which]


def lazy_fget_outcomes(lib_name):
    module = text_module(lib_name)
    shape = textbox(lib_name)
    run = shape.text_frame.paragraphs[0].add_run()
    font = run.font
    results = {}
    for owner, name, obj in (
        (module.Font, "fill", font),
        (module.Font, "color", font),
        (module._Run, "hyperlink", run),
    ):
        fget = inspect.getattr_static(owner, name)._fget
        results[name] = {
            "name": fget.__name__,
            "signature": [p.name for p in inspect.signature(fget).parameters.values()],
            "keyword": outcome(partial(fget, self=obj)),
            "positional": outcome(partial(fget, obj)),
        }
    return results


def test_lazyproperty_getters_keep_upstreams_callable_contract():
    assert lazy_fget_outcomes("rusty_pptx") == lazy_fget_outcomes("pptx")


def test_the_registry_characterization_lists_every_function_the_files_register():
    source = "".join(
        (ROOT / "crates" / "rusty-pptx-py" / "src" / name).read_text()
        for name in ("text.rs", "oxml_text.rs")
    )
    registered = set(re.findall(r'register_function_as\(\s*m,\s*"(\w+)"', source))
    assert len(registered) == 11
    assert registered == set(FUNCTIONS)


def test_a_failing_pattern_compile_is_not_the_text_of_the_subject_error(monkeypatch):
    shape = textbox("rusty_pptx")
    run = shape.text_frame.paragraphs[0].add_run()
    baseline = outcome(partial(setattr, run, "text", 1))
    assert baseline == outcome(partial(re.search, "x", 1))

    def broken(*_args, **_kwargs):
        raise RuntimeError("the pattern cache is unusable")

    monkeypatch.setattr(re, "compile", broken)
    monkeypatch.setattr(re, "_compile", broken)
    kind, name, text = outcome(partial(setattr, run, "text", 1))
    assert (kind, name) == baseline[:2]
    assert text.startswith("expected string or bytes-like object")
    assert "unusable" not in text
