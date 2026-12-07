import importlib
import json
import subprocess
import sys
from types import SimpleNamespace

import pptx
import pytest
import rusty_pptx


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
@pytest.mark.parametrize("operation", ["append_text", "add_r", "_escape_ctrl_chars"])
def test_text_rejection_does_not_convert_the_value_to_text(library, operation):
    module = importlib.import_module(f"{library.__name__}.oxml.xmlchemy")
    calls = []

    class Rejected:
        def __repr__(self):
            calls.append("repr")
            return "Rejected"

        def __str__(self):
            calls.append("str")
            return "Rejected"

    paragraph = module.OxmlElement("a:p")
    owner = (
        module.OxmlElement("a:r") if operation == "_escape_ctrl_chars" else paragraph
    )
    with pytest.raises(TypeError, match="expected string or bytes-like object"):
        getattr(owner, operation)(Rejected())

    assert calls == []
    assert len(paragraph) == int(operation == "add_r")


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
@pytest.mark.parametrize("suffix", ["\t\n", chr(0xD800)])
def test_unchanged_control_escape_preserves_exact_string_identity(library, suffix):
    module = importlib.import_module(f"{library.__name__}.oxml.xmlchemy")
    escape = module.OxmlElement("a:r")._escape_ctrl_chars
    text = "plain text " + suffix
    assert escape(text) is text

    class Text(str):
        pass

    subclass = Text(text)
    escaped = escape(subclass)
    assert type(escaped) is str and escaped == subclass
    assert escape(text + "\x07") == text + "_x0007_"


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_linear_gradient_reads_the_live_fill_again(library):
    module = importlib.import_module(f"{library.__name__}.dml.fill")
    xml = importlib.import_module(f"{library.__name__}.oxml.xmlchemy")
    reads = []
    fills = [
        SimpleNamespace(path=None, lin=None),
        SimpleNamespace(lin=SimpleNamespace(ang=90.0)),
    ]

    class ChangingFill(module._GradFill):
        __slots__ = ()

        def __getattribute__(self, name):
            if name == "_gradFill":
                reads.append(name)
                return fills[len(reads) - 1]
            return super().__getattribute__(name)

    fill = module._GradFill(xml.OxmlElement("a:gradFill"))
    fill.__class__ = ChangingFill
    assert fill.gradient_angle == 270.0
    assert reads == ["_gradFill", "_gradFill"]


def remove_text_hyperlink_calls(library):
    module = importlib.import_module(f"{library.__name__}.text.text")
    calls = []

    class Link:
        @property
        def rId(self):
            calls.append("rId")
            return "rId1"

    class Part:
        @property
        def drop_rel(self):
            calls.append("drop_rel")
            return lambda rid: calls.append(rid)

    class RunProperties:
        @property
        def hlinkClick(self):
            calls.append("hlinkClick")
            return Link()

        def _remove_hlinkClick(self):
            calls.append("remove")

    hyperlink = module._Hyperlink(RunProperties(), SimpleNamespace(part=Part()))
    hyperlink._remove_hlinkClick()
    return calls


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_remove_text_hyperlink_resolves_the_release_before_the_id(library):
    assert remove_text_hyperlink_calls(library) == [
        "hlinkClick",
        "drop_rel",
        "hlinkClick",
        "rId",
        "rId1",
        "remove",
    ]


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_optimized_hyperlink_removal_skips_the_assertion_lookup(library):
    script = """
import importlib
import json
import sys
from tests.test_fix8_text import remove_text_hyperlink_calls

library = importlib.import_module(sys.argv[1])
print(json.dumps([sys.flags.optimize, remove_text_hyperlink_calls(library)]))
"""
    done = subprocess.run(
        [sys.executable, "-O", "-c", script, library],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert json.loads(done.stdout) == [
        1,
        ["drop_rel", "hlinkClick", "rId", "rId1", "remove"],
    ]
