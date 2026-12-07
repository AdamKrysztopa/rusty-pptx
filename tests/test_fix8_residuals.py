import importlib
import inspect
from pathlib import Path

import pptx
import pytest
import rusty_pptx

from scripts.gen_divergences import load_entries


def slide_layout_keyword(library, matches_once):
    prs = library.Presentation()
    comparisons = []
    calls = []
    body_error = TypeError("layout has no part")

    class Keyword(str):
        __hash__ = str.__hash__

        def __eq__(self, other):
            comparisons.append(other)
            return str.__eq__(self, other) and (
                not matches_once or comparisons.count("slide_layout") == 1
            )

    class Layout:
        @property
        def part(self):
            calls.append("part")
            raise body_error

    with pytest.raises(TypeError) as raised:
        prs.slides.add_slide(**{Keyword("slide_layout"): Layout()})
    assert calls == ["part"]
    return raised.value is body_error, str(raised.value), comparisons


def test_body_type_error_replays_keyword_comparison():
    expected = (True, "layout has no part", ["self", "slide_layout"])
    assert slide_layout_keyword(pptx, matches_once=False) == expected
    assert slide_layout_keyword(rusty_pptx, matches_once=False) == (
        True,
        "layout has no part",
        expected[2] * 2,
    )


def test_stateful_keyword_replay_replaces_the_body_type_error():
    expected = (True, "layout has no part", ["self", "slide_layout"])
    assert slide_layout_keyword(pptx, matches_once=True) == expected
    same_error, message, comparisons = slide_layout_keyword(
        rusty_pptx, matches_once=True
    )
    assert not same_error
    assert message.endswith("got an unexpected keyword argument 'slide_layout'")
    assert comparisons == expected[2] * 2


def test_div_320_links_the_stateful_binding_regression():
    entries = load_entries(Path(__file__).resolve().parents[1])
    entry = next(entry for entry in entries if entry["id"] == "DIV-320")
    assert {
        "kind": "pytest",
        "lane": "standard",
        "node": f"tests/test_fix8_residuals.py::{test_stateful_keyword_replay_replaces_the_body_type_error.__name__}",
    } in entry["refs"]


def test_generated_element_method_is_a_native_callable():
    def is_python_function(library):
        xml = importlib.import_module(f"{library.__name__}.oxml.xmlchemy")
        method = type(xml.OxmlElement("a:p"))._insert_r
        assert callable(method)
        return inspect.isfunction(method)

    assert is_python_function(pptx)
    assert not is_python_function(rusty_pptx)


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_generated_inserter_accepts_obj_and_child_by_keyword(library):
    xml = importlib.import_module(f"{library.__name__}.oxml.xmlchemy")
    paragraph, child = xml.OxmlElement("a:p"), xml.OxmlElement("a:r")
    assert type(paragraph)._insert_r(obj=paragraph, child=child) is child
    assert len(paragraph) == 1 and paragraph[0] is child


def test_distinct_registered_elements_share_tag_objects():
    xml = b'<a:p xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:r/><a:r/></a:p>'

    def shares_tag(library):
        oxml = importlib.import_module(f"{library.__name__}.oxml")
        first, second = oxml.parse_xml(xml)
        first_tag, second_tag = first.tag, second.tag
        assert first_tag == second_tag
        assert first.tag is first_tag and second.tag is second_tag
        return first_tag is second_tag

    assert not shares_tag(pptx)
    assert shares_tag(rusty_pptx)


def test_fix8_residuals_are_registered():
    ids = {e["id"] for e in load_entries(Path(__file__).resolve().parents[1])}
    missing = {"DIV-320", "DIV-321", "DIV-322", "DIV-323"} - ids
    assert not missing, sorted(missing)
