"""Tests pinned to the divergences T15 registers (contracts/divergences/DIV-080, DIV-082, DIV-083)."""

import importlib
import json
import subprocess
import sys

import pytest


def test_div_080_version_is_the_release_version():
    rusty_pptx = importlib.import_module("rusty_pptx")
    assert rusty_pptx.__version__ != "1.0.2"
    assert rusty_pptx.__version__ == rusty_pptx._native.__version__
    assert rusty_pptx.__version__.count(".") == 2


def test_div_081_core_properties_hand_members_stay_on_the_part():
    # The members upstream writes by hand on CT_CoreProperties are on the element too.
    from pptx import Presentation as Upstream
    from rusty_pptx import Presentation

    for open_ in (Upstream, Presentation):
        element = open_().core_properties._element
        element.title_text = "t"
        element.revision_number = 4
        assert (element.title_text, element.revision_number) == ("t", 4)
        assert element._text_of_element("title") == "t"


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("operation", ["default", "relate_to"])
def test_core_properties_creation_preserves_the_handled_key_error(
    monkeypatch, library, operation
):
    part_type = importlib.import_module(f"{library}.parts.coreprops").CorePropertiesPart
    package = importlib.import_module(library).Presentation().part.package
    missing = KeyError("no core properties")
    seen = []

    def missing_part(*args):
        raise missing

    def refuse(*args):
        _, error, traceback = sys.exc_info()
        seen.append((error, traceback, error.__traceback__))
        raise LookupError(operation)

    monkeypatch.setattr(package, "part_related_by", missing_part)
    if operation == "default":
        monkeypatch.setattr(part_type, "default", classmethod(refuse))
    else:
        monkeypatch.setattr(package, "relate_to", refuse)

    try:
        raise OSError("outer handler")
    except OSError as outer:
        with pytest.raises(LookupError, match=operation) as raised:
            _ = package.core_properties
        assert sys.exc_info()[1] is outer
    ((handled, traceback, exception_traceback),) = seen
    assert handled is raised.value.__context__ is missing
    assert traceback is not None
    assert traceback is exception_traceback


def _stored_or_raised(root, prop):
    props = importlib.import_module(root).Presentation().core_properties
    cls = importlib.import_module(root + ".util").Emu
    try:
        setattr(props, prop, cls)
    except ValueError as e:
        return type(e).__name__, str(e)
    return "ok", getattr(props, prop)


@pytest.mark.parametrize("prop", ["author", "revision"])
def test_div_082_package_class_text_names_the_real_import_root(prop):
    oracle = _stored_or_raised("pptx", prop)
    candidate = _stored_or_raised("rusty_pptx", prop)
    assert "<class 'pptx.util.Emu'>" in oracle[1]
    assert "<class 'rusty_pptx.util.Emu'>" in candidate[1]
    assert (
        candidate[0],
        candidate[1].replace("rusty_pptx.util", "pptx.util"),
    ) == oracle


_SURROGATE_PROPERTIES = [
    "created",
    "modified",
    "last_printed",
    "slide_width",
    "slide_height",
]


def _surrogate_module_outcome(root, prop):
    value = type("Value", (), {"__module__": root + ".review" + chr(0xD800)})()
    prs = importlib.import_module(root).Presentation()
    target = prs if prop.startswith("slide_") else prs.core_properties
    try:
        setattr(target, prop, value)
    except (ValueError, TypeError) as e:
        return type(e).__name__, str(e)
    return "accepted", ""


@pytest.mark.parametrize("prop", _SURROGATE_PROPERTIES)
def test_div_083_package_module_with_surrogate_keeps_its_own_root(prop):
    oracle = _surrogate_module_outcome("pptx", prop)
    candidate = _surrogate_module_outcome("rusty_pptx", prop)
    assert "<class 'pptx.review" in oracle[1]
    assert "<class 'rusty_pptx.review" in candidate[1]
    assert (
        candidate[0],
        candidate[1].replace("rusty_pptx.review", "pptx.review"),
    ) == oracle


_DISPLAY_SCRIPT = """
import importlib, json, sys

root = sys.argv[1]
log = []
unraisable = []
sys.unraisablehook = lambda e: unraisable.append(e.exc_type.__name__)


class Text(str):
    def __str__(self):
        log.append("text.__str__")
        raise RuntimeError("unexpected text conversion")


class Missing(str):
    def __str__(self):
        log.append("path.__str__")
        return Text("/no-such-directory-t15/missing.pptx")


reader = importlib.import_module(root + ".opc.serialized")._PhysPkgReader
try:
    reader.factory(Missing("/no-such-directory-t15/missing.pptx"))
except BaseException as e:
    result = [type(e).__name__, str(e)]
print(json.dumps([result, log, unraisable]))
"""


def _display_outcome(root):
    done = subprocess.run(
        [sys.executable, "-c", _DISPLAY_SCRIPT, root],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return json.loads(done.stdout)


def test_div_083_display_of_a_str_subclass_calls_str_again():
    oracle, oracle_log, oracle_unraisable = _display_outcome("pptx")
    candidate, candidate_log, candidate_unraisable = _display_outcome("rusty_pptx")
    assert oracle == [
        "PackageNotFoundError",
        "Package not found at '/no-such-directory-t15/missing.pptx'",
    ]
    assert oracle_log == ["path.__str__"]
    assert oracle_unraisable == []
    assert candidate[0] == oracle[0]
    assert candidate[1] == "Package not found at '<unprintable Text object>'"
    assert candidate_log == ["path.__str__", "text.__str__"]
    assert candidate_unraisable == ["RuntimeError"]
